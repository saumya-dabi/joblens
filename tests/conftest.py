import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app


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


@pytest.fixture
def settings(tmp_path):
    return Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app/", JOBLENS_DB_PATH=tmp_path / "t.db")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c
