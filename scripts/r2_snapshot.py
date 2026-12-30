"""Private R2 snapshot transport. One writer only; never upload GitHub artifacts."""
import argparse
import hashlib
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

import boto3
from botocore.config import Config
from portable_runner import check

CURRENT = "terminal/current.duckdb"
PREVIOUS = "terminal/previous.duckdb"
# Keep two snapshots below the 10 GB free tier with spare headroom.
# Fail closed before larger copies require a new storage design.
MAX_BYTES = 4_000_000_000


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def client():
    endpoint = os.environ["R2_ENDPOINT"]
    url = urlsplit(endpoint)
    if (url.scheme != "https" or not url.hostname or not url.hostname.endswith(".r2.cloudflarestorage.com")
            or url.username or url.password or url.path not in ("", "/")
            or url.query or url.fragment or url.port):
        raise ValueError("R2 endpoint required")
    return boto3.client("s3", endpoint_url=endpoint, region_name="auto",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        config=Config(signature_version="s3v4", retries={"max_attempts": 4}))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("task", choices=["pull", "push"])
    p.add_argument("db", type=Path)
    args = p.parse_args()
    db = args.db.resolve()
    etag = db.with_suffix(".etag")
    s3 = client()
    bucket = os.environ["R2_BUCKET"]
    head = s3.head_object(Bucket=bucket, Key=CURRENT)  # No empty-file fallback.
    if head["ContentLength"] > MAX_BYTES:
        raise RuntimeError("Snapshot exceeds safety ceiling")
    if args.task == "pull":
        if db.exists():
            raise RuntimeError("Refusing to replace local file")
        db.parent.mkdir(parents=True, exist_ok=True)
        s3.download_file(bucket, CURRENT, str(db))
        if db.stat().st_size != head["ContentLength"]:
            raise RuntimeError("Incomplete snapshot")
        expected = head.get("Metadata", {}).get("sha256")
        if expected and sha(db) != expected:
            raise RuntimeError("Snapshot checksum mismatch")
        if s3.head_object(Bucket=bucket, Key=CURRENT)["ETag"] != head["ETag"]:
            raise RuntimeError("Snapshot changed during download")
        check(str(db), baseline=True)
        etag.write_text(head["ETag"])
        print("Private snapshot restored and checked")
    else:
        if not db.is_file() or db.stat().st_size > MAX_BYTES:
            raise RuntimeError("Snapshot missing or too large")
        if Path(str(db) + ".wal").exists():
            raise RuntimeError("Database has uncheckpointed writes")
        if etag.read_text() != head["ETag"]:
            raise RuntimeError("Remote snapshot changed since restore")
        check(str(db), baseline=True)
        digest = sha(db)
        # Keep the last working snapshot before publishing the replacement.
        # Workflow concurrency serializes jobs; do not write this bucket elsewhere.
        s3.copy_object(Bucket=bucket, Key=PREVIOUS,
                       CopySource={"Bucket": bucket, "Key": CURRENT},
                       CopySourceIfMatch=head["ETag"])
        if s3.head_object(Bucket=bucket, Key=CURRENT)["ETag"] != head["ETag"]:
            raise RuntimeError("Remote snapshot changed before publish")
        s3.upload_file(str(db), bucket, CURRENT, ExtraArgs={"Metadata": {"sha256": digest}})
        published = s3.head_object(Bucket=bucket, Key=CURRENT)
        if published["ContentLength"] != db.stat().st_size or published.get("Metadata", {}).get("sha256") != digest:
            raise RuntimeError("Published snapshot did not verify")
        print("Private snapshot published; previous retained")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Private snapshot operation failed ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(1)
