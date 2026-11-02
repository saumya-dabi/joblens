"""Unit tests for Supabase restore on sign-in and restore-all (Plan A Task A9)."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient

from joblens import cli
from joblens.config import Settings, get_settings
from joblens.db import connect, migrate
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import normalize
from joblens.ingest.store import ensure_source, upsert_jobs
from joblens.main import create_app
from joblens.supa import crypto
from joblens.supa.push import push_once
from joblens.supa.remote import FakeRemote, RemoteError
from joblens.supa.restore import import_bundle, maybe_restore_on_sign_in, restore_all
from tests.test_auth import FakeProviders, _revoke_handler, make_env, sign_in

FAKE_SECRET = "x" * 32
SYNTHETIC_URL = "postgresql://postgres.ref:[YOUR-PASSWORD]@aws-0.pooler.supabase.com:5432/postgres"
SYNTHETIC_SYNC_PW = "sync_secret_pw"


@pytest.fixture(autouse=True)
def _fake_home(tmp_path, monkeypatch) -> Path:
    """The supa CLI reads ~/.hermes/.env (cli._load_supa_env): point Path.home at an empty temp dir (audit SA-17)."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    return home


@pytest.fixture
def box() -> Fernet:
    return Fernet(Fernet.generate_key())


@pytest.fixture
def fake():
    f = FakeProviders()
    from joblens.auth import http

    http.set_transport(httpx.MockTransport(_revoke_handler(f)))
    yield f
    http.set_transport(None)
    get_settings.cache_clear()


@contextmanager
def capture_logs(caplog, loggers=("joblens.supa.restore", "joblens.supa.push")) -> Iterator[None]:
    """create_app's setup_logging clears root handlers: attach caplog handler directly to specified loggers."""
    added = []
    for name in loggers:
        lg = logging.getLogger(name)
        lg.addHandler(caplog.handler)
        added.append(lg)
    try:
        yield
    finally:
        for lg in added:
            lg.removeHandler(caplog.handler)


@contextmanager
def make_client_with_remote(
    tmp_path, remote: FakeRemote, monkeypatch
) -> Iterator[tuple[TestClient, FakeRemote]]:
    make_env(monkeypatch)
    db_path = tmp_path / "restore_test.db"
    monkeypatch.setenv("JOBLENS_PUBLIC_BASE_URL", "https://getjoblens.vercel.app")
    monkeypatch.setenv("JOBLENS_DB_PATH", str(db_path))
    monkeypatch.setenv("JOBLENS_SECRET_KEY", FAKE_SECRET)
    monkeypatch.setenv("SUPABASE_DB_URL", SYNTHETIC_URL)
    monkeypatch.setenv("SUPABASE_SYNC_PASSWORD", SYNTHETIC_SYNC_PW)
    monkeypatch.setenv("JOBLENS_LLM_ENABLED", "0")
    monkeypatch.setenv("JOBLENS_SUPA_RESTORE", "1")  # these tests are about restore-on-sign-in being on
    get_settings.cache_clear()
    settings = Settings()
    app = create_app(settings)
    app.state.supa_remote = remote
    app.state.supa_remote_factory = lambda: remote
    with TestClient(app, base_url="https://getjoblens.vercel.app") as client:
        yield client, remote


def _supa_env(monkeypatch, tmp_path, *, restore: str | None) -> Settings:
    """EC2's API env (audit SA-12): OAuth keys, JOBLENS_SECRET_KEY and the worker's SUPABASE_* (synthetic), plus the
    restore switch when `restore` is given. No app.state remote hooks: the callback takes its production path."""
    make_env(monkeypatch)
    monkeypatch.setenv("JOBLENS_SECRET_KEY", FAKE_SECRET)
    monkeypatch.setenv("SUPABASE_DB_URL", SYNTHETIC_URL)
    monkeypatch.setenv("SUPABASE_SYNC_PASSWORD", SYNTHETIC_SYNC_PW)
    if restore is not None:
        monkeypatch.setenv("JOBLENS_SUPA_RESTORE", restore)
    get_settings.cache_clear()
    return Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/",
        JOBLENS_DB_PATH=tmp_path / "t.db",
        JOBLENS_LLM_ENABLED="0",
    )


def test_restore_switch_off_means_no_supabase_lookup_on_sign_in(tmp_path, fake, monkeypatch):
    """Audit SA-12: the worker's SUPABASE_* + JOBLENS_SECRET_KEY in the API's env file do not turn restore-on-sign-in
    on. Without JOBLENS_SUPA_RESTORE a first-time sign-in builds no remote (so opens no connection) and never calls
    maybe_restore_on_sign_in; the user is created locally as before."""
    from joblens.supa import restore

    calls: list[str] = []
    real_maybe_restore = restore.maybe_restore_on_sign_in

    def spy_maybe_restore(*args, **kwargs):
        calls.append("maybe_restore_on_sign_in")
        return real_maybe_restore(*args, **kwargs)

    class NoPgRemote:
        def __init__(self, *args, **kwargs) -> None:
            calls.append("PgRemote")
            raise AssertionError("a Supabase remote was built with JOBLENS_SUPA_RESTORE off")

    monkeypatch.setattr("joblens.supa.pg.PgRemote", NoPgRemote)
    monkeypatch.setattr("joblens.supa.restore.maybe_restore_on_sign_in", spy_maybe_restore)
    settings = _supa_env(monkeypatch, tmp_path, restore=None)

    with TestClient(create_app(settings), base_url="https://testserver") as client:
        r = sign_in(client, "google")
        assert r.status_code == 303
        conn = cast(FastAPI, client.app).state.db
        row = conn.execute(
            "SELECT u.id FROM users u JOIN identities i ON i.user_id = u.id"
            " WHERE i.provider = 'google' AND i.subject = 'g-100'"
        ).fetchone()
        assert row is not None
    assert calls == []


def test_sign_in_remote_has_short_connect_and_statement_timeouts(tmp_path, fake, monkeypatch):
    """Audit SA-7: the sign-in path's PgRemote gives up connecting after 3 s (psycopg's default is 130 s) and runs
    statements with a 5 s timeout (the worker keeps 15 s)."""
    made: list[dict] = []

    class RecordingPgRemote:
        def __init__(self, dsn: str, *args, **kwargs) -> None:
            assert "joblens_sync.ref" in dsn and not args
            made.append(kwargs)

        def user_bundle_by_identity(self, provider: str, subject: str) -> dict | None:
            return None

        def close(self) -> None:
            pass

    monkeypatch.setattr("joblens.supa.pg.PgRemote", RecordingPgRemote)
    settings = _supa_env(monkeypatch, tmp_path, restore="1")

    with TestClient(create_app(settings), base_url="https://testserver") as client:
        assert sign_in(client, "google").status_code == 303
    assert made == [{"connect_timeout": 3, "statement_timeout_s": 5}]


class SlowRemote:
    """A remote whose lookup hangs (black-holed network): sleeps `delay_s`, then answers 'not found'."""

    def __init__(self, delay_s: float) -> None:
        self.delay_s = delay_s
        self.closed = threading.Event()

    def user_bundle_by_identity(self, provider: str, subject: str) -> dict | None:
        time.sleep(self.delay_s)
        return None

    def close(self) -> None:
        self.closed.set()


def test_restore_timeout_is_enforced_against_a_hanging_remote(tmp_path, box: Fernet, caplog):
    """Audit SA-7: `timeout_s` bounds the sign-in wait even when the remote call hangs (the stuck fetch thread is
    abandoned, not joined)."""
    conn = connect(tmp_path / "slow.db")
    migrate(conn)
    remote = SlowRemote(3.0)
    with capture_logs(caplog):
        t0 = time.monotonic()
        got = maybe_restore_on_sign_in(conn, lambda: remote, box, "google", "sub-slow", timeout_s=0.5)
        elapsed = time.monotonic() - t0
    assert got is None
    assert elapsed < 1.0, f"sign-in waited {elapsed:.2f} s for a 0.5 s restore timeout"
    skipped = [r for r in caplog.records if r.getMessage() == "restore_skipped"]
    # (capture_logs + caplog's root handler can both see one record: compare the set of reasons)
    assert skipped and {getattr(r, "reason", None) for r in skipped} == {"timeout"}
    assert remote.closed.wait(5)  # the abandoned fetch still finishes and closes its remote
    conn.close()


def _small_bundle(
    box: Fernet, uid: str = "u_atomic_000000000000000000000001", subject: str = "g-100"
) -> dict:
    return {
        "user": {"uid": uid, "email": "atomic@example.test", "display_name": "Atomic", "created_at": None},
        "identities": [{"provider": "google", "subject": subject, "user_uid": uid}],
        "identity_unlinks": [],
        "profiles": [
            {
                "uid": "p_atomic_00000000000000000000001",
                "user_uid": uid,
                "resume_sha256": "sha",
                "parser": "rules",
                "llm_status": "done",
                "created_at": "2026-10-31T12:00:00Z",
                "updated_at": "2026-10-31T12:00:00Z",
                "enc": crypto.seal(box, {"resume_text": "R", "profile_json": "{}", "preferences_json": "{}"}),
            }
        ],
    }


def _counts(conn) -> dict[str, int]:
    return {
        t: conn.execute(f"SELECT count(*) FROM {t}" + (" WHERE id > 0" if t == "users" else "")).fetchone()[0]
        for t in ("users", "identities", "profiles", "sync_outbox")
    }


def test_import_bundle_is_all_or_nothing(tmp_path, box: Fernet):
    """Audit SA-8: an import that fails half-way (after the user + identity inserts) leaves no partial account, and so
    no outbox rows that would push one."""
    conn = connect(tmp_path / "atomic.db")
    migrate(conn)
    before = _counts(conn)
    # A per-connection trigger makes the profile insert fail, i.e. after users + identities were written.
    conn.execute(
        "CREATE TEMP TRIGGER fail_profile BEFORE INSERT ON main.profiles BEGIN SELECT RAISE(ABORT, 'injected'); END"
    )
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        import_bundle(conn, _small_bundle(box), box)
    assert not conn.in_transaction
    assert _counts(conn) == before
    conn.close()


def test_sign_in_restore_never_commits_the_shared_connections_transaction(
    tmp_path, fake, monkeypatch, box: Fernet
):
    """Audit SA-8: the restore runs on its own short-lived connection. Another request's open BEGIN IMMEDIATE on the
    shared app.state.db stays open and private (the import waits for the write lock instead of COMMITting it)."""
    remote = FakeRemote()
    bundle = _small_bundle(box, uid="u_shared_tx_00000000000000000001")
    remote.upsert("users", {k: v for k, v in bundle["user"].items() if v is not None})
    remote.upsert("identities", bundle["identities"][0])

    with make_client_with_remote(tmp_path, remote, monkeypatch) as (client, _):
        shared = cast(FastAPI, client.app).state.db
        q = {
            k: v[0]
            for k, v in parse_qs(
                urlsplit(client.get("/auth/login/google", follow_redirects=False).headers["location"]).query
            ).items()
        }
        shared.execute("BEGIN IMMEDIATE")
        shared.execute(
            "INSERT INTO users (email, display_name) VALUES ('other@example.test', 'Other request')"
        )

        result: dict = {}

        def callback() -> None:
            result["r"] = client.get(
                "/auth/callback/google",
                params={"code": "fake-code", "state": q["state"]},
                follow_redirects=False,
            )

        t = threading.Thread(target=callback)
        t.start()
        t.join(1.0)
        # The other request's transaction is still open and its row invisible to everyone else.
        assert shared.in_transaction
        third = connect(client.app.state.settings.db_path)
        try:
            n = third.execute("SELECT count(*) FROM users WHERE email = 'other@example.test'").fetchone()[0]
            assert n == 0
        finally:
            third.close()
        shared.execute("ROLLBACK")  # that request fails: the restore must not have committed its row
        t.join(30)
        assert not t.is_alive()
        assert result["r"].status_code == 303
        assert (
            shared.execute("SELECT count(*) FROM users WHERE email = 'other@example.test'").fetchone()[0] == 0
        )
        restored = shared.execute(
            "SELECT u.uid FROM users u JOIN identities i ON i.user_id = u.id WHERE i.subject = 'g-100'"
        ).fetchone()
        assert restored is not None and restored[0] == "u_shared_tx_00000000000000000001"


def test_import_bundle_and_idempotency(tmp_path, box: Fernet):
    db_path = tmp_path / "idempotent.db"
    conn = connect(db_path)
    migrate(conn)

    # Pre-populate one public job in local DB to test re-linking
    ensure_source(conn, "greenhouse", "ats")
    raw = RawJob(
        source_id="greenhouse",
        external_id="gh-42",
        title="Software Engineer",
        company_name="Acme Corp",
        apply_url="https://acme.com/jobs/42",
    )
    upsert_jobs(conn, [normalize(raw)])
    cur = conn.cursor()
    cur.execute("SELECT job_id FROM job_sources WHERE source_id = 'greenhouse' AND external_id = 'gh-42'")
    local_job_id = cur.fetchone()[0]

    bundle = {
        "user": {
            "uid": "u_user1234567890abcdef1234567890ab",
            "email": "user@example.com",
            "display_name": "Test User",
            "created_at": "2026-10-31T12:00:00Z",
            "last_seen_at": "2026-10-31T12:00:00Z",
        },
        "identities": [
            {
                "provider": "google",
                "subject": "sub-google-1",
                "user_uid": "u_user1234567890abcdef1234567890ab",
            }
        ],
        "identity_unlinks": [],
        "profiles": [
            {
                "uid": "p_prof1234567890abcdef1234567890ab",
                "user_uid": "u_user1234567890abcdef1234567890ab",
                "resume_sha256": "sha256_mock_resume",
                "parser": "rules",
                "llm_status": "done",
                "created_at": "2026-10-31T12:00:00Z",
                "updated_at": "2026-10-31T12:00:00Z",
                "enc": crypto.seal(
                    box,
                    {
                        "resume_text": "Sample resume text line 1\nline 2",
                        "profile_json": '{"title": "Dev"}',
                        "preferences_json": "{}",
                    },
                ),
            }
        ],
        "saved_jobs": [
            {
                # Re-linked job
                "uid": "sj_11111111111111111111111111111111",
                "user_uid": "u_user1234567890abcdef1234567890ab",
                "status": "saved",
                "updated_at": "2026-10-31T12:00:00Z",
                "enc": crypto.seal(
                    box,
                    {
                        "note": "A note",
                        "title": "Software Engineer",
                        "company": "Acme Corp",
                        "location": "Remote",
                        "apply_url": "https://acme.com/jobs/42",
                        "source_keys": [["greenhouse", "gh-42"]],
                        "job_closed": False,
                    },
                ),
            },
            {
                # Placeholder job (no local match)
                "uid": "sj_22222222222222222222222222222222",
                "user_uid": "u_user1234567890abcdef1234567890ab",
                "status": "applied",
                "updated_at": "2026-10-31T12:00:00Z",
                "enc": crypto.seal(
                    box,
                    {
                        "note": "Applied note",
                        "title": "Old Closed Job",
                        "company": "Past Corp",
                        "location": "NY",
                        "apply_url": "https://past.test/job",
                        "source_keys": [["nonexistent", "x-999"]],
                        "job_closed": True,
                    },
                ),
            },
        ],
        "user_jobs": [
            {
                "uid": "uj_11111111111111111111111111111111",
                "user_uid": "u_user1234567890abcdef1234567890ab",
                "via": "paste",
                "platform": "web",
                "added_at": "2026-10-31T12:00:00Z",
                "enc": crypto.seal(
                    box,
                    {
                        "title": "Pasted Private Job",
                        "company": "Private Co",
                        "location": "SF",
                        "apply_url": "https://private.test/1",
                        "description_text": "Private JD",
                        "external_ref": "ref-1",
                    },
                ),
            }
        ],
        "fit_reports": [
            {
                "id": "fr_random123456",
                "user_uid": "u_user1234567890abcdef1234567890ab",
                "status": "done",
                "created_at": "2026-10-31T12:00:00Z",
                "finished_at": "2026-10-31T12:01:00Z",
                "enc": crypto.seal(
                    box,
                    {
                        "title": "Fit Title",
                        "company": "Fit Co",
                        "source_url": "https://fit.test",
                        "jd_text": "JD text content",
                        "stage2_json": "{}",
                        "result_json": '{"verdict": "strong"}',
                    },
                ),
            }
        ],
    }

    # 1. First import: restores all 7 records (1 user + 1 identity + 1 profile + 2 saved + 1 user_job + 1 fit_report)
    n1 = import_bundle(conn, bundle, box)
    assert n1 == 7

    # Verify user
    cur.execute("SELECT id, email, display_name FROM users WHERE uid = ?", (bundle["user"]["uid"],))
    u_row = cur.fetchone()
    assert u_row is not None
    user_id = u_row[0]
    assert u_row[1] == "user@example.com"
    assert u_row[2] == "Test User"

    # Verify identity
    cur.execute(
        "SELECT user_id FROM identities WHERE provider = ? AND subject = ?", ("google", "sub-google-1")
    )
    assert cur.fetchone()[0] == user_id

    # Verify profile (session_id is NULL)
    cur.execute(
        "SELECT user_id, session_id, resume_text FROM profiles WHERE uid = ?",
        ("p_prof1234567890abcdef1234567890ab",),
    )
    p_row = cur.fetchone()
    assert p_row[0] == user_id
    assert p_row[1] is None
    assert "Sample resume text" in p_row[2]

    # Verify saved_jobs (one re-linked, one placeholder)
    cur.execute(
        "SELECT job_id, status, note FROM saved_jobs WHERE uid = ?", ("sj_11111111111111111111111111111111",)
    )
    sj1 = cur.fetchone()
    assert sj1[0] == local_job_id
    assert sj1[1] == "saved"
    assert sj1[2] == "A note"

    cur.execute(
        "SELECT job_id, status FROM saved_jobs WHERE uid = ?", ("sj_22222222222222222222222222222222",)
    )
    sj2 = cur.fetchone()
    placeholder_job_id = sj2[0]
    cur.execute("SELECT owner_user_id, closed_at, fingerprint FROM jobs WHERE id = ?", (placeholder_job_id,))
    ph_job = cur.fetchone()
    assert ph_job[0] == user_id
    assert ph_job[1] is not None
    assert ph_job[2] == f"restored:{bundle['user']['uid']}:sj_22222222222222222222222222222222"

    # Verify user_job and private job
    cur.execute(
        "SELECT job_id, via, platform FROM user_jobs WHERE uid = ?", ("uj_11111111111111111111111111111111",)
    )
    uj_row = cur.fetchone()
    assert uj_row[1] == "paste"
    assert uj_row[2] == "web"
    priv_job_id = uj_row[0]
    cur.execute("SELECT owner_user_id, fingerprint FROM jobs WHERE id = ?", (priv_job_id,))
    priv_job = cur.fetchone()
    assert priv_job[0] == user_id
    assert priv_job[1] == f"restored:{bundle['user']['uid']}:uj_11111111111111111111111111111111"

    # Verify fit_report
    cur.execute("SELECT user_id, session_id, jd_text FROM fit_reports WHERE id = ?", ("fr_random123456",))
    fr_row = cur.fetchone()
    assert fr_row[0] == user_id
    assert fr_row[1] is None
    assert fr_row[2] == "JD text content"

    # 2. Second import: IDEMPOTENT (no-op, 0 rows restored)
    n2 = import_bundle(conn, bundle, box)
    assert n2 == 0


def test_sign_in_restores_user_and_lands_on_feed(tmp_path, fake, monkeypatch):
    remote = FakeRemote()
    # sealed with the app's own key (JOBLENS_SECRET_KEY=FAKE_SECRET): since AF3 a column that does not open aborts
    # the restore (audit SA-3) instead of importing a placeholder profile
    box = crypto.box(Settings(JOBLENS_SECRET_KEY=FAKE_SECRET, JOBLENS_DB_PATH=tmp_path / "unused.db"))
    assert box is not None

    # Seed remote with user and profile (matching fake google user info: sub='g-100')
    user_uid = "u_remote1234567890abcdef12345678"
    remote.upsert(
        "users",
        {
            "uid": user_uid,
            "email": "asha.fictional@example.org",
            "display_name": "Asha Test",
            "created_at": "2026-10-31T12:00:00Z",
            "last_seen_at": "2026-10-31T12:00:00Z",
        },
    )
    remote.upsert(
        "identities",
        {
            "provider": "google",
            "subject": "g-100",
            "user_uid": user_uid,
        },
    )
    remote.upsert(
        "profiles",
        {
            "uid": "p_remote1234567890abcdef12345678",
            "user_uid": user_uid,
            "resume_sha256": "sha_remote",
            "parser": "rules",
            "llm_status": "done",
            "created_at": "2026-10-31T12:00:00Z",
            "updated_at": "2026-10-31T12:00:00Z",
            "enc": crypto.seal(
                box,
                {
                    "resume_text": "Remote Resume",
                    "profile_json": '{"name": "Remote"}',
                    "preferences_json": "{}",
                },
            ),
        },
    )

    with make_client_with_remote(tmp_path, remote, monkeypatch) as (client, _):
        # Start login from a non-owned profile page (e.g. /p/0/feed)
        r_login = client.get("/auth/login/google?next=/p/0/feed", follow_redirects=False)
        assert r_login.status_code == 302
        q = {k: v[0] for k, v in parse_qs(urlsplit(r_login.headers["location"]).query).items()}

        # Callback
        r_cb = client.get(
            "/auth/callback/google",
            params={"code": "fake-code", "state": q["state"]},
            follow_redirects=False,
        )
        assert r_cb.status_code == 303
        app = cast(FastAPI, client.app)
        conn = app.state.db

        # User was restored into local SQLite
        cur = conn.cursor()
        cur.execute("SELECT id, uid FROM users WHERE uid = ?", (user_uid,))
        u = cur.fetchone()
        assert u is not None
        user_id = u[0]

        # Restored profile id
        cur.execute("SELECT id FROM profiles WHERE user_id = ?", (user_id,))
        prof_id = cur.fetchone()[0]

        # Redirected to user's restored profile feed!
        assert r_cb.headers["location"] == f"/p/{prof_id}/feed"


def test_sign_in_remote_failure_falls_back_cleanly(tmp_path, fake, monkeypatch, caplog):
    remote = FakeRemote()
    remote.fail_with = RemoteError("Supabase connection timed out")

    with make_client_with_remote(tmp_path, remote, monkeypatch) as (client, _):
        with capture_logs(caplog):
            r_login = client.get("/auth/login/google", follow_redirects=False)
            assert r_login.status_code == 302
            q = {k: v[0] for k, v in parse_qs(urlsplit(r_login.headers["location"]).query).items()}

            r_cb = client.get(
                "/auth/callback/google",
                params={"code": "fake-code", "state": q["state"]},
                follow_redirects=False,
            )
            # Sign-in MUST succeed and never 500!
            assert r_cb.status_code == 303
            assert "restore_skipped" in caplog.text

        # Local user was created despite remote failure
        app = cast(FastAPI, client.app)
        conn = app.state.db
        cur = conn.cursor()
        cur.execute("SELECT id, uid FROM users WHERE email = 'asha.fictional@example.org'")
        row = cur.fetchone()
        assert row is not None

        # Now verify conflicting identity push:
        # Supabase comes back up, but already has 'g-100' bound to a different remote user
        remote.fail_with = None
        remote.upsert(
            "users",
            {
                "uid": "u_other_user_remote_uid",
                "email": "asha.fictional@example.org",
                "display_name": "Other User",
                "created_at": "2026-10-31T12:00:00Z",
                "last_seen_at": "2026-10-31T12:00:00Z",
            },
        )
        remote.upsert(
            "identities",
            {
                "provider": "google",
                "subject": "g-100",
                "user_uid": "u_other_user_remote_uid",
            },
        )

        box = crypto.box(app.state.settings)
        assert box is not None
        with capture_logs(caplog):
            # Push should log identity_conflict and continue without error
            res = push_once(conn, remote, box)
            assert res["pending"] == 0
            assert "identity_conflict" in caplog.text


def test_restore_all_on_empty_db(tmp_path, box: Fernet):
    remote = FakeRemote()

    for i in range(1, 4):
        uid = f"u_test_user_{i:032d}"
        remote.upsert(
            "users",
            {
                "uid": uid,
                "email": f"u{i}@test.com",
                "display_name": f"User {i}",
                "created_at": "2026-10-31T12:00:00Z",
                "last_seen_at": "2026-10-31T12:00:00Z",
            },
        )
        remote.upsert(
            "identities",
            {
                "provider": "github",
                "subject": f"gh-sub-{i}",
                "user_uid": uid,
            },
        )
        remote.upsert(
            "profiles",
            {
                "uid": f"p_test_prof_{i:032d}",
                "user_uid": uid,
                "resume_sha256": f"sha_{i}",
                "parser": "rules",
                "llm_status": "done",
                "created_at": "2026-10-31T12:00:00Z",
                "updated_at": "2026-10-31T12:00:00Z",
                "enc": crypto.seal(
                    box,
                    {
                        "resume_text": f"Resume of {i}",
                        "profile_json": "{}",
                        "preferences_json": "{}",
                    },
                ),
            },
        )

    db_path = tmp_path / "empty_for_restore_all.db"
    conn = connect(db_path)
    migrate(conn)

    res = restore_all(conn, remote, box)
    assert res["users"] == 3
    # 3 users, 3 identities, 3 profiles = 9 restored records
    assert res["restored_records"] == 9

    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM users WHERE id > 0")
    assert cur.fetchone()[0] == 3
    cur.execute("SELECT count(*) FROM identities")
    assert cur.fetchone()[0] == 3
    cur.execute("SELECT count(*) FROM profiles")
    assert cur.fetchone()[0] == 3


def test_maybe_restore_on_sign_in_direct(tmp_path, box: Fernet, caplog):
    db_path = tmp_path / "maybe_restore.db"
    conn = connect(db_path)
    migrate(conn)

    # 1. Unconfigured -> returns None, logs restore_skipped
    with capture_logs(caplog):
        assert maybe_restore_on_sign_in(conn, None, box, "google", "sub-1") is None
        assert "restore_skipped" in caplog.text

    # 2. Remote has user -> restores and returns user_id
    remote = FakeRemote()
    uid = "u_direct_restore_user_0000000001"
    remote.upsert(
        "users",
        {
            "uid": uid,
            "email": "direct@test.com",
            "display_name": "Direct User",
            "created_at": "2026-10-31T12:00:00Z",
            "last_seen_at": "2026-10-31T12:00:00Z",
        },
    )
    remote.upsert(
        "identities",
        {
            "provider": "google",
            "subject": "sub-direct",
            "user_uid": uid,
        },
    )

    restored_uid = maybe_restore_on_sign_in(conn, lambda: remote, box, "google", "sub-direct")
    assert restored_uid is not None
    assert restored_uid > 0

    # 3. Identity now exists locally -> returns None without calling remote
    remote.fail_with = RemoteError("should not be called")
    assert maybe_restore_on_sign_in(conn, lambda: remote, box, "google", "sub-direct") is None


def test_supa_cli_tests_read_a_fake_home_env(tmp_path, monkeypatch):
    """Audit SA-17: the supa CLI falls back to ~/.hermes/.env; in these tests that is a temp file, never the real one."""
    assert Path.home().is_relative_to(tmp_path)  # checked first: nothing below may touch the real home
    (Path.home() / ".hermes").mkdir(parents=True)
    (Path.home() / ".hermes" / ".env").write_text("SUPABASE_SYNC_PASSWORD=fake-home-sync-pw\n")
    env = cli._load_supa_env(Settings(JOBLENS_DB_PATH=tmp_path / "x.db"))
    assert env == {"SUPABASE_SYNC_PASSWORD": "fake-home-sync-pw"}


def test_cli_restore_commands(tmp_path, monkeypatch, box: Fernet, capsys):
    db_path = tmp_path / "cli_restore.db"
    conn = connect(db_path)
    migrate(conn)
    conn.close()

    monkeypatch.setenv("JOBLENS_DB_PATH", str(db_path))
    monkeypatch.setenv("JOBLENS_SECRET_KEY", "")

    # Refuses without secret
    get_settings.cache_clear()
    assert cli.main(["supa", "restore", "--all"]) == 2
    assert cli.main(["supa", "restore", "--uid", "some_uid"]) == 2

    # Refuses without sync DSN
    monkeypatch.setenv("JOBLENS_SECRET_KEY", FAKE_SECRET)
    monkeypatch.setenv("SUPABASE_DB_URL", "")
    get_settings.cache_clear()
    assert cli.main(["supa", "restore", "--all"]) == 2

    # Works with remote
    remote = FakeRemote()
    uid = "u_cli_user_00000000000000000001"
    remote.upsert(
        "users",
        {
            "uid": uid,
            "email": "cli@test.com",
            "display_name": "CLI User",
            "created_at": "2026-10-31T12:00:00Z",
            "last_seen_at": "2026-10-31T12:00:00Z",
        },
    )
    remote.upsert(
        "identities",
        {
            "provider": "google",
            "subject": "cli-sub-1",
            "user_uid": uid,
        },
    )

    monkeypatch.setenv("SUPABASE_DB_URL", SYNTHETIC_URL)
    monkeypatch.setenv("SUPABASE_SYNC_PASSWORD", SYNTHETIC_SYNC_PW)
    get_settings.cache_clear()
    monkeypatch.setattr("joblens.supa.pg.PgRemote", lambda dsn: remote)

    # restore --all
    ret_all = cli.main(["supa", "restore", "--all"])
    assert ret_all == 0
    out_all = capsys.readouterr().out
    assert '"users": 1' in out_all
    assert '"restored_records": 2' in out_all

    # restore --uid
    ret_uid = cli.main(["supa", "restore", "--uid", uid])
    assert ret_uid == 0
    out_uid = capsys.readouterr().out
    assert f'"uid": "{uid}"' in out_uid

    # restore --uid nonexistent
    ret_missing = cli.main(["supa", "restore", "--uid", "nonexistent_uid"])
    assert ret_missing == 1
