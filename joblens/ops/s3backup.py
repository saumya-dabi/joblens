"""Nightly S3 backup of the job catalog on the EC2 host: `joblens ops s3-backup [--dry-run] [--bucket B] [--prefix P]`.

Run by joblens-s3backup.timer (21:30Z = 03:00 IST). The catalog (data/joblens.db, ~8.7 GB SQLite in WAL mode, written
by the ingest timers, plus data/vectors/ and data/seeds/dead/) lives only on the EC2 disk; user data goes to Supabase.

Steps, each one memory-light (streamed, 8 MB reads, 64 MB upload parts):
  1. clear temp files a killed run left (`s3backup-*` in the backup dir; remote-deploy's pre-<sha>.db are not touched),
     then refuse (exit 2) unless the backup dir has >= db + wal + 1 GB free.
  2. snapshot: sqlite3's online backup API in one step (source opened `mode=ro`, like remote-deploy.sh backup_db),
     into a temp file in /srv/joblens/shared/backups (same filesystem as the DB). The snapshot is switched to
     journal_mode=DELETE so it is one self-contained file.
  3. PRAGMA quick_check on the SNAPSHOT (never on the live DB); anything but "ok" uploads nothing (exit 1).
  4. stream the snapshot through gzip into a multipart upload: s3://BUCKET/PREFIX/YYYY-MM-DD/joblens.db.gz (UTC date),
     hashing the uncompressed bytes on the way; then a tar.gz of vectors/ and seeds/dead/ (no *.tmp) as vectors.tar.gz.
  5. manifest.json last (sizes, sha256 of the uncompressed snapshot, user_version, schema version, jobs count, release
     sha from `readlink /srv/joblens/current`): a dated prefix without manifest.json is an incomplete backup.
  6. finally: the temp snapshot is deleted and an unfinished multipart upload is aborted, on success or failure.

Prints ONE JSON line (also appended to logs/s3backup.jsonl). Exit 0 ok, 1 failed (quick_check, upload, ...), 2 refused
(low disk, no DB, no backup dir). Objects are SSE-S3 (AES256); the bucket lifecycle expires `catalog/` after 7 days, so
a different --prefix is kept until deleted by hand.

S3 client: botocore (boto3's low-level core, no s3transfer). Credentials come from botocore's default chain, which on
EC2 is the instance role `joblens-ec2-role` via IMDSv2; nothing here reads, logs or prints them. The gzip stream has no
size known up front, so the multipart upload is driven by hand (create / upload_part / complete / abort), with a CRC32
checksum per part declared on create (botocore >= 1.36 adds one to every part by default; declaring it keeps the
upload's checksum mode unambiguous and lets S3 verify each part).
"""

from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import json
import os
import shutil
import signal
import sqlite3
import tarfile
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

DEFAULT_BUCKET = "joblens-backups-788575282739"
DEFAULT_PREFIX = "catalog/"
DEFAULT_REGION = "ap-south-1"
DEFAULT_BACKUP_DIR = "/srv/joblens/shared/backups"
DEFAULT_CURRENT = "/srv/joblens/current"
PART_SIZE = (
    64 * 2**20
)  # S3 parts: >= 5 MiB except the last; 64 MiB keeps 10k parts far above the catalog size
READ_CHUNK = 8 * 2**20
HEADROOM = 2**30  # free space needed beyond the snapshot itself
TMP_PREFIX = "s3backup-"
SSE = "AES256"
CHECKSUM = "CRC32"  # declared on create, sent per part (botocore computes it), listed on complete


class Refused(Exception):
    """A precondition does not hold: exit 2, nothing was uploaded."""


class Failed(Exception):
    """The backup ran and went wrong: exit 1."""


def make_client(region: str):
    """A botocore S3 client: default credential chain (EC2 instance role through IMDSv2), standard retries."""
    import botocore.session
    from botocore.config import Config

    session = botocore.session.get_session()
    cfg = Config(
        retries={"mode": "standard", "max_attempts": 8},
        connect_timeout=20,
        read_timeout=300,
        tcp_keepalive=True,
    )
    return session.create_client("s3", region_name=region, config=cfg)


def quick_check(path: Path | str) -> str:
    """PRAGMA quick_check of a database file, rows joined by newlines ("ok" when healthy). Read-only."""
    conn = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True)
    try:
        return "\n".join(str(r[0]) for r in conn.execute("PRAGMA quick_check"))
    finally:
        conn.close()


def snapshot(db: Path, dest: Path) -> None:
    """One-step online backup of db (opened read-only) into dest: one consistent snapshot, WAL content included."""
    source = sqlite3.connect(f"file:{quote(str(db))}?mode=ro", uri=True, timeout=60)
    try:
        target = sqlite3.connect(dest)
        try:
            source.backup(target)  # pages=-1: a single step, so the copy is one consistent read transaction
            target.execute("PRAGMA journal_mode=DELETE")  # self-contained file: no -wal / -shm to ship
        finally:
            target.close()
    finally:
        source.close()


def describe(path: Path) -> dict[str, Any]:
    """user_version, max schema_migrations version and jobs count of the snapshot (None where a table is missing)."""
    conn = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True)
    try:
        out: dict[str, Any] = {"user_version": conn.execute("PRAGMA user_version").fetchone()[0]}
        for key, sql in (
            ("schema_version", "SELECT MAX(version) FROM schema_migrations"),
            ("jobs", "SELECT count(*) FROM jobs"),
        ):
            try:
                out[key] = conn.execute(sql).fetchone()[0]
            except sqlite3.Error:
                out[key] = None
        return out
    finally:
        conn.close()


class S3Stream:
    """A write-only file object that uploads what it is given to s3://bucket/key in part_size parts.

    Below one part it ends as a single PutObject; otherwise CreateMultipartUpload / UploadPart / Complete. abort()
    cancels an unfinished multipart upload (no orphan parts). In dry-run mode it only counts and hashes."""

    def __init__(self, client, bucket: str, key: str, content_type: str, part_size: int, dry_run: bool):
        self.client, self.bucket, self.key = client, bucket, key
        self.content_type, self.part_size, self.dry_run = content_type, part_size, dry_run
        self.buf = bytearray()
        self.parts: list[dict[str, Any]] = []
        self.upload_id: str | None = None
        self.done = False
        self.bytes = 0
        self.sha = hashlib.sha256()

    def write(self, data) -> int:
        n = len(data)
        self.bytes += n
        self.sha.update(data)
        if self.dry_run:
            return n
        self.buf += data
        while len(self.buf) >= self.part_size:
            chunk = self.buf[: self.part_size]
            del self.buf[: self.part_size]
            self._send(chunk)
        return n

    def flush(self) -> None:  # gzip/tarfile call it; parts are sent by size, not on flush
        pass

    def _send(self, chunk: bytearray) -> None:
        if self.upload_id is None:
            r = self.client.create_multipart_upload(
                Bucket=self.bucket,
                Key=self.key,
                ContentType=self.content_type,
                ServerSideEncryption=SSE,
                ChecksumAlgorithm=CHECKSUM,
            )
            self.upload_id = r["UploadId"]
        number = len(self.parts) + 1
        r = self.client.upload_part(
            Bucket=self.bucket,
            Key=self.key,
            UploadId=self.upload_id,
            PartNumber=number,
            Body=bytes(chunk),
            ChecksumAlgorithm=CHECKSUM,
        )
        part = {"ETag": r["ETag"], "PartNumber": number}
        if r.get("ChecksumCRC32"):  # S3 verifies every part's CRC32 again on complete
            part["ChecksumCRC32"] = r["ChecksumCRC32"]
        self.parts.append(part)

    def finish(self) -> None:
        if self.dry_run:
            self.done = True
            return
        if self.upload_id is None:
            self.client.put_object(
                Bucket=self.bucket,
                Key=self.key,
                Body=bytes(self.buf),
                ContentType=self.content_type,
                ServerSideEncryption=SSE,
            )
        else:
            if self.buf:
                self._send(self.buf)
            self.client.complete_multipart_upload(
                Bucket=self.bucket,
                Key=self.key,
                UploadId=self.upload_id,
                MultipartUpload={"Parts": self.parts},
            )
        self.buf = bytearray()
        self.done = True

    def abort(self) -> None:
        if self.upload_id is None or self.done:
            return
        with contextlib.suppress(Exception):  # best effort; the caller is already reporting the first error
            self.client.abort_multipart_upload(Bucket=self.bucket, Key=self.key, UploadId=self.upload_id)


def _release(current_link: Path) -> str | None:
    try:
        return Path(os.readlink(current_link)).name or None
    except OSError:
        return None


def _catalog_files(data_dir: Path) -> list[tuple[Path, str]]:
    """(path, arcname) for vectors/ (manifest.json first, so every segment it names was written before it was read)
    and seeds/dead/. Temp files of a running embed (*.tmp) are skipped."""
    out: list[tuple[Path, str]] = []
    for sub in ("vectors", "seeds/dead"):
        root = data_dir / sub
        if not root.is_dir():
            continue
        files = sorted(p for p in root.rglob("*") if p.is_file() and not p.name.endswith(".tmp"))
        files.sort(key=lambda p: p.name != "manifest.json")  # stable: manifest.json first, the rest by path
        out += [(p, f"{sub}/{p.relative_to(root).as_posix()}") for p in files]
    return out


def _upload_db(snap: Path, stream: S3Stream) -> tuple[str, int]:
    """gzip-stream the snapshot into the S3 stream; returns sha256 and size of the UNcompressed snapshot."""
    raw = hashlib.sha256()
    size = 0
    with (
        open(snap, "rb") as src,
        gzip.GzipFile(filename="joblens.db", mode="wb", compresslevel=6, fileobj=stream, mtime=0) as gz,  # type: ignore[arg-type]
    ):
        while chunk := src.read(READ_CHUNK):
            raw.update(chunk)
            size += len(chunk)
            gz.write(chunk)
    stream.finish()
    return raw.hexdigest(), size


def _upload_tar(data_dir: Path, stream: S3Stream) -> tuple[int, int]:
    """Stream a tar.gz of vectors/ + seeds/dead/ into the S3 stream; returns (files, uncompressed bytes)."""
    files = total = 0
    with tarfile.open(fileobj=stream, mode="w|gz", format=tarfile.PAX_FORMAT) as tar:
        for path, arcname in _catalog_files(data_dir):
            try:
                with open(path, "rb") as fh:  # opened before gettarinfo: a segment compacted away is skipped
                    info = tar.gettarinfo(fileobj=fh, arcname=arcname)
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    tar.addfile(info, fh)
            except FileNotFoundError:
                continue
            files += 1
            total += info.size
    stream.finish()
    return files, total


def run_backup(
    *,
    db_path: Path,
    bucket: str,
    prefix: str = DEFAULT_PREFIX,
    data_dir: Path | None = None,
    backup_dir: Path = Path(DEFAULT_BACKUP_DIR),
    current_link: Path = Path(DEFAULT_CURRENT),
    dry_run: bool = False,
    client=None,
    region: str = DEFAULT_REGION,
    now: datetime | None = None,
    part_size: int = PART_SIZE,
    disk_usage: Callable[[Path], Any] = shutil.disk_usage,
) -> tuple[int, dict[str, Any]]:
    """The whole backup. Returns (exit code, summary dict). Never raises for an expected failure."""
    started = time.monotonic()
    now = now or datetime.now(UTC)
    db_path, backup_dir = Path(db_path), Path(backup_dir)
    data_dir = Path(data_dir) if data_dir else db_path.parent
    base = f"{prefix.strip('/')}/{now.astimezone(UTC):%Y-%m-%d}/"
    keys = {
        "db": base + "joblens.db.gz",
        "vectors": base + "vectors.tar.gz",
        "manifest": base + "manifest.json",
    }
    summary: dict[str, Any] = {
        "ok": False,
        "dry_run": dry_run,
        "bucket": bucket,
        "keys": list(keys.values()),
    }
    snap: Path | None = None
    streams: list[S3Stream] = []
    try:
        if not db_path.is_file():
            raise Refused(f"database not found: {db_path}")
        if not backup_dir.is_dir():
            raise Refused(f"backup dir not found: {backup_dir}")
        for stale in backup_dir.glob(TMP_PREFIX + "*"):  # a run killed mid-way (SIGKILL, power) left these
            stale.unlink(missing_ok=True)
        wal = db_path.with_name(db_path.name + "-wal")
        need = db_path.stat().st_size + (wal.stat().st_size if wal.exists() else 0) + HEADROOM
        free = disk_usage(backup_dir).free
        if free < need:
            raise Refused(
                f"need {need / 2**30:.1f} GB free in {backup_dir} for the snapshot, have {free / 2**30:.1f} GB"
            )

        fd, name = tempfile.mkstemp(prefix=f"{TMP_PREFIX}{now:%Y-%m-%d}-", suffix=".db", dir=backup_dir)
        os.close(fd)
        snap = Path(name)
        snapshot(db_path, snap)
        result = quick_check(snap)
        if result != "ok":
            raise Failed(f"quick_check on the snapshot: {result[:300]}")
        facts = describe(snap)
        summary.update(facts)

        if client is None and not dry_run:
            try:
                client = make_client(region)
            except ImportError as e:
                raise Failed(f"botocore is not installed in this venv ({e})") from e
        db_stream = S3Stream(client, bucket, keys["db"], "application/gzip", part_size, dry_run)
        streams.append(db_stream)
        sha, size = _upload_db(snap, db_stream)
        snap.unlink(missing_ok=True)  # free the disk before the (smaller) vectors pass
        tar_stream = S3Stream(client, bucket, keys["vectors"], "application/gzip", part_size, dry_run)
        streams.append(tar_stream)
        files, raw_bytes = _upload_tar(data_dir, tar_stream)

        manifest = {
            "created_at": now.astimezone(UTC).isoformat(timespec="seconds"),
            "bucket": bucket,
            "keys": keys,
            "release": _release(current_link),
            "user_version": facts["user_version"],
            "schema_version": facts["schema_version"],
            "jobs": facts["jobs"],
            "quick_check": result,
            "db": {
                "bytes": size,
                "sha256": sha,
                "gz_bytes": db_stream.bytes,
                "gz_sha256": db_stream.sha.hexdigest(),
            },
            "vectors": {
                "files": files,
                "bytes": raw_bytes,
                "gz_bytes": tar_stream.bytes,
                "gz_sha256": tar_stream.sha.hexdigest(),
            },
        }
        body = json.dumps(manifest, indent=1, sort_keys=True).encode()
        if not dry_run:
            client.put_object(
                Bucket=bucket,
                Key=keys["manifest"],
                Body=body,
                ContentType="application/json",
                ServerSideEncryption=SSE,
            )
        summary.update(
            ok=True,
            release=manifest["release"],
            db_bytes=size,
            db_sha256=sha,
            db_gz_bytes=db_stream.bytes,
            vectors_files=files,
            vectors_gz_bytes=tar_stream.bytes,
        )
        return 0, summary
    except Refused as e:
        summary["error"] = str(e)
        return 2, summary
    except (Exception, KeyboardInterrupt, SystemExit) as e:  # SIGTERM (timeout/stop) arrives as SystemExit
        summary["error"] = (str(e) if isinstance(e, Failed) else f"{type(e).__name__}: {e}")[:500]
        return 1, summary
    finally:
        for s in streams:
            s.abort()
        if snap is not None:
            for p in (snap, snap.with_name(snap.name + "-journal")):
                with contextlib.suppress(OSError):
                    p.unlink()
        summary["seconds"] = round(time.monotonic() - started, 1)


def add_parser(ops_sub) -> None:
    p = ops_sub.add_parser(
        "s3-backup",
        help="snapshot the job catalog (DB + vectors) and upload it to S3 (EC2 nightly timer)",
    )
    p.add_argument(
        "--dry-run", action="store_true", help="snapshot, quick_check and compress; upload nothing"
    )
    p.add_argument("--bucket", default=None, help=f"default: $JOBLENS_S3BACKUP_BUCKET or {DEFAULT_BUCKET}")
    p.add_argument(
        "--prefix",
        default=DEFAULT_PREFIX,
        help="key prefix (default catalog/; only catalog/ expires after 7 days by the bucket lifecycle)",
    )
    p.set_defaults(func=cmd_s3_backup)


def _sigterm(
    signum, frame
):  # systemd stop/timeout: unwind through finally (abort the upload, delete the snapshot)
    raise SystemExit(143)


def cmd_s3_backup(args: argparse.Namespace) -> int:
    from joblens.config import get_settings
    from joblens.ops import emit

    with contextlib.suppress(ValueError):  # only possible in the main thread
        signal.signal(signal.SIGTERM, _sigterm)
    code, summary = run_backup(
        db_path=get_settings().db_path,
        bucket=args.bucket or os.environ.get("JOBLENS_S3BACKUP_BUCKET") or DEFAULT_BUCKET,
        prefix=args.prefix,
        backup_dir=Path(os.environ.get("JOBLENS_S3BACKUP_DIR") or DEFAULT_BACKUP_DIR),
        current_link=Path(os.environ.get("JOBLENS_S3BACKUP_CURRENT") or DEFAULT_CURRENT),
        dry_run=args.dry_run,
        region=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or DEFAULT_REGION,
    )
    emit("s3backup", "s3-backup", **summary)
    return code
