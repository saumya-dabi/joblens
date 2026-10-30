"""Signing (OAuth state cookie) and encryption (stored Google tokens), both keyed from JOBLENS_SECRET_KEY.

- State cookie: HMAC-SHA256 over a base64url JSON payload with an issue time, checked with a max age. Without
  JOBLENS_SECRET_KEY a random per-process key is used, so sign-in still works (a login started before a restart
  just has to be retried); the state value is also compared with the query parameter, so the cookie never has to
  be trusted on its own.
- Token encryption: Fernet (AES-128-CBC + HMAC-SHA256) with a key derived by HKDF-SHA256 from JOBLENS_SECRET_KEY.
  There is no fallback: without the key no grant is stored, so Gmail sync is disabled.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from joblens.config import Settings

MIN_SECRET_LEN = 32
_EPHEMERAL = secrets.token_bytes(32)


def secret_key(settings: Settings) -> bytes | None:
    """The configured secret, or None when unset or too short to be safe (< 32 chars)."""
    raw = settings.secret_key.get_secret_value().strip() if settings.secret_key else ""
    return raw.encode("utf-8") if len(raw) >= MIN_SECRET_LEN else None


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _mac_key(settings: Settings, purpose: str) -> bytes:
    base = secret_key(settings) or _EPHEMERAL
    return hmac.new(base, f"joblens:{purpose}".encode(), hashlib.sha256).digest()


def sign(settings: Settings, payload: dict[str, Any], purpose: str = "oauth-state") -> str:
    body = _b64(json.dumps({**payload, "iat": int(time.time())}, separators=(",", ":")).encode("utf-8"))
    mac = _b64(hmac.new(_mac_key(settings, purpose), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{mac}"


def unsign(
    settings: Settings, token: str | None, max_age_s: int, purpose: str = "oauth-state"
) -> dict[str, Any] | None:
    """The payload when the signature is valid and younger than max_age_s, else None."""
    if not token or len(token) > 4096 or "." not in token:
        return None
    body, _, mac = token.rpartition(".")
    want = _b64(hmac.new(_mac_key(settings, purpose), body.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(want, mac):
        return None
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    age = time.time() - float(payload.get("iat", 0))
    if age < -60 or age > max_age_s:
        return None
    return payload


def fernet(settings: Settings) -> Fernet | None:
    key = secret_key(settings)
    if key is None:
        return None
    derived = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=b"joblens-oauth-grants", info=b"fernet-v1"
    ).derive(key)
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt(settings: Settings, text: str | None) -> str | None:
    f = fernet(settings)
    if f is None or text is None:
        return None
    return f.encrypt(text.encode("utf-8")).decode("ascii")


def decrypt(settings: Settings, token: str | None) -> str | None:
    f = fernet(settings)
    if f is None or not token:
        return None
    try:
        return f.decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None


def pkce_pair() -> tuple[str, str]:
    """(code_verifier, S256 code_challenge), RFC 7636."""
    verifier = secrets.token_urlsafe(48)
    return verifier, _b64(hashlib.sha256(verifier.encode("ascii")).digest())
