"""Supabase key canary (Plan A fix batch AF3, audit SA-3).

A wrong or rotated JOBLENS_SECRET_KEY must never write: a restore under it would insert placeholders and the worker
would re-seal them over the real ciphertext. So Supabase keeps one sealed canary (`key_canary`, id 1, schema migration
0003): CANARY_VALUE sealed with the Supabase box. It is written once, when absent, by `joblens supa migrate` and by the
first worker start / push-once, and never overwritten (the sync role may only SELECT and INSERT it).

`check_key` opens it with the current box:
- "ok": it opens and holds CANARY_VALUE;
- "absent": no canary yet (read-only callers: restore, verify; they still abort on any row that does not open);
- "written": absent and `write_if_absent` (migrate, worker, push-once) wrote it, then read it back;
- raises KeyMismatch when it does not open (or holds anything else). Callers refuse: exit 2 / `restore_skipped
  reason=key`.

Never log the canary token or CANARY_VALUE; a mismatch says only that the key does not match.
"""

from __future__ import annotations

from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from joblens.supa import crypto

CANARY_VALUE = "joblens-supabase-key-canary-v1"


class KeyMismatch(Exception):
    """JOBLENS_SECRET_KEY does not open the data in Supabase (wrong or rotated key). Carries no key material."""


def _opens(box: Fernet, token: str) -> bool:
    try:
        return crypto.unseal(box, token) == CANARY_VALUE
    except (InvalidToken, ValueError):  # ValueError: not JSON after a (very unlikely) decrypt
        return False


def check_key(remote: Any, box: Fernet, *, write_if_absent: bool = False) -> str:
    """ "ok" | "absent" | "written"; raises KeyMismatch when the remote canary does not open with `box`.

    Remote errors (unreachable, table missing) propagate: they are not a mismatch."""
    token = remote.get_key_canary()
    if token is None:
        if not write_if_absent:
            return "absent"
        remote.put_key_canary(crypto.seal(box, CANARY_VALUE))
        token = remote.get_key_canary()  # another writer may have won the race: check what is really there
        if token is not None and _opens(box, token):
            return "written"
        raise KeyMismatch("JOBLENS_SECRET_KEY does not match the Supabase key canary")
    if not _opens(box, token):
        raise KeyMismatch("JOBLENS_SECRET_KEY does not match the Supabase key canary")
    return "ok"
