"""Download only the private R2 snapshot to an ignored local research file."""
import getpass
import os
from pathlib import Path
import sys
import tempfile

from r2_snapshot import client, sha, MAX_BYTES, CURRENT
from portable_runner import check

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "data" / "research-snapshot.duckdb"

def settings():
    if not os.environ.get("R2_ENDPOINT"):
        os.environ["R2_ENDPOINT"] = input("R2 S3 endpoint: ").strip()
    if not os.environ.get("R2_BUCKET"):
        os.environ["R2_BUCKET"] = input("R2 bucket name: ").strip()
    for name in ("R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY"):
        if not os.environ.get(name):
            os.environ[name] = getpass.getpass(name + " (read-only token): ").strip()

def sync():
    settings()
    s3=client()
    bucket=os.environ["R2_BUCKET"]
    head=s3.head_object(Bucket=bucket,Key=CURRENT)
    size=head["ContentLength"]
    digest=head.get("Metadata",{}).get("sha256")
    if not digest or not 0 < size <= MAX_BYTES:
        raise RuntimeError("Snapshot lacks a checksum or exceeds safety cap")
    DEST.parent.mkdir(parents=True,exist_ok=True)
    if Path(str(DEST)+".wal").exists():
        raise RuntimeError("Local snapshot contains uncheckpointed writes")
    if DEST.is_file() and DEST.stat().st_size==size and sha(DEST)==digest:
        check(str(DEST),baseline=True)
        print("Local research snapshot is already current and verified.")
        return
    with tempfile.TemporaryDirectory(dir=DEST.parent,prefix="research-download-") as tmp:
        path=Path(tmp)/"download.duckdb"
        s3.download_file(bucket,CURRENT,str(path))
        if path.stat().st_size!=size or sha(path)!=digest:
            raise RuntimeError("Snapshot checksum mismatch")
        if s3.head_object(Bucket=bucket,Key=CURRENT)["ETag"]!=head["ETag"]:
            raise RuntimeError("Remote snapshot changed; retry later")
        check(str(path),baseline=True)
        os.chmod(path,0o600)
        os.replace(path,DEST)
    print("Verified private snapshot ready at data/research-snapshot.duckdb")

if __name__=="__main__":
    try:
        sync()
    except Exception as exc:
        print(f"Snapshot sync failed ({type(exc).__name__}); existing local copy preserved.",file=sys.stderr)
        sys.exit(1)
