"""Serialized, failure-isolated refresh against a restored private DuckDB file."""
import argparse
import os
from pathlib import Path
import shutil
import sys
import tempfile

from portable_runner import run, check, TABLES

MAX_BYTES = 4_000_000_000
DAILY = ("fred", "curves", "prices")
WEEKLY = ("alfred", "directory", "sec")
# Only the five populated market fact tables must be non-decreasing.
FACT_TABLES = TABLES[:5]


def plan(cadence):
    return DAILY + (WEEKLY if cadence == "weekly" else ())


def valid_file(path):
    if not path.is_file() or not 0 < path.stat().st_size <= MAX_BYTES:
        raise RuntimeError("Invalid file or storage size guard exceeded")
    if Path(str(path) + ".wal").exists():
        raise RuntimeError("Database has uncheckpointed writes")


def refresh(db, cadence, *, run_job=run, check_db=check):
    """Retain each successful isolated update; discard failed candidate copies."""
    db = db.resolve()
    valid_file(db)
    before = check_db(str(db), baseline=True)
    successes, failures = [], []
    # Same filesystem as the restored database; successful replacement is atomic.
    with tempfile.TemporaryDirectory(dir=db.parent, prefix="terminal-candidate-") as temp:
        candidate = Path(temp) / "candidate.duckdb"
        for name in plan(cadence):
            print(f"{name}: starting isolated refresh", flush=True)
            try:
                shutil.copyfile(db, candidate)
                run_job(str(candidate), name)
                valid_file(candidate)
                after = check_db(str(candidate), baseline=True)
                if any(after[t] < before[t] for t in FACT_TABLES):
                    raise RuntimeError("Fact table count decreased")
                os.replace(candidate, db)
                before = after
                successes.append(name)
                print(f"{name}: accepted", flush=True)
            except Exception as exc:
                failures.append(name)
                # Public workflow logs contain only job name and exception type.
                print(f"{name}: failed ({type(exc).__name__}); candidate discarded", file=sys.stderr, flush=True)
            finally:
                candidate.unlink(missing_ok=True)
                Path(str(candidate) + ".wal").unlink(missing_ok=True)
    valid_file(db)
    check_db(str(db), baseline=True)
    return successes, failures


def emit(successes, failures):
    print(f"Refresh summary: {len(successes)} succeeded, {len(failures)} failed.", flush=True)
    if failures:
        print("Failed pipelines: " + ", ".join(failures), flush=True)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write("publish=" + ("true" if successes else "false") + "\n")
            out.write("failed=" + ("true" if failures else "false") + "\n")
    elif failures:
        raise RuntimeError("One or more jobs failed")


def selftest():
    assert plan("daily") == ("fred", "curves", "prices")
    assert len(plan("weekly")) == 6
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "terminal.duckdb"
        db.write_bytes(b"initial")
        def fake_check(path, *, baseline):
            assert baseline and Path(path).is_file()
            return {t: 1 for t in TABLES}
        def fake_run(path, name):
            with Path(path).open("ab") as f:
                f.write(b":" + name.encode())
            if name == "curves":
                raise RuntimeError("synthetic provider failure")
        good, bad = refresh(db, "daily", run_job=fake_run, check_db=fake_check)
        assert good == ["fred", "prices"] and bad == ["curves"]
        assert db.read_bytes() == b"initial:fred:prices"
    print("Schedule plan and partial-failure isolation self-test passed.", flush=True)


if __name__ == "__main__":
    try:
        p = argparse.ArgumentParser()
        p.add_argument("cadence", choices=("daily", "weekly", "selftest"))
        p.add_argument("--db", type=Path)
        args = p.parse_args()
        if args.cadence == "selftest":
            selftest()
        elif args.db is None:
            p.error("--db is required")
        else:
            # One request per symbol in the scheduled EODHD pilot (5 maximum).
            os.environ["EODHD_MAX_ATTEMPTS"] = "1"
            emit(*refresh(args.db, args.cadence))
    except Exception as exc:
        print(f"Scheduled refresh failed ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(1)
