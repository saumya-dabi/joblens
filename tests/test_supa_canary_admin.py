"""AF3 fix round 1: the key canary is written ONLY by `joblens supa migrate` (the admin path), and only with a key that
opens the sealed rows already in Supabase. The worker and `push-once` never create it: with no canary they refuse
(exit 2) and the systemd unit does not restart a refused worker. Plus: `restore --all` / `--email` say how many
bundles were restored before a key mismatch, and an identity upsert waits while its own delete failed alone.

FakeRemote only; never a real Supabase project, never ~/.hermes/.env."""

from __future__ import annotations

import copy
import json
import logging
import sqlite3
import threading
from contextlib import nullcontext
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from joblens import cli
from joblens.config import Settings, get_settings
from joblens.db import connect, migrate
from joblens.supa import canary, crypto, worker
from joblens.supa.push import push_once
from joblens.supa.remote import FakeRemote, RemoteError
from tests.test_supa_cli import SYNTHETIC_URL
from tests.test_supa_restore import _small_bundle, capture_logs

KEY_A = "a" * 40  # synthetic JOBLENS_SECRET_KEY values (fictional)
KEY_B = "b" * 40
ROOT = Path(__file__).resolve().parents[1]
SEALED_TABLES = ("profiles", "saved_jobs", "user_jobs", "fit_reports")
MIGRATE_FIRST = "run joblens supa migrate with the production key first"


class CliFakeRemote(FakeRemote):
    def close(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _fake_home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)  # cli._load_supa_env never reads the real ~/.hermes/.env
    return home


def _settings(tmp_path: Path, key: str, db: str = "w.db") -> Settings:
    return Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/",
        JOBLENS_DB_PATH=tmp_path / db,
        JOBLENS_SECRET_KEY=key,
    )


def _box(key: str) -> Fernet:
    box = crypto.box(_settings(Path("/nonexistent"), key))
    assert box is not None
    return box


def _put_sealed(remote: FakeRemote, table: str, box: Fernet, n: int = 1) -> None:
    """Rows sealed with `box` straight into the fake tables (as an older push left them)."""
    remote.upsert("users", {"uid": "u_sealed_owner_00000000000000001", "created_at": "2026-10-01T00:00:00Z"})
    key_col = "id" if table == "fit_reports" else "uid"
    for i in range(n):
        key = f"{table[:2]}_{i:030d}"
        remote.tables[table][(key,)] = {
            key_col: key,
            "user_uid": "u_sealed_owner_00000000000000001",
            "enc": crypto.seal(box, {"n": i}),
        }


def _seed_local_user(db: Path) -> int:
    conn = connect(db)
    migrate(conn)
    conn.execute("INSERT INTO users (email, display_name) VALUES ('w@example.test', 'W');")
    conn.commit()
    pending = int(conn.execute("SELECT count(*) FROM sync_outbox;").fetchone()[0])
    conn.close()
    return pending


class _Stop(threading.Event):
    """Counts the waits: a refusal must return without sleeping (no retry loop)."""

    def __init__(self) -> None:
        super().__init__()
        self.waits = 0

    def wait(self, timeout=None):
        self.waits += 1
        self.set()
        return True


# ------------------------------------------------------------------------------------------- canary.seal_canary


def test_fake_remote_samples_sealed_tokens_per_table():
    remote = FakeRemote()
    box = _box(KEY_A)
    _put_sealed(remote, "profiles", box, n=5)
    remote.tables["profiles"][("pr_null",)] = {"uid": "pr_null", "enc": None}
    got = remote.sample_sealed("profiles", 3)
    assert len(got) == 3 and all(isinstance(t, str) and t for t in got)
    assert remote.sample_sealed("fit_reports", 3) == []


def test_seal_canary_writes_on_an_empty_remote_then_reports_ok():
    remote = FakeRemote()
    assert canary.seal_canary(remote, _box(KEY_A)) == "written"
    assert canary.check_key(remote, _box(KEY_A)) == "ok"
    assert canary.seal_canary(remote, _box(KEY_A)) == "ok"
    with pytest.raises(canary.KeyMismatch):
        canary.seal_canary(remote, _box(KEY_B))


@pytest.mark.parametrize("table", SEALED_TABLES)
def test_seal_canary_refuses_when_existing_rows_do_not_open(table):
    """The review's case: no canary, Supabase already holds rows under key A, a host with key B. Nothing written."""
    remote = FakeRemote()
    _put_sealed(remote, table, _box(KEY_A))
    before = copy.deepcopy(remote.tables)
    with pytest.raises(canary.KeyMismatch):
        canary.seal_canary(remote, _box(KEY_B))
    assert remote.get_key_canary() is None
    assert remote.tables == before


def test_seal_canary_writes_when_existing_rows_open():
    remote = FakeRemote()
    for table in SEALED_TABLES:
        _put_sealed(remote, table, _box(KEY_A), n=2)
    assert canary.seal_canary(remote, _box(KEY_A)) == "written"
    assert canary.check_key(remote, _box(KEY_A)) == "ok"


def test_check_key_is_read_only():
    remote = FakeRemote()
    assert canary.check_key(remote, _box(KEY_A)) == "absent"
    assert remote.get_key_canary() is None
    with pytest.raises(TypeError):
        canary.check_key(remote, _box(KEY_A), write_if_absent=True)  # type: ignore[call-arg]


# ---------------------------------------------------------------------------------------------------- the worker


def test_worker_refuses_without_a_canary_and_never_writes_it(tmp_path, caplog):
    settings = _settings(tmp_path, KEY_A)
    pending = _seed_local_user(settings.db_path)
    remote = FakeRemote()
    before = copy.deepcopy(remote.tables)
    stop = _Stop()
    caplog.set_level(logging.ERROR, logger="joblens.supa.worker")
    with capture_logs(caplog):
        rc = worker.run(settings, stop, remote_factory=lambda: remote)
    assert rc == worker.EXIT_REFUSED == 2
    assert stop.waits == 0  # refused at once, no backoff loop
    assert remote.tables == before  # no canary, nothing pushed
    assert any(MIGRATE_FIRST in r.getMessage() for r in caplog.records)
    conn = connect(settings.db_path)
    assert conn.execute("SELECT count(*) FROM sync_outbox;").fetchone()[0] == pending
    conn.close()


def test_wrong_key_worker_never_seals_over_rows_under_the_right_key(tmp_path):
    """The review's test: canary absent, remote has key-A rows, a worker with key B -> exit 2, no canary, unchanged."""
    remote = FakeRemote()
    _put_sealed(remote, "profiles", _box(KEY_A))
    settings = _settings(tmp_path, KEY_B)
    _seed_local_user(settings.db_path)
    before = copy.deepcopy(remote.tables)
    assert worker.run(settings, _Stop(), remote_factory=lambda: remote) == 2
    assert remote.get_key_canary() is None
    assert remote.tables == before


def test_worker_mismatch_is_the_same_refusal_code(tmp_path):
    remote = FakeRemote()
    canary.seal_canary(remote, _box(KEY_A))
    stop = _Stop()
    assert worker.run(_settings(tmp_path, KEY_B), stop, remote_factory=lambda: remote) == worker.EXIT_REFUSED
    assert stop.waits == 0


def test_systemd_unit_does_not_restart_a_refused_worker():
    unit = (ROOT / "deploy/aws/systemd/joblens-supa.service").read_text("utf-8").splitlines()
    assert f"RestartPreventExitStatus={worker.EXIT_REFUSED}" in unit
    assert "Restart=always" not in unit  # on-failure: a clean stop (exit 0) or a refusal is not restarted
    assert "Restart=on-failure" in unit


# ------------------------------------------------------------------------------------------------------ push-once


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    db = tmp_path / "cli.db"
    monkeypatch.setenv("JOBLENS_DB_PATH", str(db))
    monkeypatch.setenv("JOBLENS_SECRET_KEY", KEY_A)
    monkeypatch.setenv("SUPABASE_DB_URL", SYNTHETIC_URL)
    monkeypatch.setenv("SUPABASE_SYNC_PASSWORD", "sync-pw-synthetic-123")
    get_settings.cache_clear()
    remote = CliFakeRemote()
    import joblens.supa.pg as pg

    monkeypatch.setattr(pg, "PgRemote", lambda *a, **k: remote)
    conn = connect(db)
    migrate(conn)
    conn.close()
    yield {"db": db, "remote": remote}
    get_settings.cache_clear()


def _run(capsys, *args: str) -> tuple[int, dict, str]:
    get_settings.cache_clear()
    rc = cli.main(["supa", *args])
    out, err = capsys.readouterr()
    return rc, json.loads(out) if out.strip() else {}, err


def test_push_once_refuses_without_a_canary(cli_env, capsys):
    pending = _seed_local_user(cli_env["db"])
    remote = cli_env["remote"]
    before = copy.deepcopy(remote.tables)
    rc, out, err = _run(capsys, "push-once")
    assert (rc, out) == (2, {})
    assert MIGRATE_FIRST in err
    assert remote.tables == before and remote.get_key_canary() is None
    conn = connect(cli_env["db"])
    assert conn.execute("SELECT count(*) FROM sync_outbox;").fetchone()[0] == pending
    conn.close()


# -------------------------------------------------------------------------------------------------- supa migrate


@pytest.fixture
def migrate_env(monkeypatch):
    from joblens.supa import migrate as supa_migrate

    remote = CliFakeRemote()
    import joblens.supa.pg as pg

    monkeypatch.setattr(pg, "PgRemote", lambda *a, **k: remote)
    monkeypatch.setattr(supa_migrate, "connect_admin", lambda dsn: nullcontext(object()))
    monkeypatch.setattr(supa_migrate, "apply", lambda conn: [])
    monkeypatch.setattr(supa_migrate, "ensure_sync_role", lambda conn, password: None)
    monkeypatch.setenv("SUPABASE_DB_URL", SYNTHETIC_URL)
    monkeypatch.setenv("SUPABASE_DB_PASSWORD", "admin-pw-synthetic")
    monkeypatch.setenv("SUPABASE_SYNC_PASSWORD", "s" * 24)
    monkeypatch.setenv("JOBLENS_SECRET_KEY", KEY_A)
    get_settings.cache_clear()
    yield remote
    get_settings.cache_clear()


def _migrate(capsys) -> tuple[int, str, str]:
    get_settings.cache_clear()
    rc = cli.main(["supa", "migrate"])
    out, err = capsys.readouterr()
    return rc, out, err


def test_migrate_without_the_key_fails_the_canary_step(migrate_env, monkeypatch, capsys):
    monkeypatch.delenv("JOBLENS_SECRET_KEY")
    rc, out, err = _migrate(capsys)
    assert rc == 2
    assert "JOBLENS_SECRET_KEY" in err and "key canary" in err
    assert "worker" not in (out + err)  # never steer the operator to "the first worker start writes it"
    assert migrate_env.get_key_canary() is None


def test_migrate_refuses_to_seal_over_rows_under_another_key(migrate_env, monkeypatch, capsys):
    _put_sealed(migrate_env, "saved_jobs", _box(KEY_A))
    before = copy.deepcopy(migrate_env.tables)
    monkeypatch.setenv("JOBLENS_SECRET_KEY", KEY_B)
    rc, _, err = _migrate(capsys)
    assert rc == 2
    assert "existing" in err.lower() and KEY_B not in err and KEY_A not in err
    assert migrate_env.get_key_canary() is None and migrate_env.tables == before


def test_migrate_seals_when_existing_rows_open_with_the_key(migrate_env, capsys):
    _put_sealed(migrate_env, "profiles", _box(KEY_A), n=3)
    rc, out, _ = _migrate(capsys)
    assert rc == 0 and "key canary written" in out
    assert canary.check_key(migrate_env, _box(KEY_A)) == "ok"


# ---------------------------------------------------------------------------------------------------------- docs


def test_docs_explain_the_admin_canary_reset():
    doc = (ROOT / "docs/supabase.md").read_text("utf-8")
    assert "### Resetting the key canary (admin)" in doc
    assert "DELETE FROM joblens.key_canary WHERE id = 1;" in doc
    assert "the first worker start writes it" not in doc
    assert MIGRATE_FIRST in doc
    assert "RestartPreventExitStatus=2" in doc


# ------------------------------------------------- Minor: restore --all / --email say how many bundles were restored


def _bundle(box: Fernet, n: int) -> dict:
    b = _small_bundle(box, uid=f"u_mixed_{n:024d}", subject=f"g-M{n}")
    b["user"]["email"] = "mixed@example.test"
    b["profiles"][0]["uid"] = f"p_mixed_{n:024d}"
    return b


def _seed_bundle(remote: FakeRemote, bundle: dict) -> None:
    remote.upsert("users", {k: v for k, v in bundle["user"].items() if v is not None})
    for table in ("identities", "profiles"):
        for row in bundle[table]:
            remote.upsert(table, row)


@pytest.mark.parametrize("args", [("restore", "--all"), ("restore", "--email", "mixed@example.test")])
def test_restore_mid_run_key_mismatch_says_how_many_were_restored(cli_env, capsys, args):
    remote = cli_env["remote"]
    canary.seal_canary(remote, _box(KEY_A))
    _seed_bundle(remote, _bundle(_box(KEY_A), 1))  # opens
    _seed_bundle(remote, _bundle(_box(KEY_B), 2))  # sealed under another key (mixed remote)
    rc, out, err = _run(capsys, *args)
    assert (rc, out) == (2, {})
    assert "nothing was written" not in err
    assert "restored 1 of 2 bundles before" in err
    assert KEY_A not in err and KEY_B not in err


# ------------------------------------------- Minor: an identity upsert waits while its own delete failed alone


class _IdentityDeleteFails(FakeRemote):
    def __init__(self) -> None:
        super().__init__()
        self.block_delete = False

    def delete(self, table: str, key: dict) -> None:
        if self.block_delete and table == "identities":
            raise RemoteError("identities delete: CheckViolation")
        super().delete(table, key)


def test_identity_move_is_not_lost_when_its_delete_fails_alone(tmp_path):
    from joblens.auth import store
    from joblens.auth.providers import Identity
    from tests.test_supa_push import _two_users

    box = Fernet(Fernet.generate_key())
    conn: sqlite3.Connection = connect(tmp_path / "p.db")
    migrate(conn)
    remote = _IdentityDeleteFails()
    u, v, uid_u, uid_v = _two_users(conn)
    push_once(conn, remote, box)
    store.unlink_identity(conn, u, "github")
    store.link_identity(conn, v, Identity("github", "h-X", None, False, None))

    remote.block_delete = True
    push_once(conn, remote, box)  # X delete fails alone; X upsert must wait for it, not record a conflict
    assert conn.execute("SELECT count(*) FROM sync_conflicts;").fetchone()[0] == 0
    queued = {
        tuple(r) for r in conn.execute("SELECT tbl, key, op FROM sync_outbox WHERE tbl = 'identities';")
    }
    assert ("identities", "github|h-X", "upsert") in queued

    remote.block_delete = False
    res = push_once(conn, remote, box)
    assert res["pending"] == 0
    assert remote.tables["identities"][("github", "h-X")]["user_uid"] == uid_v
    assert conn.execute("SELECT count(*) FROM sync_conflicts;").fetchone()[0] == 0
    del uid_u
    conn.close()
