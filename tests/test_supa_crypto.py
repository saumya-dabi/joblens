"""The Supabase crypto box (joblens.supa.crypto). Synthetic secrets only."""

import pytest
from cryptography.fernet import InvalidToken

from joblens.auth import crypto as auth_crypto
from joblens.config import Settings
from joblens.supa import crypto

SECRET_A = "a" * 24 + "-synthetic-test-secret-A"
SECRET_B = "b" * 24 + "-synthetic-test-secret-B"


def _settings(tmp_path, secret):
    return Settings(JOBLENS_DB_PATH=tmp_path / "x.db", JOBLENS_SECRET_KEY=secret, _env_file=None)


@pytest.mark.parametrize(
    "value",
    [
        "resume text",
        {"skills": ["python", "sql"], "years": 7, "remote": True, "salary": None},
        ["a", 1, 2.5, None, {"x": "y"}],
        "हिन्दी रिज़्यूमे 🚀 " * 500,
        "",
        None,
    ],
)
def test_round_trip(tmp_path, value):
    box = crypto.box(_settings(tmp_path, SECRET_A))
    token = crypto.seal(box, value)
    assert isinstance(token, str)
    assert crypto.unseal(box, token) == value


def test_same_secret_derives_same_box(tmp_path):
    token = crypto.seal(crypto.box(_settings(tmp_path, SECRET_A)), {"k": "v"})
    assert crypto.unseal(crypto.box(_settings(tmp_path, SECRET_A)), token) == {"k": "v"}


def test_wrong_key_fails(tmp_path):
    token = crypto.seal(crypto.box(_settings(tmp_path, SECRET_A)), "private note")
    with pytest.raises(InvalidToken):
        crypto.unseal(crypto.box(_settings(tmp_path, SECRET_B)), token)


def test_tampered_token_fails(tmp_path):
    box = crypto.box(_settings(tmp_path, SECRET_A))
    token = crypto.seal(box, "private note")
    with pytest.raises(InvalidToken):
        crypto.unseal(box, token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB"))


def test_non_ascii_token_is_an_invalid_token_and_not_echoed(tmp_path):
    box = crypto.box(_settings(tmp_path, SECRET_A))
    bad = crypto.seal(box, "private note") + "é-fictional-marker"
    with pytest.raises(InvalidToken) as exc:
        crypto.unseal(box, bad)
    assert "fictional-marker" not in repr(exc.value) and exc.value.__context__ is None
    assert exc.value.__cause__ is None


def test_box_is_separate_from_the_oauth_grant_key(tmp_path):
    s = _settings(tmp_path, SECRET_A)
    token = crypto.seal(crypto.box(s), "x")
    with pytest.raises(InvalidToken):
        auth_crypto.fernet(s).decrypt(token.encode("ascii"))


@pytest.mark.parametrize("secret", [None, "", "short", "x" * 31, " " * 40, "y" * 31 + "   "])
def test_missing_or_short_secret_gives_no_box(tmp_path, monkeypatch, secret):
    monkeypatch.delenv("JOBLENS_SECRET_KEY", raising=False)
    kw = {} if secret is None else {"JOBLENS_SECRET_KEY": secret}
    s = Settings(JOBLENS_DB_PATH=tmp_path / "x.db", _env_file=None, **kw)
    assert crypto.box(s) is None


def test_exactly_32_chars_is_enough(tmp_path):
    assert crypto.box(_settings(tmp_path, "z" * 32)) is not None


@pytest.mark.parametrize(
    "plain",
    ["Senior Data Engineer at Acme, 12 Baker Street", "my-secret-resume-phrase", "हिन्दी", "🚀rocket"],
)
def test_sealed_text_never_contains_plaintext(tmp_path, plain):
    box = crypto.box(_settings(tmp_path, SECRET_A))
    token = crypto.seal(box, {"note": plain, "list": [plain]})
    assert plain not in token
    for word in plain.split():
        if len(word) >= 4:
            assert word not in token
    assert "note" not in token


def test_sealing_is_randomised(tmp_path):
    box = crypto.box(_settings(tmp_path, SECRET_A))
    assert crypto.seal(box, "same") != crypto.seal(box, "same")
