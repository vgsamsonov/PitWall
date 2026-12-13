"""SQLite backup and restore helper. Run in the PitWall image via experiment.py."""
import argparse
import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

DATA = Path("/app/data/pitwall.db")
COPY = Path("/backup/pitwall.bak")
META = COPY.with_name("snapshot.json")


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(path):
    # A standalone backup has no live WAL. Never modify it while checking.
    with closing(sqlite3.connect(path.as_uri() + "?immutable=1", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")
        if db.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("Broken foreign keys")
        return db.execute("SELECT COUNT(*) FROM strategies").fetchone()[0]


def save():
    if COPY.exists() or META.exists():
        raise FileExistsError("Choose an unused backup directory")
    with TemporaryDirectory() as tmp:
        target = Path(tmp) / "snapshot.db"
        with closing(sqlite3.connect(DATA.as_uri() + "?mode=ro", uri=True)) as src:
            # First read pins the snapshot. The isolated test has no other writers.
            src.execute("BEGIN")
            count = src.execute("SELECT COUNT(*) FROM strategies").fetchone()[0]
            instant = utc()
            with closing(sqlite3.connect(target)) as dst:
                src.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")
            src.rollback()
        if verify(target) != count:
            raise ValueError("Backup row count mismatch")
        with target.open("rb") as source, COPY.open("xb") as out:
            shutil.copyfileobj(source, out)
        if digest(COPY) != digest(target):
            raise ValueError("Export checksum mismatch")
    info = dict(snapshot_utc=instant, strategies=count, sha256=digest(COPY),
                file=COPY.name, bytes=COPY.stat().st_size, integrity="ok")
    META.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    return info


def restore():
    if any(DATA.parent.iterdir()):
        raise FileExistsError("Refusing to overwrite a non-empty data volume")
    info = json.loads(META.read_text(encoding="utf-8"))
    if digest(COPY) != info["sha256"] or verify(COPY) != info["strategies"]:
        raise ValueError("Backup checksum or count mismatch")
    with COPY.open("rb") as src, DATA.open("xb") as out:
        shutil.copyfileobj(src, out)
    if digest(DATA) != info["sha256"] or verify(DATA) != info["strategies"]:
        raise ValueError("Restored file failed verification")
    return dict(target=str(DATA), clean_volume=True, verified_sha256=digest(DATA),
                strategies=info["strategies"], integrity="ok")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["backup", "restore"])
    args = parser.parse_args()
    print(json.dumps(save() if args.action == "backup" else restore()))
