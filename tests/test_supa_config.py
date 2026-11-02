"""Supabase DSN building (joblens.supa.config). Synthetic values only."""

from urllib.parse import unquote

import pytest

from joblens.config import Settings
from joblens.supa import config

POOLER = (
    "postgresql://postgres.abcdefghijref:[YOUR-PASSWORD]@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
)


def _env(**kw):
    base = {"SUPABASE_DB_URL": POOLER, "SUPABASE_DB_PASSWORD": "plainpw", "SUPABASE_SYNC_PASSWORD": "syncpw"}
    base.update(kw)
    return {k: v for k, v in base.items() if v is not None}


def test_admin_dsn_inserts_password():
    assert config.admin_dsn(_env()) == (
        "postgresql://postgres.abcdefghijref:plainpw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
    )


@pytest.mark.parametrize("pw", ["p@ss/word#1%", "a:b@c/d?e#f%g h", "%40already", "[]{}!$&'()*+,;="])
def test_admin_dsn_quotes_special_characters(pw):
    dsn = config.admin_dsn(_env(SUPABASE_DB_PASSWORD=pw))
    prefix = "postgresql://postgres.abcdefghijref:"
    suffix = "@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
    assert dsn.startswith(prefix) and dsn.endswith(suffix)
    quoted = dsn[len(prefix) : -len(suffix)]
    for ch in "@/#:?[] ":
        assert ch not in quoted
    assert unquote(quoted) == pw


def test_admin_dsn_parses_with_libpq_rules():
    """The DSN must split back into the same user/host/port/db, whatever the password holds."""
    from urllib.parse import urlsplit

    parts = urlsplit(config.admin_dsn(_env(SUPABASE_DB_PASSWORD="x@y/z#w%v")))
    assert parts.username == "postgres.abcdefghijref"
    assert unquote(parts.password) == "x@y/z#w%v"
    assert parts.hostname == "aws-0-ap-south-1.pooler.supabase.com"
    assert parts.port == 5432
    assert parts.path == "/postgres"


@pytest.mark.parametrize(
    "env",
    [
        {},
        _env(SUPABASE_DB_URL=None),
        _env(SUPABASE_DB_PASSWORD=None),
        _env(SUPABASE_DB_URL=""),
        _env(SUPABASE_DB_PASSWORD="   "),
        _env(SUPABASE_DB_URL="postgresql://postgres.abc:@host:5432/postgres"),  # no placeholder
        _env(SUPABASE_DB_URL="not a url [YOUR-PASSWORD]"),
    ],
)
def test_admin_dsn_missing_pieces_is_none(env):
    assert config.admin_dsn(env) is None


def test_sync_dsn_uses_sync_role_with_project_ref():
    dsn = config.sync_dsn(_env(SUPABASE_SYNC_PASSWORD="s@nc/pw#%"))
    assert dsn == (
        "postgresql://joblens_sync.abcdefghijref:s%40nc%2Fpw%23%25"
        "@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
    )


def test_sync_dsn_does_not_need_admin_password():
    assert config.sync_dsn(_env(SUPABASE_DB_PASSWORD=None)) is not None


def test_sync_dsn_direct_connection_user_has_no_ref():
    url = "postgresql://postgres:[YOUR-PASSWORD]@db.abcdefghijref.supabase.co:5432/postgres"
    assert config.sync_dsn(_env(SUPABASE_DB_URL=url)) == (
        "postgresql://joblens_sync:syncpw@db.abcdefghijref.supabase.co:5432/postgres"
    )


@pytest.mark.parametrize(
    "env",
    [
        {},
        _env(SUPABASE_SYNC_PASSWORD=None),
        _env(SUPABASE_SYNC_PASSWORD=""),
        _env(SUPABASE_DB_URL=None),
        _env(SUPABASE_DB_URL="postgresql://someone.else:[YOUR-PASSWORD]@host:5432/postgres"),
    ],
)
def test_sync_dsn_missing_pieces_is_none(env):
    assert config.sync_dsn(env) is None


def test_settings_fields_default_to_none(tmp_path, monkeypatch):
    for name in ("SUPABASE_DB_URL", "SUPABASE_DB_PASSWORD", "SUPABASE_SYNC_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    s = Settings(JOBLENS_DB_PATH=tmp_path / "x.db", _env_file=None)
    assert s.supabase_db_url is None
    assert s.supabase_db_password is None
    assert s.supabase_sync_password is None
    assert config.admin_dsn(config.settings_env(s)) is None
    assert config.sync_dsn(config.settings_env(s)) is None


def test_settings_fields_are_secret_and_feed_the_dsn(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPABASE_DB_URL", POOLER)
    monkeypatch.setenv("SUPABASE_DB_PASSWORD", "adm#pw")
    monkeypatch.setenv("SUPABASE_SYNC_PASSWORD", "syn/pw")
    s = Settings(JOBLENS_DB_PATH=tmp_path / "x.db", _env_file=None)
    assert "adm#pw" not in repr(s) and "syn/pw" not in repr(s)
    env = config.settings_env(s)
    assert config.admin_dsn(env).startswith("postgresql://postgres.abcdefghijref:adm%23pw@")
    assert config.sync_dsn(env).startswith("postgresql://joblens_sync.abcdefghijref:syn%2Fpw@")
