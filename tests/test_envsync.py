"""joblens.ops.envsync guards (Plan B, B6).

- Ruling RB2: the Oracle copy list never carries JOBLENS_ORIGIN_KEY or JOBLENS_VERCEL_PATH_SECRET (an origin key in
  the Oracle project .env makes every tunnel request 403 once the origin lock is live).
- JOBLENS_REQUIRE_SECRET (set by the EC2 units): envsync and Settings refuse to run without the existing
  JOBLENS_SECRET_KEY instead of generating one or running keyless (stored Gmail grants would be unreadable).
"""

from __future__ import annotations

import os

import pytest
from pydantic import ValidationError

from joblens.config import Settings
from joblens.ops import envsync
from joblens.ops.envexec import parse_env

KEY = "s" * 44


def _files(tmp_path, env_text: str | None = None):
    env, secrets_file = tmp_path / ".env", tmp_path / "secrets.env"
    if env_text is not None:
        env.write_text(env_text)
    secrets_file.write_text("")
    return env, secrets_file


def test_oracle_copy_never_includes_origin_key_or_vercel_path_secret():
    assert "JOBLENS_ORIGIN_KEY" not in envsync.COPY
    assert "JOBLENS_VERCEL_PATH_SECRET" not in envsync.COPY


def test_sync_still_generates_a_secret_key_by_default(tmp_path):
    env, secrets_file = _files(tmp_path)
    res = envsync.sync(env, secrets_file)
    assert "JOBLENS_SECRET_KEY" in res["added"]
    assert len(parse_env(env)["JOBLENS_SECRET_KEY"]) >= 32


def test_sync_require_secret_raises_instead_of_generating(tmp_path):
    env, secrets_file = _files(tmp_path, "CUSTOM=1\nJOBLENS_SECRET_KEY=short\n")
    before = env.read_text()
    with pytest.raises(envsync.MissingSecret, match="JOBLENS_SECRET_KEY"):
        envsync.sync(env, secrets_file, require_secret=True)
    assert env.read_text() == before  # nothing written


def test_sync_require_secret_keeps_an_existing_key(tmp_path):
    env, secrets_file = _files(tmp_path, f"JOBLENS_SECRET_KEY={KEY}\n")
    res = envsync.sync(env, secrets_file, require_secret=True)
    assert "JOBLENS_SECRET_KEY" not in res["added"]
    assert parse_env(env)["JOBLENS_SECRET_KEY"] == KEY


def test_require_secret_env_flag_turns_the_guard_on(tmp_path, monkeypatch):
    env, secrets_file = _files(tmp_path)
    monkeypatch.setenv("JOBLENS_REQUIRE_SECRET", "1")
    with pytest.raises(envsync.MissingSecret):
        envsync.sync(env, secrets_file)
    assert not env.exists()


@pytest.mark.parametrize("flag", ["", "0", "false"])
def test_require_secret_env_flag_blank_zero_or_false_is_off(tmp_path, monkeypatch, flag):
    env, secrets_file = _files(tmp_path)
    monkeypatch.setenv("JOBLENS_REQUIRE_SECRET", flag)
    assert "JOBLENS_SECRET_KEY" in envsync.sync(env, secrets_file)["added"]


def test_settings_refuse_to_start_without_the_secret_when_required(monkeypatch):
    monkeypatch.setenv("JOBLENS_REQUIRE_SECRET", "1")
    monkeypatch.delenv("JOBLENS_SECRET_KEY", raising=False)  # agent shells export ~/.hermes/.env
    with pytest.raises(ValidationError, match="JOBLENS_SECRET_KEY"):
        Settings(_env_file=None)
    assert Settings(_env_file=None, JOBLENS_SECRET_KEY=KEY).secret_key.get_secret_value() == KEY


def test_settings_refuse_a_key_too_short_for_crypto_when_required(monkeypatch):
    # joblens.auth.crypto ignores keys under 32 characters, which would be running keyless all the same.
    monkeypatch.setenv("JOBLENS_REQUIRE_SECRET", "1")
    with pytest.raises(ValidationError, match="JOBLENS_SECRET_KEY"):
        Settings(_env_file=None, JOBLENS_SECRET_KEY="k" * 31)
    assert Settings(_env_file=None, JOBLENS_SECRET_KEY="k" * 32).require_secret is True


def test_settings_refusal_never_echoes_the_key(monkeypatch):
    short = "fictional-short-key"
    monkeypatch.setenv("JOBLENS_REQUIRE_SECRET", "1")
    monkeypatch.setenv("JOBLENS_SECRET_KEY", short)
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None)
    assert short not in str(exc.value)


def test_settings_without_the_flag_or_with_a_blank_flag_start_keyless(monkeypatch):
    monkeypatch.delenv("JOBLENS_SECRET_KEY", raising=False)
    assert Settings(_env_file=None).secret_key is None  # Oracle behaviour unchanged when the flag is unset
    monkeypatch.setenv("JOBLENS_REQUIRE_SECRET", "")
    assert Settings(_env_file=None).require_secret is False


def test_suite_never_inherits_the_require_secret_flag():
    # tests/conftest.py clears it: agent shells export ~/.hermes/.env, and a leaked JOBLENS_REQUIRE_SECRET=1 would
    # make every Settings() without a key fail. Read the one value into a local first: pytest's assertion message
    # would otherwise print os.environ (every exported secret) when this fails.
    flag = os.environ.get("JOBLENS_REQUIRE_SECRET")
    assert flag is None
