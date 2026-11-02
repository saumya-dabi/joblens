"""The Supabase crypto box: Fernet keyed by HKDF-SHA256 over JOBLENS_SECRET_KEY (info `joblens-supabase-v1`).

The derivation is part of the stored data format: changing the salt/info/length makes every sealed column in
Supabase unreadable. It is deliberately separate from the OAuth-grant key in `joblens.auth.crypto` (different
HKDF info), so neither key can open the other's ciphertexts. Without a secret of at least 32 characters there is
no box and sync stays off.

`seal` serialises any JSON value (UTF-8, compact) and encrypts it; `unseal` reverses that and raises
`cryptography.fernet.InvalidToken` on a wrong key or tampered token.
"""

from __future__ import annotations

import base64
import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from joblens.auth.crypto import secret_key
from joblens.config import Settings

HKDF_INFO = b"joblens-supabase-v1"


def box(settings: Settings) -> Fernet | None:
    """The Fernet box for Supabase columns, or None when JOBLENS_SECRET_KEY is missing or < 32 chars."""
    key = secret_key(settings)
    if key is None:
        return None
    derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=HKDF_INFO).derive(key)
    return Fernet(base64.urlsafe_b64encode(derived))


def seal(box: Fernet, value: Any) -> str:
    """JSON-encode `value` and encrypt it; the token is ASCII."""
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return box.encrypt(raw).decode("ascii")


def unseal(box: Fernet, token: str) -> Any:
    """Decrypt and JSON-decode a `seal` token. Raises InvalidToken on a wrong key or a tampered token.

    A non-ASCII token is tampered too: it raises InvalidToken up front rather than a UnicodeEncodeError, which
    would carry the token text into logs."""
    if not token.isascii():
        raise InvalidToken
    return json.loads(box.decrypt(token.encode("ascii")).decode("utf-8"))
