"""One-time source-to-local warehouse copy. No provider data/SQL/errors are logged."""
import argparse
import os
from pathlib import Path
import sys
import tempfile

import duckdb
from portable_runner import check

SOURCE = "terminal"
DEST = "local_snapshot"
MINIMUM = {
    ("market", "macro_observations"): 188688,
    ("market", "curve_points"): 1811239,
    ("market", "alfred_observations"): 1046110,
    ("market", "prices_daily"): 5000,
    ("market", "sec_xbrl_facts"): 1258469,
    ("reference", "sec_ticker_directory"): 10304,
}
STAGE = "initialization"


def ident(name):
    return '"' + name.replace('"', '""') + '"'


def literal(text):
    return "'" + str(text).replace("'", "''") + "'"


def rows(con, sql, catalog):
    return con.execute(sql, [catalog]).fetchall()


def inventory(con, catalog):
    # Compare logical schema, not database-specific OIDs or storage internals.
    objects = rows(con, """
        SELECT table_schema, table_name, table_type
        FROM information_schema.tables
        WHERE table_catalog = ?
        ORDER BY 1,2,3
    """, catalog)
    columns = rows(con, """
        SELECT table_schema, table_name, ordinal_position, column_name, data_type,
               is_nullable, column_default
        FROM information_schema.columns
        WHERE table_catalog = ?
        ORDER BY 1,2,3
    """, catalog)
    constraints = rows(con, """
        SELECT schema_name, table_name, constraint_type, constraint_text
        FROM duckdb_constraints()
        WHERE database_name = ?
        ORDER BY 1,2,3,4
    """, catalog)
    macros = rows(con, """
        SELECT schema_name, function_name, function_type, parameters, macro_definition
        FROM duckdb_functions()
        WHERE database_name = ? AND function_type IN ('macro','table_macro')
        ORDER BY 1,2,3
    """, catalog)
    indexes = rows(con, """
        SELECT schema_name, table_name, index_name, is_unique, is_primary, expressions
        FROM duckdb_indexes() WHERE database_name = ? ORDER BY 1,2,3
    """, catalog)
    return {"objects": objects, "columns": columns, "constraints": constraints,
            "macros": macros, "indexes": indexes}


def data_fingerprints(con, catalog, inv):
    result = {}
    for schema, table, kind in inv["objects"]:
        if kind != "BASE TABLE":
            continue
        qualified = ".".join(ident(x) for x in (catalog, schema, table))
        # Independent order-insensitive aggregates over full rows, not just key counts.
        # Compare only within the same clone operation (DuckDB hash is version-dependent).
        n, total, xor = con.execute(
            f"SELECT count(*), coalesce(sum(hash(t)::HUGEINT),0), "
            f"coalesce(bit_xor(hash(t)),0) FROM {qualified} AS t"
        ).fetchone()
        result[(schema, table)] = (n, total, xor)
    return result


def copy_database(con, out, *, require_terminal):
    global STAGE
    out = out.resolve()
    if out.exists() or Path(str(out) + ".wal").exists():
        raise RuntimeError("Destination already exists")
    STAGE = "source schema verification"
    inv = inventory(con, SOURCE)
    if not inv["objects"]:
        raise RuntimeError("Source catalog missing")
    if require_terminal:
        if len([x for x in inv["objects"] if x[2] == "BASE TABLE"]) < 30:
            raise RuntimeError("Missing expected source tables")
        if len(inv["macros"]) < 3:
            raise RuntimeError("Missing expected analytical macros")
    STAGE = "source data fingerprints"
    before = data_fingerprints(con, SOURCE, inv)
    if require_terminal and any(before.get(t, (0,))[0] < minimum for t, minimum in MINIMUM.items()):
        raise RuntimeError("Source data below known baseline")
    print("Source inventory and baseline checked", flush=True)
    STAGE = "copy to new local database"
    con.execute(f"ATTACH {literal(out)} AS {DEST}")
    con.execute(f"COPY FROM DATABASE {SOURCE} TO {DEST}")
    STAGE = "destination catalog validation"
    inv_dest = inventory(con, DEST)
    for k in inv:
        if inv[k] != inv_dest[k]:
            STAGE = "destination " + k + " validation"
            raise RuntimeError("Catalog mismatch")
    STAGE = "destination data fingerprints"
    if before != data_fingerprints(con, DEST, inv_dest):
        raise RuntimeError("Destination row counts or data fingerprints differ")
    STAGE = "source consistency recheck"
    if inv != inventory(con, SOURCE) or before != data_fingerprints(con, SOURCE, inv):
        raise RuntimeError("Source changed during copy")
    con.execute(f"DETACH {DEST}")
    # Reopen disconnected from MotherDuck, bind all views, verify local usability.
    STAGE = "standalone local view validation"
    with duckdb.connect(str(out), read_only=True) as local:
        for schema, table, kind in inv_dest["objects"]:
            if kind == "VIEW":
                local.execute(f"SELECT * FROM {ident(schema)}.{ident(table)} LIMIT 0")
        if require_terminal:
            for macro in ("alfred_asof", "sec_facts_asof", "sec_standard_asof"):
                local.execute(f"SELECT * FROM analytics.{macro}(DATE '2025-12-31') LIMIT 0")
    if require_terminal:
        check(str(out), baseline=True)
    print("Local copy verified: table counts, row fingerprints, schemas, constraints, indexes, views and macros.", flush=True)


def migrate(out):
    global STAGE
    if not os.environ.get("motherduck_token"):
        raise RuntimeError("MotherDuck migration token required")
    STAGE = "MotherDuck source connection"
    # Fixed database, read-only token recommended. No source mutation statements.
    with duckdb.connect("md:terminal?attach_mode=single") as con:
        copy_database(con, out, require_terminal=True)


def selftest():
    global STAGE
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "source.duckdb"
        out = Path(tmp) / "copy.duckdb"
        with duckdb.connect(str(source)) as con:
            con.execute("CREATE SCHEMA market; CREATE SCHEMA analytics")
            con.execute("""CREATE TABLE market.quotes
                (id INTEGER PRIMARY KEY, px DOUBLE, tag VARCHAR DEFAULT 'demo');
                INSERT INTO market.quotes VALUES (1, 100.1, 'one'), (2, NULL, 'two');
                CREATE INDEX ix_quote_tag ON market.quotes(tag);
                CREATE VIEW analytics.quotes AS SELECT * FROM market.quotes;
                CREATE MACRO analytics.demo_asof(x) AS TABLE SELECT * FROM market.quotes WHERE id<=x;
            """)
        with duckdb.connect() as con:
            con.execute(f"ATTACH {literal(source)} AS {SOURCE} (READ_ONLY)")
            copy_database(con, out, require_terminal=False)
        with duckdb.connect(str(out), read_only=True) as con:
            assert con.execute("SELECT count(*) FROM analytics.demo_asof(1)").fetchone() == (1,)
        print("Synthetic copy and validation self-test passed.", flush=True)


if __name__ == "__main__":
    try:
        p = argparse.ArgumentParser()
        p.add_argument("mode", choices=["copy", "selftest"])
        p.add_argument("--out", type=Path)
        a = p.parse_args()
        if a.mode == "selftest":
            selftest()
        elif a.out is None:
            p.error("--out is required")
        else:
            migrate(a.out)
    except Exception as exc:
        print(f"Migration failed during {STAGE} ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(1)
