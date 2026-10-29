import pytest

from joblens.config import Settings


def test_absolute_url_from_public_base(tmp_path):
    s = Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app/", JOBLENS_DB_PATH=tmp_path / "x.db")
    assert s.absolute_url("/auth/callback/google") == "https://getjoblens.vercel.app/auth/callback/google"


def test_rejects_relative_base(tmp_path):
    with pytest.raises(ValueError):
        Settings(PUBLIC_BASE_URL="getjoblens.vercel.app", JOBLENS_DB_PATH=tmp_path / "x.db")


def test_env_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBLENS_PORT", "9999")
    monkeypatch.setenv("SOURCE_LINKEDIN_GUEST", "0")
    s = Settings(JOBLENS_DB_PATH=tmp_path / "x.db")
    assert s.port == 9999
    assert s.source_linkedin_guest is False
