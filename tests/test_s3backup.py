"""`joblens ops s3-backup` (EC2 catalog backup): a consistent sqlite3 online-backup snapshot, PRAGMA quick_check on the
snapshot, streamed gzip multipart upload of the DB and a tar of vectors/ + seeds/dead/, a manifest, temp files gone.

Fictional data only, tmp dirs only, and a fake S3 client injected into run_backup (no network, no credentials)."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import sqlite3
import tarfile
from collections import namedtuple
from datetime import UTC, datetime
from pathlib import Path

import pytest

from joblens import cli
from joblens.ops import s3backup

ROOT = Path(__file__).resolve().parents[1]
AWS_UNITS = ROOT / "deploy" / "aws" / "systemd"
NOW = datetime(2026, 11, 3, 21, 31, 5, tzinfo=UTC)
BUCKET = "fictional-backups-bucket"
Usage = namedtuple("Usage", "total used free")


class FakeS3:
    """The five S3 calls run_backup makes, kept in memory. fail_on_part=N raises on the Nth upload_part."""

    def __init__(self, fail_on_part: int | None = None):
        self.objects: dict[str, bytes] = {}
        self.uploads: dict[str, dict] = {}
        self.aborted: list[str] = []
        self.part_calls = 0
        self.fail_on_part = fail_on_part
        self.extra: dict[str, dict] = {}

    def create_multipart_upload(self, Bucket, Key, **kw):
        assert Bucket == BUCKET
        uid = f"upload-{len(self.uploads)}"
        self.uploads[uid] = {"Key": Key, "parts": {}}
        self.extra[Key] = kw
        assert kw["ChecksumAlgorithm"] == "CRC32"
        return {"UploadId": uid}

    def upload_part(self, Bucket, Key, UploadId, PartNumber, Body, **kw):
        assert kw == {"ChecksumAlgorithm": "CRC32"}
        assert isinstance(Body, bytes)
        self.part_calls += 1
        if self.fail_on_part is not None and self.part_calls >= self.fail_on_part:
            raise ConnectionError("fictional network failure")
        self.uploads[UploadId]["parts"][PartNumber] = bytes(Body)
        return {"ETag": f'"etag-{PartNumber}"', "ChecksumCRC32": f"crc{PartNumber}=="}

    def complete_multipart_upload(self, Bucket, Key, UploadId, MultipartUpload):
        parts = self.uploads[UploadId]["parts"]
        nums = [p["PartNumber"] for p in MultipartUpload["Parts"]]
        assert [p["ChecksumCRC32"] for p in MultipartUpload["Parts"]] == [f"crc{n}==" for n in nums]
        assert nums == sorted(parts) == list(range(1, len(parts) + 1))
        self.objects[Key] = b"".join(parts[n] for n in nums)
        return {}

    def abort_multipart_upload(self, Bucket, Key, UploadId):
        self.aborted.append(Key)
        return {}

    def put_object(self, Bucket, Key, Body, **kw):
        assert Bucket == BUCKET
        self.objects[Key] = bytes(Body)
        self.extra[Key] = kw
        return {}


def _make_world(tmp_path: Path, jobs: int = 40):
    """shared/data/{joblens.db (WAL, user_version 7), vectors/, seeds/dead/}, shared/backups, a releases/<sha> link."""
    shared = tmp_path / "srv" / "shared"
    data = shared / "data"
    (data / "vectors").mkdir(parents=True)
    (data / "seeds" / "dead").mkdir(parents=True)
    (shared / "backups").mkdir()
    db = data / "joblens.db"
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")  # keep the rows in the WAL: the snapshot must still see them
    conn.execute("PRAGMA user_version=7")
    conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY)")
    conn.executemany("INSERT INTO schema_migrations VALUES (?)", [(1,), (2,), (14,)])
    conn.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, title TEXT, body TEXT)")
    conn.executemany(  # incompressible bodies: the gzip stream spans several 4 KB test parts
        "INSERT INTO jobs (title, body) VALUES (?, ?)",
        [(f"Fictional Engineer {i}", os.urandom(400).hex()) for i in range(jobs)],
    )
    conn.commit()
    (data / "vectors" / "manifest.json").write_text('{"model": "fictional", "segments": ["title_00001.npy"]}')
    (data / "vectors" / "title_00001.npy").write_bytes(b"\x93NUMPY fictional vector bytes" * 50)
    (data / "vectors" / "title_00002.npy.tmp").write_bytes(
        b"half-written"
    )  # an embed run's tmp: never shipped
    (data / "seeds" / "dead" / "greenhouse.tsv").write_text("fictional-board\t2026-11-01\t404\n")
    release = tmp_path / "srv" / "releases" / "0123456789abcdef0123456789abcdef01234567"
    release.mkdir(parents=True)
    current = tmp_path / "srv" / "current"
    current.symlink_to(release)
    return {"db": db, "data": data, "backups": shared / "backups", "current": current, "conn": conn}


def _run(world, **kw):
    args = {
        "db_path": world["db"],
        "data_dir": world["data"],
        "backup_dir": world["backups"],
        "bucket": BUCKET,
        "current_link": world["current"],
        "now": NOW,
        "part_size": 4096,  # small parts: the multipart path runs on a fictional DB of a few KB
    }
    args.update(kw)
    return s3backup.run_backup(**args)


def _leftovers(world) -> list[str]:
    return sorted(p.name for p in world["backups"].iterdir())


def test_snapshot_is_consistent_quick_checked_and_uploaded_under_the_dated_prefix(tmp_path):
    world = _make_world(tmp_path)
    s3 = FakeS3()
    code, summary = _run(world, client=s3)
    assert code == 0, summary
    day = "catalog/2026-11-03/"
    assert set(s3.objects) == {day + "joblens.db.gz", day + "vectors.tar.gz", day + "manifest.json"}
    assert s3.part_calls > 1  # really multipart
    snap = tmp_path / "restored.db"
    snap.write_bytes(gzip.decompress(s3.objects[day + "joblens.db.gz"]))
    r = sqlite3.connect(snap)
    assert r.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    assert (
        r.execute("SELECT count(*) FROM jobs").fetchone()[0] == 40
    )  # rows still in the live DB's WAL included
    assert r.execute("PRAGMA journal_mode").fetchone()[0] == "delete"  # a self-contained file, no -wal needed
    manifest = json.loads(s3.objects[day + "manifest.json"])
    assert manifest["db"]["sha256"] == hashlib.sha256(snap.read_bytes()).hexdigest()
    assert manifest["db"]["bytes"] == snap.stat().st_size
    assert manifest["db"]["gz_bytes"] == len(s3.objects[day + "joblens.db.gz"])
    assert manifest["user_version"] == 7
    assert manifest["schema_version"] == 14
    assert manifest["jobs"] == 40
    assert manifest["quick_check"] == "ok"
    assert manifest["release"] == "0123456789abcdef0123456789abcdef01234567"
    assert manifest["created_at"] == "2026-11-03T21:31:05+00:00"
    assert manifest["vectors"]["gz_bytes"] == len(s3.objects[day + "vectors.tar.gz"])
    assert manifest["vectors"]["files"] == 3  # manifest.json + 1 segment + 1 dead-seed list
    assert summary["ok"] is True and summary["dry_run"] is False
    assert summary["keys"] == [day + "joblens.db.gz", day + "vectors.tar.gz", day + "manifest.json"]
    assert summary["db_sha256"] == manifest["db"]["sha256"]
    assert _leftovers(world) == []  # temp snapshot deleted
    for key in s3.objects:  # SSE-S3 asked for explicitly on every object
        assert s3.extra[key].get("ServerSideEncryption") == "AES256", key


def test_vectors_tar_holds_vectors_and_dead_seeds_but_no_tmp_files(tmp_path):
    world = _make_world(tmp_path)
    s3 = FakeS3()
    assert _run(world, client=s3)[0] == 0
    with tarfile.open(
        fileobj=io.BytesIO(s3.objects["catalog/2026-11-03/vectors.tar.gz"]), mode="r:gz"
    ) as tar:
        names = sorted(tar.getnames())
        assert names == ["seeds/dead/greenhouse.tsv", "vectors/manifest.json", "vectors/title_00001.npy"]
        assert tar.extractfile("seeds/dead/greenhouse.tsv").read() == b"fictional-board\t2026-11-01\t404\n"


def test_quick_check_runs_on_the_snapshot_and_a_bad_result_uploads_nothing(tmp_path, monkeypatch):
    world = _make_world(tmp_path)
    seen: list[Path] = []

    def bad_check(path):
        seen.append(Path(path))
        return "*** in database main ***\nPage 7: btree corrupt (fictional)"

    monkeypatch.setattr(s3backup, "quick_check", bad_check)
    s3 = FakeS3()
    code, summary = _run(world, client=s3)
    assert code == 1
    assert summary["ok"] is False and "quick_check" in summary["error"]
    assert len(seen) == 1 and seen[0] != world["db"] and seen[0].parent == world["backups"]
    assert s3.objects == {} and s3.uploads == {}
    assert _leftovers(world) == []


def test_refuses_with_exit_2_when_the_backup_disk_is_short(tmp_path):
    world = _make_world(tmp_path)
    need = world["db"].stat().st_size + (world["db"].parent / "joblens.db-wal").stat().st_size + 2**30
    s3 = FakeS3()
    code, summary = _run(world, client=s3, disk_usage=lambda p: Usage(10 * 2**30, 0, need - 1))
    assert code == 2
    assert summary["ok"] is False and "free" in summary["error"] and "GB" in summary["error"]
    assert s3.objects == {} and s3.uploads == {}
    assert _leftovers(world) == []
    code, _ = _run(world, client=FakeS3(), disk_usage=lambda p: Usage(10 * 2**30, 0, need))
    assert code == 0


def test_missing_db_is_a_refusal(tmp_path):
    world = _make_world(tmp_path)
    code, summary = _run(world, client=FakeS3(), db_path=world["data"] / "nope.db")
    assert code == 2 and "not found" in summary["error"]


def test_upload_failure_aborts_the_multipart_upload_and_removes_temp_files(tmp_path):
    world = _make_world(tmp_path)
    s3 = FakeS3(fail_on_part=2)
    code, summary = _run(world, client=s3)
    assert code == 1
    assert summary["ok"] is False and "ConnectionError" in summary["error"]
    assert s3.aborted == ["catalog/2026-11-03/joblens.db.gz"]
    assert "catalog/2026-11-03/manifest.json" not in s3.objects  # no manifest = no complete backup that day
    assert _leftovers(world) == []


def test_dry_run_builds_everything_but_uploads_nothing(tmp_path):
    world = _make_world(tmp_path)
    s3 = FakeS3()
    code, summary = _run(world, client=s3, dry_run=True)
    assert code == 0, summary
    assert s3.objects == {} and s3.uploads == {} and s3.part_calls == 0
    assert summary["dry_run"] is True and summary["ok"] is True
    assert summary["keys"][0] == "catalog/2026-11-03/joblens.db.gz"
    assert summary["jobs"] == 40 and summary["db_gz_bytes"] > 0
    assert _leftovers(world) == []


def test_dry_run_never_builds_an_s3_client(tmp_path, monkeypatch):
    world = _make_world(tmp_path)

    def boom(region):
        raise AssertionError("dry run must not touch S3")

    monkeypatch.setattr(s3backup, "make_client", boom)
    assert _run(world, dry_run=True)[0] == 0


def test_prefix_is_normalised_and_stale_temp_files_from_a_crash_are_cleared(tmp_path):
    world = _make_world(tmp_path)
    (world["backups"] / "s3backup-2026-11-02-abc.db").write_bytes(b"stale")  # killed run
    (world["backups"] / "pre-0123abc.db").write_bytes(b"deploy backup")  # remote-deploy's: never touched
    s3 = FakeS3()
    code, summary = _run(world, client=s3, prefix="nightly")
    assert code == 0
    assert all(k.startswith("nightly/2026-11-03/") for k in s3.objects)
    assert _leftovers(world) == ["pre-0123abc.db"]


def test_small_objects_skip_multipart(tmp_path):
    world = _make_world(tmp_path)
    s3 = FakeS3()
    assert _run(world, client=s3, part_size=64 * 2**20)[0] == 0
    assert s3.uploads == {} and s3.part_calls == 0  # all three fit one PUT
    assert set(s3.objects) == {
        f"catalog/2026-11-03/{n}" for n in ("joblens.db.gz", "vectors.tar.gz", "manifest.json")
    }


def test_release_is_null_without_a_current_link(tmp_path):
    world = _make_world(tmp_path)
    s3 = FakeS3()
    assert _run(world, client=s3, current_link=tmp_path / "no-such-link")[0] == 0
    assert json.loads(s3.objects["catalog/2026-11-03/manifest.json"])["release"] is None


@pytest.fixture
def ops_log(tmp_path, monkeypatch):
    import joblens.ops as ops

    monkeypatch.setattr(ops, "LOG_DIR", tmp_path / "logs")  # never the checkout's logs/
    return tmp_path / "logs" / "s3backup.jsonl"


def test_cli_prints_one_json_line_and_returns_the_exit_code(tmp_path, monkeypatch, capsys, ops_log):
    world = _make_world(tmp_path)
    monkeypatch.setenv("JOBLENS_DB_PATH", str(world["db"]))
    monkeypatch.setenv("JOBLENS_S3BACKUP_DIR", str(world["backups"]))
    monkeypatch.setenv("JOBLENS_S3BACKUP_CURRENT", str(world["current"]))
    s3 = FakeS3()
    monkeypatch.setattr(s3backup, "make_client", lambda region: s3)
    code = cli.main(["ops", "s3-backup", "--bucket", BUCKET, "--prefix", "catalog/"])
    assert code == 0
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert len(lines) == 1
    out = json.loads(lines[0])
    assert out["event"] == "s3-backup" and out["ok"] is True and out["bucket"] == BUCKET
    assert len(s3.objects) == 3
    assert not re.search(r"(?i)aws_secret|secret_access|session_token", lines[0])
    assert json.loads(ops_log.read_text().splitlines()[-1])["ok"] is True


def test_cli_exit_code_2_on_refusal(tmp_path, monkeypatch, capsys, ops_log):
    world = _make_world(tmp_path)
    monkeypatch.setenv("JOBLENS_DB_PATH", str(world["data"] / "missing.db"))
    monkeypatch.setenv("JOBLENS_S3BACKUP_DIR", str(world["backups"]))
    assert cli.main(["ops", "s3-backup", "--bucket", BUCKET]) == 2
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["ok"] is False and "not found" in out["error"]


def test_cli_dry_run_flag(tmp_path, monkeypatch, capsys, ops_log):
    world = _make_world(tmp_path)
    monkeypatch.setenv("JOBLENS_DB_PATH", str(world["db"]))
    monkeypatch.setenv("JOBLENS_S3BACKUP_DIR", str(world["backups"]))
    monkeypatch.setattr(s3backup, "make_client", lambda region: pytest.fail("dry run built a client"))
    assert cli.main(["ops", "s3-backup", "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["dry_run"] is True and out["bucket"] == s3backup.DEFAULT_BUCKET


def test_real_client_factory_talks_to_s3_through_botocore(tmp_path, monkeypatch):
    """The real make_client against botocore's Stubber: the same calls run_backup makes, fictional credentials."""
    pytest.importorskip("botocore")
    from botocore.stub import ANY, Stubber

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAFICTIONAL0000000")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "fictional/secret/key")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    client = s3backup.make_client("ap-south-1")
    assert client.meta.region_name == "ap-south-1"
    world = _make_world(tmp_path, jobs=3)
    with Stubber(client) as stub:
        for name in ("joblens.db.gz", "vectors.tar.gz", "manifest.json"):
            stub.add_response(
                "put_object",
                {},
                {
                    "Bucket": BUCKET,
                    "Key": f"catalog/2026-11-03/{name}",
                    "Body": ANY,
                    "ServerSideEncryption": "AES256",
                    "ContentType": ANY,
                },
            )
        code, summary = _run(world, client=client, part_size=64 * 2**20)
        stub.assert_no_pending_responses()
    assert code == 0, summary
    # the multipart path, as botocore validates it: create, CRC32-checksummed parts, complete
    key = "catalog/2026-11-03/x.gz"
    with Stubber(client) as stub:
        stub.add_response(
            "create_multipart_upload",
            {"UploadId": "u1"},
            {
                "Bucket": BUCKET,
                "Key": key,
                "ContentType": "application/gzip",
                "ServerSideEncryption": "AES256",
                "ChecksumAlgorithm": "CRC32",
            },
        )
        for n in (1, 2, 3):
            stub.add_response(
                "upload_part",
                {"ETag": f'"e{n}"', "ChecksumCRC32": f"c{n}=="},
                {
                    "Bucket": BUCKET,
                    "Key": key,
                    "UploadId": "u1",
                    "PartNumber": n,
                    "Body": ANY,
                    "ChecksumAlgorithm": "CRC32",
                },
            )
        parts = [{"ETag": f'"e{n}"', "PartNumber": n, "ChecksumCRC32": f"c{n}=="} for n in (1, 2, 3)]
        stub.add_response(
            "complete_multipart_upload",
            {},
            {"Bucket": BUCKET, "Key": key, "UploadId": "u1", "MultipartUpload": {"Parts": parts}},
        )
        stream = s3backup.S3Stream(client, BUCKET, key, "application/gzip", part_size=8, dry_run=False)
        stream.write(b"0123456789abcdefghij")
        stream.finish()
        stream.abort()  # no-op once completed
        stub.assert_no_pending_responses()


# --- systemd units ---------------------------------------------------------------------------------------------------


def _directives(name: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in (AWS_UNITS / name).read_text().splitlines():
        m = re.match(r"^([A-Za-z]+)=(.*)$", line)
        if m:
            out.setdefault(m.group(1), []).append(m.group(2))
    return out


def test_s3backup_service_is_a_low_priority_oneshot_through_envexec():
    d = _directives("joblens-s3backup.service")
    assert d["Type"] == ["oneshot"] and d["User"] == ["joblens"] and d["Group"] == ["joblens"]
    (cmd,) = d["ExecStart"]
    assert cmd == (
        "/srv/joblens/current/.venv/bin/python -m joblens.ops.envexec /srv/joblens/shared/.env -- "
        "/srv/joblens/current/.venv/bin/joblens ops s3-backup"
    )
    assert d["Nice"] == ["15"] and d["IOSchedulingClass"] == ["idle"]
    assert d["TimeoutStartSec"] == ["3h"] and d["MemoryMax"] == ["600M"]
    assert int(d["CPUWeight"][0]) <= 20
    assert d["WorkingDirectory"] == ["/srv/joblens/current"]
    assert "network-online.target" in d["After"][0] and "network-online.target" in d["Wants"][0]


def test_s3backup_timer_runs_at_0300_ist_clear_of_the_workday_ingest():
    d = _directives("joblens-s3backup.timer")
    assert d["OnCalendar"] == ["*-*-* 21:30:00 UTC"]
    assert d["Persistent"] == ["true"] and d["RandomizedDelaySec"] == ["600"]
    assert d["Unit"] == ["joblens-s3backup.service"] and d["WantedBy"] == ["timers.target"]
    (workday,) = _directives("joblens-ingest@workday.timer")["OnCalendar"]
    assert workday == "*-*-* 00:30:00 UTC"
    latest_start = 21 * 60 + 30 + 600 // 60  # 21:40Z
    assert (24 * 60 + 30) - latest_start >= 150  # >= 2.5 h of room before the 00:30Z Workday run


def test_ec2_deploy_installs_but_never_enables_the_timer_so_the_runbook_does():
    rd = (ROOT / "deploy" / "aws" / "remote-deploy.sh").read_text()
    assert "Timers and joblens-supa are never enabled or started here" in rd
    runbook = (ROOT / "docs" / "cutover-runbook.md").read_text()
    start = runbook.split("## Start EC2 units", 1)[1].split("\n## ", 1)[0]
    assert "joblens-s3backup.timer" in start.replace("\\\n", " ")
    aws = (ROOT / "docs" / "aws.md").read_text()
    assert (
        "sudo systemctl enable --now joblens-s3backup.timer" in aws
    )  # one-time step on a box already cut over


def test_runtime_requirements_carry_botocore():
    reqs = (ROOT / "requirements.txt").read_text()
    assert re.search(r"(?m)^botocore>=1\.36\b", reqs)  # default per-part checksums (CRC32) from 1.36
    assert '"botocore>=1.36"' in (ROOT / "pyproject.toml").read_text()
