import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app


@pytest.fixture
def settings(tmp_path):
    return Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app/", JOBLENS_DB_PATH=tmp_path / "t.db")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c
