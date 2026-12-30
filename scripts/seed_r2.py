"""Seed only an absent R2 warehouse key; never overwrite an existing snapshot."""
import argparse
import os
from pathlib import Path
import sys
import tempfile

from botocore.exceptions import ClientError
from portable_runner import check
from r2_snapshot import client, sha, CURRENT, MAX_BYTES

STAGE = "initialization"


def require_absent(s3, bucket):
    try:
        s3.head_object(Bucket=bucket, Key=CURRENT)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("404", "NotFound", "NoSuchKey"):
            return
        raise
    raise RuntimeError("Snapshot already exists; refusing overwrite")


def main():
    global STAGE
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["preflight", "seed"])
    p.add_argument("--db", type=Path)
    a = p.parse_args()
    STAGE = "R2 preflight"
    s3 = client()
    bucket = os.environ["R2_BUCKET"]
    require_absent(s3, bucket)
    if a.mode == "preflight":
        print("R2 warehouse key absent; safe to seed.")
        return
    if not a.db:
        p.error("--db required")
    db = a.db.resolve()
    STAGE = "local database verification"
    if not db.is_file() or not 0 < db.stat().st_size <= MAX_BYTES or Path(str(db) + ".wal").exists():
        raise RuntimeError("Invalid file or safety limit exceeded")
    check(str(db), baseline=True)
    digest = sha(db)
    # R2 supports atomic conditional PutObject. Single PUT is capped below 4 GB.
    STAGE = "conditional R2 upload"
    with db.open("rb") as body:
        s3.put_object(Bucket=bucket, Key=CURRENT, Body=body, ContentLength=db.stat().st_size,
                      IfNoneMatch="*", Metadata={"sha256": digest})
    STAGE = "R2 readback SHA-256 verification"
    head = s3.head_object(Bucket=bucket, Key=CURRENT)
    if head["ContentLength"] != db.stat().st_size or head.get("Metadata", {}).get("sha256") != digest:
        raise RuntimeError("Remote metadata mismatch")
    with tempfile.TemporaryDirectory() as tmp:
        downloaded = Path(tmp) / "verify.duckdb"
        s3.download_file(bucket, CURRENT, str(downloaded))
        if sha(downloaded) != digest:
            raise RuntimeError("Remote file checksum mismatch")
        check(str(downloaded), baseline=True)
    print("Initial R2 snapshot published and independently read back; SHA-256 and warehouse checks passed.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"R2 seed failed during {STAGE} ({type(exc).__name__}); existing objects were not deleted.", file=sys.stderr)
        sys.exit(1)
