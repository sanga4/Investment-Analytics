"""Run the existing ingestion jobs against local DuckDB or MotherDuck.
No provider payload or database contents are printed by this wrapper.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import duckdb

ROOT = Path(__file__).resolve().parents[1]
JOBS = {
    "fred": ("fred", "fred_credentials_FRED_API_KEY", "FRED_API_KEY", {}),
    "curves": ("official_curves", None, None, {"MODE": "all"}),
    "alfred": ("alfred", "fred_credentials_FRED_API_KEY", "FRED_API_KEY", {}),
    "sec": ("sec_companyfacts", "sec_contact_SEC_USER_AGENT", "SEC_USER_AGENT", {}),
    "directory": ("sec_directory", "sec_contact_SEC_USER_AGENT", "SEC_USER_AGENT", {}),
    "prices": ("eodhd", "eodhd_credentials_EODHD_API_KEY", "EODHD_API_KEY",
               {"SYMBOLS": "SPY,HYG,LQD,TLT,QQQ"}),
}
TABLES = (
    "market.macro_observations", "market.curve_points", "market.alfred_observations",
    "market.prices_daily", "market.sec_xbrl_facts", "reference.sec_ticker_directory",
    "raw.source_manifest", "raw.source_blob_chunks", "ops.ingestion_runs",
)
VIEWS = ("analytics.rates_daily", "analytics.credit_spreads_daily",
         "analytics.sec_ttm_metrics", "analytics.etf_cross_asset_daily")


def check(db, *, baseline=False):
    with duckdb.connect(db, read_only=not db.startswith("md:")) as con:
        counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}
        for v in VIEWS:
            con.execute(f"SELECT * FROM {v} LIMIT 0")
        if baseline and not all(counts[t] > 0 for t in TABLES[:6]):
            raise RuntimeError("Existing populated warehouse required")
        if con.execute("SELECT count(*) FROM ops.schema_migrations WHERE version='011_ttm_cross_asset'").fetchone()[0] != 1:
            raise RuntimeError("Warehouse migration 011 required")
    return counts


def initialize(db):
    if Path(db).exists() or db.startswith("md:"):
        raise RuntimeError("Initialize only a new local file")
    with duckdb.connect(db) as con:
        for p in sorted((ROOT / "sql").glob("*.sql")):
            con.execute(p.read_text())
    check(db)


def run(db, job):
    if not db.startswith("md:") and not Path(db).is_file():
        raise RuntimeError("Warehouse file not found; restore the seed first")
    check(db, baseline=True)
    name, destination, secret, defaults = JOBS[job]
    # Do not forward bucket credentials or unrelated provider credentials.
    env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "SYSTEMROOT",
                                      "SSL_CERT_FILE", "SSL_CERT_DIR") if k in os.environ}
    env["TERMINAL_DB"] = db
    if db.startswith("md:"):
        token = os.environ.get("motherduck_token") or os.environ.get("MOTHERDUCK_TOKEN")
        if not token:
            raise RuntimeError("MotherDuck token required")
        env["motherduck_token"] = token
    if secret:
        value = os.environ.get(secret) or os.environ.get(destination)
        if not value:
            raise RuntimeError("Required provider credentials missing")
        env[destination] = value
    env.update(defaults)
    # Traditional local invocation may set explicitly supported selectors.
    allowed = {"fred": ("ONLY_SERIES", "FULL_BACKFILL"), "alfred": ("ONLY_SERIES",),
               "sec": ("ONLY_CIK",), "prices": ("SYMBOLS", "EODHD_MAX_ATTEMPTS"), "curves": ("MODE",)}
    for k in allowed.get(job, ()):
        if k in os.environ:
            env[k] = os.environ[k]
    # Original scripts may print provider errors; public Actions logs must not.
    subprocess.run([sys.executable, str(ROOT / "flights" / name / "main.py")],
                   env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   check=True, timeout=6600)
    check(db, baseline=True)
    print(f"{job}: completed; warehouse checks passed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["validate", "init", "check", *JOBS])
    parser.add_argument("--db")
    a = parser.parse_args()
    if a.task == "validate":
        with tempfile.TemporaryDirectory() as tmp:
            initialize(str(Path(tmp) / "terminal.duckdb"))
        print("Fresh local schema validation passed")
        return
    if not a.db:
        parser.error("--db is required")
    db = a.db if a.db.startswith("md:") else str(Path(a.db).resolve())
    if a.task == "init":
        initialize(db)
    elif a.task == "check":
        check(db, baseline=True)
        print("Populated warehouse checks passed")
    else:
        run(db, a.task)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Keep exception bodies, SQL, endpoint details and data out of public logs.
        print(f"Portable runner failed ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(1)
