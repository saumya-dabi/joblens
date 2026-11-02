"""The shell's Supabase credentials and secret key never reach a test (tests/conftest.py `_isolate_env`).

The module fixture below plants synthetic values in os.environ BEFORE the function-scoped autouse fixture runs
(higher-scoped fixtures are set up first), standing in for a developer shell that exports the real ones.
"""

import os

import pytest

from joblens.config import Settings, get_settings

ISOLATED = ("SUPABASE_DB_URL", "SUPABASE_DB_PASSWORD", "SUPABASE_SYNC_PASSWORD", "JOBLENS_SECRET_KEY")
SYNTHETIC = {
    "SUPABASE_DB_URL": "postgresql://postgres.fictional:[YOUR-PASSWORD]@pooler.invalid:5432/postgres",
    "SUPABASE_DB_PASSWORD": "fictional-admin-pw",
    "SUPABASE_SYNC_PASSWORD": "fictional-sync-pw",
    "JOBLENS_SECRET_KEY": "fictional-shell-secret-key-0123456789abcdef",
}


@pytest.fixture(scope="module")
def shell_exports():
    saved = {n: os.environ.get(n) for n in ISOLATED}
    os.environ.update(SYNTHETIC)
    get_settings.cache_clear()
    yield
    for name, value in saved.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    get_settings.cache_clear()


def test_shell_exports_are_invisible_to_settings(shell_exports):
    for name in ISOLATED:
        assert name not in os.environ
    s = Settings()
    assert s.supabase_db_url is None
    assert s.supabase_db_password is None
    assert s.supabase_sync_password is None
    assert s.secret_key is None


def test_cached_settings_getter_sees_none_too(shell_exports):
    s = get_settings()
    assert s.supabase_db_url is None and s.supabase_db_password is None
    assert s.supabase_sync_password is None and s.secret_key is None


def test_a_test_can_still_set_them_explicitly(shell_exports, monkeypatch):
    monkeypatch.setenv("SUPABASE_SYNC_PASSWORD", "explicit-fictional")
    value = Settings().supabase_sync_password
    assert value is not None and value.get_secret_value() == "explicit-fictional"
