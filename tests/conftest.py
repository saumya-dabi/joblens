import os

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings, get_settings

# Production reads the project `.env` (Settings.model_config). Tests never do (audit SA-17): a checkout's `.env` holds
# real keys and DB paths. Switched off here, at conftest import, because `joblens.main` builds `app = create_app()` when
# it is imported. The production value is kept for the test that proves production still reads `.env`.
PRODUCTION_ENV_FILE = Settings.model_config.get("env_file")
Settings.model_config["env_file"] = None

from joblens.llm import KEY_ENV  # noqa: E402
from joblens.main import create_app  # noqa: E402  (after the .env switch above)

# Real credentials a developer shell may export. No test may see them: once sync runs whenever they are present,
# `make check` would connect and push to the real Supabase. Tests that need a value set a synthetic one.
# JOBLENS_SUPA_RESTORE (audit SA-12) turns restore-on-sign-in on: off unless a test sets it. The OAuth client ids and
# secrets (agent shells export them from ~/.hermes/.env) would enable providers a test means to leave off.
ISOLATED_ENV = (
    "SUPABASE_DB_URL",
    "SUPABASE_DB_PASSWORD",
    "SUPABASE_SYNC_PASSWORD",
    "JOBLENS_SECRET_KEY",
    "JOBLENS_SUPA_RESTORE",
    # B11: the privacy copy's hosting statement; a shell's aws-mumbai would flip the Oracle default copy in tests.
    "JOBLENS_HOSTING_REGION",
    # Product analytics: a shell's real token would make tests send to the real PostHog project.
    "JOBLENS_POSTHOG_TOKEN",
    "JOBLENS_POSTHOG_HOST",
    "JOBLENS_ANALYTICS",
    "JOBLENS_POSTHOG_DELETE_KEY",
    "JOBLENS_POSTHOG_PROJECT_ID",
    "JOBLENS_INTERNAL_IPS",
    "JOBLENS_INTERNAL_EMAILS",
    # DR-029: Gmail connect (restricted scope) stays off unless a test turns it on.
    "JOBLENS_GMAIL_CONNECT",
    # Alerts inbox: off unless a test turns it on; a shell's domain/bucket must not leak into address or S3 tests.
    "JOBLENS_ALERTS_INBOX",
    "JOBLENS_ALERTS_DOMAIN",
    "JOBLENS_INBOUND_BUCKET",
    *(f"JOBLENS_{p}_CLIENT_{part}" for p in ("GOOGLE", "GITHUB", "LINKEDIN") for part in ("ID", "SECRET")),
)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch, tmp_path):
    """Clear the shell's Supabase credentials and secret key (and the cached settings built from them), keep `.env`
    files out, and point JOBLENS_DB_PATH at a per-test DB (tests override it with their own setenv / Settings arg)."""
    for name in ISOLATED_ENV:
        monkeypatch.delenv(name, raising=False)
    # No real AI key in any test (tests/test_no_real_ai_keys.py): routes that build the real client directly would
    # otherwise call the provider with the shell's keys, or with ~/.hermes/.env's (load_keys' fallback file).
    for name in KEY_ENV.values():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JOBLENS_SECRETS_FILE", os.devnull)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("JOBLENS_DB_PATH", str(tmp_path / "joblens.db"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _drain_background_jobs():
    """Every test waits for the background work it started (Stage 3 rerank jobs, Gmail syncs) before it ends.

    Those jobs run on process-wide thread pools. One that outlives its test keeps its profile id in the pool's
    `_active` map (the next test's profile 1 then looks "already running") and logs after pytest has closed the
    captured streams ("--- Logging error ---" at the end of `make check`)."""
    yield
    from joblens.auth import gmail
    from joblens.match import rerank_jobs

    idle = rerank_jobs.wait_idle(60) and gmail.wait_idle(60)
    assert idle, "a background rerank/Gmail job was still running 60 s after its test ended"


@pytest.fixture(autouse=True)
def _no_ambient_origin_key(monkeypatch):
    """Agent shells export ~/.hermes/.env, which carries JOBLENS_ORIGIN_KEY (the AWS origin lock). Settings() reads it
    for every test, and joblens.main fills app.state.settings at import time. Set the var blank to disable the lock in
    all tests that do not explicitly pass a key."""
    monkeypatch.setenv("JOBLENS_ORIGIN_KEY", "")
    monkeypatch.delenv("JOBLENS_ORIGIN_KEY", raising=False)
    # Same for the cutover's read-only mode (JOBLENS_READ_ONLY): a leaked "true" would turn every write into a 503.
    monkeypatch.setenv("JOBLENS_READ_ONLY", "")
    monkeypatch.delenv("JOBLENS_READ_ONLY", raising=False)
    # And the EC2 secret guard (JOBLENS_REQUIRE_SECRET): a leaked "1" would make every Settings() without a key fail.
    monkeypatch.setenv("JOBLENS_REQUIRE_SECRET", "")
    monkeypatch.delenv("JOBLENS_REQUIRE_SECRET", raising=False)


@pytest.fixture
def ph_events():
    """A fake PostHog client (joblens.analytics.testing.Recorder) for the test; analytics is off again afterwards."""
    from joblens import analytics
    from joblens.analytics.testing import Recorder

    rec = Recorder()
    analytics.use(rec)
    yield rec
    analytics.use(None)


@pytest.fixture
def settings(tmp_path):
    return Settings(PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=tmp_path / "t.db")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c
