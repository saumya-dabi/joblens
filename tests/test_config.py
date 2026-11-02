from pathlib import Path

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


def test_supa_restore_defaults_off(tmp_path):
    """Audit SA-12: restore-on-sign-in is an explicit opt-in, never implied by SUPABASE_* being present."""
    s = Settings(
        JOBLENS_DB_PATH=tmp_path / "x.db",
        SUPABASE_DB_URL="postgresql://postgres.ref:[YOUR-PASSWORD]@aws-0.pooler.supabase.com:5432/postgres",
        SUPABASE_SYNC_PASSWORD="sync_secret_pw",
        JOBLENS_SECRET_KEY="x" * 32,
    )
    assert s.supa_restore is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1", True), ("true", True), ("yes", True), ("on", True), ("0", False), ("false", False), ("", False)],
)
def test_supa_restore_env_flag(monkeypatch, tmp_path, raw, expected):
    """JOBLENS_SUPA_RESTORE takes the same forms as the other JOBLENS_* bool flags (blank = off, like READ_ONLY)."""
    monkeypatch.setenv("JOBLENS_SUPA_RESTORE", raw)
    assert Settings(JOBLENS_DB_PATH=tmp_path / "x.db").supa_restore is expected


def test_production_config_has_no_test_hooks():
    """Audit SA-17: production config must not switch behaviour on whether pytest is loaded."""
    import joblens.config

    assert "pytest" not in Path(joblens.config.__file__).read_text("utf-8")


def test_production_settings_read_dotenv_in_working_directory(monkeypatch, tmp_path):
    """Without the test isolation, Settings() reads the `.env` of its working directory (the production default)."""
    from tests.conftest import PRODUCTION_ENV_FILE

    monkeypatch.setitem(Settings.model_config, "env_file", PRODUCTION_ENV_FILE)
    monkeypatch.delenv("JOBLENS_DB_PATH", raising=False)
    monkeypatch.delenv("JOBLENS_PORT", raising=False)
    (tmp_path / ".env").write_text(f"JOBLENS_PORT=9123\nJOBLENS_DB_PATH={tmp_path / 'from-dotenv.db'}\n")
    monkeypatch.chdir(tmp_path)
    s = Settings()
    assert (s.port, s.db_path) == (9123, tmp_path / "from-dotenv.db")


def test_production_process_reads_dotenv(tmp_path):
    """The same in a fresh interpreter (no pytest, no conftest): the shipped default really is `.env`."""
    import os
    import subprocess
    import sys

    repo = Path(__file__).resolve().parents[1]
    (tmp_path / ".env").write_text("JOBLENS_PORT=9124\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("JOBLENS_", "SUPABASE_"))}
    env["PYTHONPATH"] = str(repo)
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", "from joblens.config import Settings; print(Settings().port)"],
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
        env=env,
    )
    assert out.stdout.strip() == "9124"


def test_tests_ignore_a_dotenv_in_the_working_directory(monkeypatch, tmp_path):
    """The autouse isolation keeps every test away from a checkout's `.env` (its real keys and DB path)."""
    (tmp_path / ".env").write_text("JOBLENS_PORT=9125\nJOBLENS_SECRET_KEY=" + "y" * 40 + "\n")
    monkeypatch.chdir(tmp_path)
    s = Settings()
    assert s.port != 9125 and s.secret_key is None


def test_db_path_is_pinned_to_the_tests_tmp_path(tmp_path):
    """The autouse fixture points JOBLENS_DB_PATH at a per-test DB, never <checkout>/data/joblens.db."""
    from joblens.config import get_settings

    assert get_settings().db_path.is_relative_to(tmp_path)
    assert Settings().db_path.is_relative_to(tmp_path)
