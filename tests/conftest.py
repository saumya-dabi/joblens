import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings, get_settings
from joblens.main import create_app

# Real credentials a developer shell may export. No test may see them: once sync runs whenever they are present,
# `make check` would connect and push to the real Supabase. Tests that need a value set a synthetic one.
ISOLATED_ENV = ("SUPABASE_DB_URL", "SUPABASE_DB_PASSWORD", "SUPABASE_SYNC_PASSWORD", "JOBLENS_SECRET_KEY")


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch):
    """Clear the shell's Supabase credentials and secret key (and the cached settings built from them)."""
    for name in ISOLATED_ENV:
        monkeypatch.delenv(name, raising=False)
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
def settings(tmp_path):
    return Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app/", JOBLENS_DB_PATH=tmp_path / "t.db")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c
