"""Restore is safe (Plan A fix batch AF3; audit SA-1, SA-2, SA-3, SA-11, SA-19). FakeRemote only, no network.

- SA-1: a deleted account is never brought back by restore-on-sign-in (pending outbox / dead-letter rows refuse it).
- SA-2: tombstones win; the sign-in path never merges into a user that already exists locally.
- SA-3: a wrong key writes nothing (import aborts on InvalidToken; the remote key canary refuses worker, restore,
  verify and push-once).
- SA-11: restore writes do not re-enter the outbox; placeholders keep their original source keys.
- SA-19: `restore --email`; `restore --all` reports (and skips) users without identities.
"""

from __future__ import annotations

import copy
import json
import logging
import sqlite3
import threading
from pathlib import Path
from typing import cast

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from joblens import cli
from joblens.auth import store
from joblens.auth.providers import Identity
from joblens.config import Settings, get_settings
from joblens.db import connect, migrate
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import normalize
from joblens.ingest.store import ensure_source, upsert_jobs
from joblens.supa import canary, crypto, worker
from joblens.supa.push import push_once
from joblens.supa.remote import FakeRemote
from joblens.supa.restore import import_bundle, maybe_restore_on_sign_in, restore_all
from tests.test_auth import sign_in
from tests.test_supa_cli import SYNTHETIC_URL as _CLI_SYNTHETIC_URL
from tests.test_supa_restore import _small_bundle, capture_logs, make_client_with_remote

KEY_A = "a" * 40  # synthetic JOBLENS_SECRET_KEY values (fictional)
KEY_B = "b" * 40
SYNTHETIC_URL = _CLI_SYNTHETIC_URL  # the dashboard-format pooler URL with its password placeholder


@pytest.fixture(autouse=True)
def _fake_home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)  # cli._load_supa_env never reads the real ~/.hermes/.env
    return home


@pytest.fixture
def fake():
    import httpx

    from joblens.auth import http
    from tests.test_auth import FakeProviders, _revoke_handler

    f = FakeProviders()
    http.set_transport(httpx.MockTransport(_revoke_handler(f)))
    yield f
    http.set_transport(None)
    get_settings.cache_clear()


@pytest.fixture
def box() -> Fernet:
    return Fernet(Fernet.generate_key())


@pytest.fixture
def other_box() -> Fernet:
    return Fernet(Fernet.generate_key())


def _db(tmp_path, name: str = "l.db") -> sqlite3.Connection:
    conn = connect(tmp_path / name)
    migrate(conn)
    return conn


def _seed_user(conn: sqlite3.Connection, google: str, github: str | None = None) -> tuple[int, str]:
    """A signed-in user with a google identity (+ github), a profile with resume text, and a saved public job."""
    uid_id, _ = store.find_or_create_user(conn, Identity("google", google, None, False, "Fictional"))
    if github:
        store.link_identity(conn, uid_id, Identity("github", github, None, False, None))
    conn.execute(
        "INSERT INTO profiles (user_id, resume_sha256, profile_json, parser, resume_text)"
        " VALUES (?, 'sha', '{}', 'rules', 'Fictional resume text');",
        (uid_id,),
    )
    conn.execute(
        "INSERT INTO jobs (fingerprint, title, company_name) VALUES (?, 'Eng', 'Co');", (f"fp-{google}",)
    )
    job_id = conn.execute("SELECT id FROM jobs WHERE fingerprint = ?;", (f"fp-{google}",)).fetchone()[0]
    conn.execute("INSERT INTO saved_jobs (user_id, job_id) VALUES (?, ?);", (uid_id, job_id))
    conn.commit()
    uid = conn.execute("SELECT uid FROM users WHERE id = ?;", (uid_id,)).fetchone()[0]
    return int(uid_id), str(uid)


def _push_all(conn: sqlite3.Connection, remote: FakeRemote, box: Fernet) -> None:
    for _ in range(10):
        if push_once(conn, remote, box)["pending"] == 0:
            return
    raise AssertionError("outbox did not drain")


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = ("users", "identities", "identity_unlinks", "profiles", "saved_jobs", "user_jobs", "fit_reports")
    out = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}
    out["users"] = conn.execute("SELECT count(*) FROM users WHERE id > 0").fetchone()[0]
    out["jobs"] = conn.execute("SELECT count(*) FROM jobs").fetchone()[0]
    out["sync_outbox"] = conn.execute("SELECT count(*) FROM sync_outbox").fetchone()[0]
    return out


def _remote_rows_of(remote: FakeRemote, user_uid: str) -> int:
    n = 1 if (user_uid,) in remote.tables["users"] else 0
    for table in ("identities", "identity_unlinks", "profiles", "saved_jobs", "user_jobs", "fit_reports"):
        n += sum(1 for r in remote.tables[table].values() if r.get("user_uid") == user_uid)
    return n


def _reasons(caplog) -> set[str | None]:
    return {getattr(r, "reason", None) for r in caplog.records if r.getMessage() == "restore_skipped"}


# --------------------------------------------------------------------------------------------- SA-1: no resurrection


def test_probe_a_deleted_account_does_not_come_back_on_sign_in(tmp_path, fake, monkeypatch, caplog):
    """Audit Probe A: "Delete my data", then sign in again before the worker pushes the deletes. Restore refuses
    (reason=pending): no local user/profile comes back, and after the push the remote has 0 rows for that uid."""
    remote = FakeRemote()
    with make_client_with_remote(tmp_path, remote, monkeypatch) as (client, _):
        assert sign_in(client, "google").status_code == 303
        conn = cast(FastAPI, client.app).state.db
        uid_id, old_uid = conn.execute(
            "SELECT u.id, u.uid FROM users u JOIN identities i ON i.user_id = u.id WHERE i.subject = 'g-100'"
        ).fetchone()
        conn.execute(
            "INSERT INTO profiles (user_id, resume_sha256, profile_json, parser, resume_text)"
            " VALUES (?, 'sha', '{}', 'rules', 'Fictional resume text');",
            (uid_id,),
        )
        box = crypto.box(client.app.state.settings)
        assert box is not None
        _push_all(conn, remote, box)
        assert _remote_rows_of(remote, old_uid) == 3  # user, identity, profile

        store.delete_user_data(conn, uid_id)  # queues the deletes; the worker has not run yet
        with capture_logs(caplog):
            assert sign_in(client, "google").status_code == 303
        assert _reasons(caplog) == {"pending"}
        assert conn.execute("SELECT count(*) FROM users WHERE uid = ?", (old_uid,)).fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM profiles WHERE resume_text IS NOT NULL").fetchone()[0] == 0

        _push_all(conn, remote, box)
        assert _remote_rows_of(remote, old_uid) == 0
        # the new sign-in is a new account, and the identity now points at it remotely too
        new_uid = conn.execute(
            "SELECT u.uid FROM users u JOIN identities i ON i.user_id = u.id WHERE i.subject = 'g-100'"
        ).fetchone()[0]
        assert new_uid != old_uid
        assert remote.tables["identities"][("google", "g-100")]["user_uid"] == new_uid


def test_pending_delete_for_the_bundle_uid_refuses_restore(tmp_path, box: Fernet, caplog):
    """The identity key itself has nothing queued, but the bundle's user has a pending delete: refuse."""
    remote = FakeRemote()
    src = _db(tmp_path, "src.db")
    _uid_id, uid = _seed_user(src, "g-1")
    _push_all(src, remote, box)
    conn = _db(tmp_path)
    conn.execute("INSERT INTO sync_outbox (tbl, key, op) VALUES ('users', ?, 'delete');", (uid,))
    before = _counts(conn)
    with capture_logs(caplog):
        assert maybe_restore_on_sign_in(conn, lambda: remote, box, "google", "g-1") is None
    assert _reasons(caplog) == {"pending"}
    assert _counts(conn) == before


def test_dead_lettered_delete_also_refuses_restore(tmp_path, box: Fernet, caplog):
    """A delete that is in sync_dead never reached Supabase either: the remote copy is a deleted account."""
    remote = FakeRemote()
    src = _db(tmp_path, "src.db")
    _seed_user(src, "g-1")
    _push_all(src, remote, box)
    conn = _db(tmp_path)
    conn.execute(
        "INSERT INTO sync_dead (id, tbl, key, op, queued_at, attempts) VALUES (1, 'identities', 'google|g-1',"
        " 'delete', 'q', 5);"
    )
    before = _counts(conn)
    with capture_logs(caplog):
        assert maybe_restore_on_sign_in(conn, lambda: remote, box, "google", "g-1") is None
    assert _reasons(caplog) == {"pending"}
    assert _counts(conn) == before


def test_operator_restore_skips_rows_with_a_pending_delete(tmp_path, box: Fernet):
    """`restore --uid` never brings back a row whose delete is still queued, and never an account whose users delete
    is queued."""
    remote = FakeRemote()
    src = _db(tmp_path, "src.db")
    _uid_id, uid = _seed_user(src, "g-1")
    _push_all(src, remote, box)
    bundle = remote.user_bundle(uid)
    assert bundle is not None
    prof_uid = bundle["profiles"][0]["uid"]

    conn = _db(tmp_path)
    conn.execute("INSERT INTO sync_outbox (tbl, key, op) VALUES ('profiles', ?, 'delete');", (prof_uid,))
    import_bundle(conn, bundle, box)
    assert conn.execute("SELECT count(*) FROM users WHERE uid = ?", (uid,)).fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM profiles WHERE uid = ?", (prof_uid,)).fetchone()[0] == 0

    conn2 = _db(tmp_path, "l2.db")
    conn2.execute("INSERT INTO sync_outbox (tbl, key, op) VALUES ('users', ?, 'delete');", (uid,))
    before = _counts(conn2)
    assert import_bundle(conn2, bundle, box) == 0
    assert _counts(conn2) == before


# ---------------------------------------------------------------------------------------------- SA-2: tombstones win


def test_probe_b_tombstoned_identity_never_signs_into_the_old_account(tmp_path, box: Fernet, caplog):
    """Audit Probe B: the owner unlinked github X (tombstone; the identity delete is not pushed yet). A sign-in with
    X: restore refuses (reason=tombstone) and imports nothing; find_or_create_user then refuses per DR-021."""
    remote = FakeRemote()
    conn = _db(tmp_path)
    uid_id, _uid = _seed_user(conn, "g-B", github="h-B")
    _push_all(conn, remote, box)
    store.unlink_identity(conn, uid_id, "github")
    assert ("github", "h-B") in remote.tables["identities"]  # not pushed yet
    before = _counts(conn)

    with capture_logs(caplog):
        assert maybe_restore_on_sign_in(conn, lambda: remote, box, "github", "h-B") is None
    assert _reasons(caplog) == {"tombstone"}
    assert _counts(conn) == before
    with pytest.raises(store.UnlinkedIdentity):
        store.find_or_create_user(conn, Identity("github", "h-B", None, False, None))


def test_import_bundle_never_inserts_a_tombstoned_identity(tmp_path, box: Fernet):
    remote = FakeRemote()
    src = _db(tmp_path, "src.db")
    _uid_id, uid = _seed_user(src, "g-T", github="h-T")
    _push_all(src, remote, box)
    bundle = remote.user_bundle(uid)

    conn = _db(tmp_path)
    other, _ = store.find_or_create_user(conn, Identity("google", "g-other", None, False, None))
    conn.execute(
        "INSERT INTO identity_unlinks (provider, subject, user_id) VALUES ('github', 'h-T', ?);", (other,)
    )
    import_bundle(conn, bundle, box)  # operator path (restore --uid)
    assert conn.execute("SELECT count(*) FROM identities WHERE subject = 'h-T'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM identities WHERE subject = 'g-T'").fetchone()[0] == 1


def test_sign_in_restore_never_merges_into_an_existing_local_user(tmp_path, box: Fernet, caplog):
    """The remote binds X to user U, and U exists locally (X does not, no tombstone, nothing queued). The sign-in
    path refuses (reason=user_exists): merging is for the operator `restore --uid` only."""
    remote = FakeRemote()
    conn = _db(tmp_path)
    _uid_id, uid = _seed_user(conn, "g-M")
    _push_all(conn, remote, box)
    remote.upsert("identities", {"provider": "github", "subject": "h-M", "user_uid": uid})
    before = _counts(conn)
    with capture_logs(caplog):
        assert maybe_restore_on_sign_in(conn, lambda: remote, box, "github", "h-M") is None
    assert _reasons(caplog) == {"user_exists"}
    assert _counts(conn) == before


# --------------------------------------------------------------------------------- SA-3: a wrong key writes nothing


def test_import_bundle_with_a_wrong_key_writes_nothing(tmp_path, box: Fernet, other_box: Fernet, caplog):
    conn = _db(tmp_path)
    before = _counts(conn)
    with capture_logs(caplog), pytest.raises(canary.KeyMismatch):
        import_bundle(conn, _small_bundle(box), other_box)
    assert _reasons(caplog) == {"key"}
    assert not conn.in_transaction
    assert _counts(conn) == before  # no user, no placeholder profile, no outbox row


def test_sign_in_restore_with_a_wrong_key_writes_nothing(tmp_path, box: Fernet, other_box: Fernet, caplog):
    remote = FakeRemote()
    src = _db(tmp_path, "src.db")
    _seed_user(src, "g-K")
    _push_all(src, remote, box)
    conn = _db(tmp_path)
    before = _counts(conn)
    with capture_logs(caplog):
        assert maybe_restore_on_sign_in(conn, lambda: remote, other_box, "google", "g-K") is None
    assert _reasons(caplog) == {"key"}
    assert _counts(conn) == before


def test_key_canary_on_fake_remote(box: Fernet, other_box: Fernet):
    remote = FakeRemote()
    assert canary.check_key(remote, box) == "absent"
    assert remote.get_key_canary() is None  # a read-only check never writes
    assert canary.seal_canary(remote, box) == "written"  # the admin path (`supa migrate`) only
    token = remote.get_key_canary()
    assert token and canary.CANARY_VALUE not in token  # sealed, never plaintext
    assert canary.check_key(remote, box) == "ok"
    with pytest.raises(canary.KeyMismatch):
        canary.check_key(remote, other_box)
    with pytest.raises(canary.KeyMismatch):
        canary.seal_canary(remote, other_box)
    remote.put_key_canary("something-else")  # written once: never overwritten
    assert remote.get_key_canary() == token


def test_sign_in_restore_refuses_on_a_canary_mismatch(tmp_path, box: Fernet, other_box: Fernet, caplog):
    """Even a bundle that would open (sealed with the new key) is refused when the canary says the key changed."""
    remote = FakeRemote()
    canary.seal_canary(remote, box)
    bundle = _small_bundle(other_box, subject="g-C")
    remote.upsert("users", {k: v for k, v in bundle["user"].items() if v is not None})
    remote.upsert("identities", bundle["identities"][0])
    conn = _db(tmp_path)
    before = _counts(conn)
    with capture_logs(caplog):
        assert maybe_restore_on_sign_in(conn, lambda: remote, other_box, "google", "g-C") is None
    assert _reasons(caplog) == {"key"}
    assert _counts(conn) == before


def test_restore_all_refuses_on_a_canary_mismatch(tmp_path, box: Fernet, other_box: Fernet):
    remote = FakeRemote()
    src = _db(tmp_path, "src.db")
    _seed_user(src, "g-R")
    _push_all(src, remote, box)
    canary.seal_canary(remote, box)
    conn = _db(tmp_path)
    before = _counts(conn)
    with pytest.raises(canary.KeyMismatch):
        restore_all(conn, remote, other_box)
    assert _counts(conn) == before


def _settings(tmp_path, key: str, db: str = "w.db") -> Settings:
    return Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/",
        JOBLENS_DB_PATH=tmp_path / db,
        JOBLENS_SECRET_KEY=key,
    )


class _StopAfter(threading.Event):
    def __init__(self, n: int) -> None:
        super().__init__()
        self.n = n

    def wait(self, timeout=None):
        self.n -= 1
        if self.n <= 0:
            self.set()
            return True
        return False


def test_worker_starts_once_migrate_wrote_the_canary(tmp_path):
    """The worker only reads the canary (AF3 fix round 1; with none it refuses, tests/test_supa_canary_admin.py)."""
    settings = _settings(tmp_path, KEY_A)
    box = crypto.box(settings)
    assert box is not None
    remote = FakeRemote()
    canary.seal_canary(remote, box)
    _seed_user(_db(tmp_path, "w.db"), "g-start")
    assert worker.run(settings, _StopAfter(1), remote_factory=lambda: remote) == 0
    assert canary.check_key(remote, box) == "ok" and len(remote.tables["users"]) == 1


def test_worker_refuses_to_start_on_a_canary_mismatch(tmp_path):
    remote = FakeRemote()
    box_a = crypto.box(_settings(tmp_path, KEY_A))
    assert box_a is not None
    canary.seal_canary(remote, box_a)
    settings = _settings(tmp_path, KEY_B)
    conn = connect(settings.db_path)
    migrate(conn)
    _seed_user(conn, "g-W")
    pending = conn.execute("SELECT count(*) FROM sync_outbox").fetchone()[0]
    conn.close()
    before = copy.deepcopy(remote.tables)

    assert worker.run(settings, _StopAfter(3), remote_factory=lambda: remote) == 2
    assert remote.tables == before  # nothing pushed under the wrong key
    conn = connect(settings.db_path)
    assert conn.execute("SELECT count(*) FROM sync_outbox").fetchone()[0] == pending
    conn.close()


def test_worker_waits_out_an_unreachable_remote_before_the_key_check(tmp_path):
    """An outage at start is not a key mismatch: the worker backs off and checks again, it does not exit."""
    from joblens.supa.remote import RemoteError

    settings = _settings(tmp_path, KEY_A)
    remote = FakeRemote()
    box_a = crypto.box(settings)
    assert box_a is not None
    canary.seal_canary(remote, box_a)
    remote.fail_with = RemoteError("connect failed: OperationalError")
    waits: list[float | None] = []

    class Recover(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            remote.fail_with = None
            if len(waits) >= 2:
                self.set()
                return True
            return False

    assert worker.run(settings, Recover(), remote_factory=lambda: remote) == 0
    assert waits[0] == worker.MIN_BACKOFF_S
    box = crypto.box(settings)
    assert box is not None and canary.check_key(remote, box) == "ok"


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    db = tmp_path / "cli.db"
    monkeypatch.setenv("JOBLENS_DB_PATH", str(db))
    monkeypatch.setenv("JOBLENS_SECRET_KEY", KEY_A)
    monkeypatch.setenv("SUPABASE_DB_URL", SYNTHETIC_URL)
    monkeypatch.setenv("SUPABASE_SYNC_PASSWORD", "sync-pw-synthetic-123")
    get_settings.cache_clear()

    class CliFakeRemote(FakeRemote):
        def close(self) -> None:
            return None

    remote = CliFakeRemote()
    box_a = crypto.box(_settings(tmp_path, KEY_A))
    assert box_a is not None
    canary.seal_canary(remote, box_a)  # as `joblens supa migrate` with key A does (AF3 fix round 1)
    import joblens.supa.pg as pg

    monkeypatch.setattr(pg, "PgRemote", lambda *a, **k: remote)
    conn = connect(db)
    migrate(conn)
    conn.close()
    return {"db": db, "remote": remote}


def _run(capsys, *args: str) -> tuple[int, dict, str]:
    get_settings.cache_clear()
    rc = cli.main(["supa", *args])
    out, err = capsys.readouterr()
    return rc, json.loads(out) if out.strip() else {}, err


def test_wrong_key_changes_nothing_local_or_remote(cli_env, tmp_path, monkeypatch, capsys):
    """Audit SA-3 with a wrong key: push-once, run (worker), verify, restore --uid and restore --all all refuse with
    exit 2. The local DB (data and outbox) and the remote are unchanged, and no output carries a key."""
    db, remote = cli_env["db"], cli_env["remote"]
    conn = connect(db)
    _seed_user(conn, "g-CLI")
    conn.close()
    rc, out, err = _run(capsys, "push-once")  # key A: opens the canary migrate wrote, pushes
    assert (rc, out.get("pending")) == (0, 0), err
    uid = remote.all_user_uids()[0]
    conn = connect(db)
    conn.execute("UPDATE users SET display_name = 'Changed' WHERE uid = ?;", (uid,))
    local_before = _counts(conn)
    conn.close()
    remote_before = copy.deepcopy(remote.tables)

    monkeypatch.setenv("JOBLENS_SECRET_KEY", KEY_B)
    for args in (("push-once",), ("run",), ("verify",), ("restore", "--uid", uid), ("restore", "--all")):
        rc, out, err = _run(capsys, *args)
        assert rc == 2, args
        assert out == {}, args
        assert "key" in err.lower(), args
        for secret in (KEY_A, KEY_B, canary.CANARY_VALUE):
            assert secret not in err
    conn = connect(db)
    assert _counts(conn) == local_before
    conn.close()
    assert remote.tables == remote_before

    monkeypatch.setenv("JOBLENS_DB_PATH", str(tmp_path / "fresh.db"))  # a rebuilt server with the wrong key
    rc, _, _ = _run(capsys, "restore", "--all")
    assert rc == 2
    conn = connect(tmp_path / "fresh.db")
    migrate(conn)
    assert _counts(conn)["users"] == 0
    conn.close()


def test_supa_migrate_writes_the_canary_once(tmp_path, monkeypatch, capsys):
    from contextlib import nullcontext

    from joblens.supa import migrate as supa_migrate

    remote = FakeRemote()
    made: list[str] = []
    import joblens.supa.pg as pg

    def fake_pg(dsn, *a, **k):
        made.append("PgRemote")
        return remote

    monkeypatch.setattr(pg, "PgRemote", fake_pg)
    monkeypatch.setattr(supa_migrate, "connect_admin", lambda dsn: nullcontext(object()))
    monkeypatch.setattr(supa_migrate, "apply", lambda conn: [3])
    monkeypatch.setattr(supa_migrate, "ensure_sync_role", lambda conn, password: None)
    monkeypatch.setenv("SUPABASE_DB_URL", SYNTHETIC_URL)
    monkeypatch.setenv("SUPABASE_DB_PASSWORD", "admin-pw-synthetic")
    monkeypatch.setenv("SUPABASE_SYNC_PASSWORD", "s" * 24)
    monkeypatch.setenv("JOBLENS_SECRET_KEY", KEY_A)
    get_settings.cache_clear()

    assert cli.main(["supa", "migrate"]) == 0
    out = capsys.readouterr().out
    assert "key canary written" in out
    box_a = crypto.box(_settings(tmp_path, KEY_A))
    assert box_a is not None and canary.check_key(remote, box_a) == "ok"
    assert cli.main(["supa", "migrate"]) == 0
    assert "key canary ok" in capsys.readouterr().out

    monkeypatch.setenv("JOBLENS_SECRET_KEY", KEY_B)
    get_settings.cache_clear()
    assert cli.main(["supa", "migrate"]) == 2
    _, err = capsys.readouterr()
    assert "key" in err.lower() and KEY_B not in err


# ------------------------------------------------------------------------------- SA-11: restore writes not enqueued


def _bundle_with_unknown_save(box: Fernet, uid: str = "u_sa11_0000000000000000000000001") -> dict:
    bundle = _small_bundle(box, uid=uid, subject="g-S")
    bundle["saved_jobs"] = [
        {
            "uid": "sj_sa11_000000000000000000000001",
            "user_uid": uid,
            "status": "saved",
            "updated_at": "2026-10-31T12:00:00Z",
            "enc": crypto.seal(
                box,
                {
                    "note": "fictional note",
                    "title": "Platform Engineer",
                    "company": "Fictional Co",
                    "location": "Remote",
                    "apply_url": "https://jobs.example.test/77",
                    "source_keys": [["greenhouse", "gh-77"]],
                    "job_closed": False,
                },
            ),
        }
    ]
    return bundle


def _seed_remote(remote: FakeRemote, bundle: dict) -> None:
    remote.upsert("users", {k: v for k, v in bundle["user"].items() if v is not None})
    for table in ("identities", "profiles", "saved_jobs"):
        for row in bundle.get(table) or []:
            remote.upsert(table, row)


def test_restore_writes_do_not_enter_the_outbox(tmp_path, box: Fernet):
    conn = _db(tmp_path)
    conn.execute("INSERT INTO sync_outbox (tbl, key, op) VALUES ('users', 'unrelated', 'upsert');")
    before = _counts(conn)["sync_outbox"]
    assert import_bundle(conn, _bundle_with_unknown_save(box), box) > 0
    assert _counts(conn)["sync_outbox"] == before
    assert [r[0] for r in conn.execute("SELECT key FROM sync_outbox")] == ["unrelated"]


def test_sign_in_restore_does_not_enqueue_the_imported_rows(tmp_path, box: Fernet):
    remote = FakeRemote()
    bundle = _bundle_with_unknown_save(box)
    _seed_remote(remote, bundle)
    conn = _db(tmp_path)
    assert maybe_restore_on_sign_in(conn, lambda: remote, box, "google", "g-S") is not None
    assert _counts(conn)["sync_outbox"] == 0


def test_placeholder_keeps_its_source_keys_so_a_later_restore_relinks(tmp_path, box: Fernet):
    """A saved job restored onto a placeholder (its public job is not local yet) is later changed and pushed: the
    remote still carries the original source keys, so restoring again where the job exists re-links the save."""
    remote = FakeRemote()
    bundle = _bundle_with_unknown_save(box)
    _seed_remote(remote, bundle)
    uid = bundle["user"]["uid"]

    conn = _db(tmp_path)
    import_bundle(conn, remote.user_bundle(uid), box)
    conn.execute("UPDATE saved_jobs SET status = 'applied' WHERE uid = 'sj_sa11_000000000000000000000001';")
    _push_all(conn, remote, box)
    sealed = remote.tables["saved_jobs"][("sj_sa11_000000000000000000000001",)]
    assert sealed["status"] == "applied"
    assert crypto.unseal(box, sealed["enc"])["source_keys"] == [["greenhouse", "gh-77"]]

    fresh = _db(tmp_path, "fresh.db")
    ensure_source(fresh, "greenhouse", "ats")
    upsert_jobs(
        fresh,
        [
            normalize(
                RawJob(
                    source_id="greenhouse",
                    external_id="gh-77",
                    title="Platform Engineer",
                    company_name="Fictional Co",
                    apply_url="https://jobs.example.test/77",
                )
            )
        ],
    )
    public_id = fresh.execute("SELECT job_id FROM job_sources WHERE external_id = 'gh-77'").fetchone()[0]
    import_bundle(fresh, remote.user_bundle(uid), box)
    got = fresh.execute(
        "SELECT job_id, status FROM saved_jobs WHERE uid = 'sj_sa11_000000000000000000000001'"
    )
    assert tuple(got.fetchone()) == (public_id, "applied")


# --------------------------------------------------------------------------------------------- SA-19: restore UX


def test_restore_by_email_prints_the_uids_and_restores(cli_env, capsys):
    remote = cli_env["remote"]
    box_a = crypto.box(_settings(Path("/nonexistent"), KEY_A))
    assert box_a is not None
    bundle = _small_bundle(box_a, uid="u_email_00000000000000000000001", subject="g-E")
    bundle["user"]["email"] = "Restore.Me@example.test"
    _seed_remote(remote, bundle)

    rc, out, _ = _run(capsys, "restore", "--email", "restore.me@example.test")
    assert rc == 0
    assert out["uids"] == ["u_email_00000000000000000000001"]
    assert out["restored"] == [{"uid": "u_email_00000000000000000000001", "restored_records": 3}]
    conn = connect(cli_env["db"])
    assert conn.execute(
        "SELECT count(*) FROM users WHERE uid = 'u_email_00000000000000000000001'"
    ).fetchone()[0]
    conn.close()

    rc, out, err = _run(capsys, "restore", "--email", "nobody@example.test")
    assert rc == 1 and out == {} and "no remote user" in err


def test_restore_all_reports_and_skips_users_without_identities(cli_env, capsys):
    remote = cli_env["remote"]
    box_a = crypto.box(_settings(Path("/nonexistent"), KEY_A))
    assert box_a is not None
    _seed_remote(remote, _small_bundle(box_a, uid="u_has_ident_000000000000000000001", subject="g-O"))
    remote.upsert("users", {"uid": "u_orphan_000000000000000000000001", "created_at": "2026-10-01T00:00:00Z"})

    rc, out, _ = _run(capsys, "restore", "--all")
    assert rc == 0
    assert out["users"] == 2
    assert out["orphans"] == {"count": 1, "uids": ["u_orphan_000000000000000000000001"], "restored": False}
    conn = connect(cli_env["db"])
    assert (
        conn.execute("SELECT count(*) FROM users WHERE uid = 'u_orphan_000000000000000000000001'").fetchone()[
            0
        ]
        == 0
    )
    assert (
        conn.execute("SELECT count(*) FROM users WHERE uid = 'u_has_ident_000000000000000000001'").fetchone()[
            0
        ]
        == 1
    )
    conn.close()

    rc, out, _ = _run(capsys, "restore", "--all", "--include-orphans")
    assert rc == 0
    assert out["orphans"] == {"count": 1, "uids": ["u_orphan_000000000000000000000001"], "restored": True}
    conn = connect(cli_env["db"])
    assert (
        conn.execute("SELECT count(*) FROM users WHERE uid = 'u_orphan_000000000000000000000001'").fetchone()[
            0
        ]
        == 1
    )
    conn.close()


def test_restore_logs_carry_no_key_material(tmp_path, box: Fernet, other_box: Fernet, caplog):
    conn = _db(tmp_path)
    caplog.set_level(logging.DEBUG)
    with capture_logs(caplog), pytest.raises(canary.KeyMismatch):
        import_bundle(conn, _small_bundle(box), other_box)
    for rec in caplog.records:
        text = rec.getMessage() + json.dumps({k: str(v) for k, v in rec.__dict__.items()})
        assert canary.CANARY_VALUE not in text and "gAAAA" not in text  # no canary, no Fernet token


def test_placeholder_keeps_the_original_job_closed_flag_so_verify_and_pushes_match(tmp_path, box: Fernet):
    """Runbook step 6 drill: a scratch DB has no public jobs, so every save lands on a (closed) placeholder. Its
    snapshot must still carry the remote's job_closed (False for an open job), else verify says mismatch and a later
    push of the save overwrites the remote flag."""
    from joblens.supa import serialize

    remote = FakeRemote()
    bundle = _bundle_with_unknown_save(box)  # job_closed False, public job not local
    # Supabase holds both timestamps (NOT NULL), as a real pushed user would
    bundle["user"].update(created_at="2026-10-30T09:00:00Z", last_seen_at="2026-10-31T09:00:00Z")
    bundle["saved_jobs"].append(
        {
            "uid": "sj_sa11_000000000000000000000002",
            "user_uid": bundle["user"]["uid"],
            "status": "applied",
            "updated_at": "2026-10-31T12:00:00Z",
            "enc": crypto.seal(
                box,
                {
                    "note": None,
                    "title": "Closed Role",
                    "company": "Fictional Co",
                    "location": None,
                    "apply_url": None,
                    "source_keys": [],
                    "job_closed": True,
                },
            ),
        }
    )
    _seed_remote(remote, bundle)
    conn = _db(tmp_path)
    import_bundle(conn, remote.user_bundle(bundle["user"]["uid"]), box)
    for sj_uid, closed in (
        ("sj_sa11_000000000000000000000001", False),
        ("sj_sa11_000000000000000000000002", True),
    ):
        snap = serialize.snapshot(conn, "saved_jobs", sj_uid, box)
        assert snap is not None
        assert crypto.unseal(box, snap["enc"])["job_closed"] is closed, sj_uid
    from joblens.supa.verify import verify_report

    report = verify_report(conn, remote, box)
    assert report["status"] == "ok", report.get("discrepancies")
