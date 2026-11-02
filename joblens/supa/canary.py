"""Supabase key canary (Plan A fix batch AF3, audit SA-3; fix round 1).

A wrong or rotated JOBLENS_SECRET_KEY must never write: a restore under it would insert placeholders and the worker
would re-seal them over the real ciphertext. So Supabase keeps one sealed canary (`key_canary`, id 1, schema migration
0003): CANARY_VALUE sealed with the Supabase box. It is never overwritten (the sync role may only SELECT and INSERT it).

Who writes it: ONLY `joblens supa migrate` (the admin path), through `seal_canary`, and only when a sample of the
sealed rows already in Supabase opens with this key. The worker and `push-once` never create it: with no canary they
refuse (a host with the wrong key must not define the key for everyone, review AF3 Important 1).

`check_key` (read-only) opens it with the current box:
- "ok": it opens and holds CANARY_VALUE;
- "absent": no canary yet (restore and verify carry on and still abort on any row that does not open; the worker and
  push-once refuse with NO_CANARY);
- raises KeyMismatch when it does not open (or holds anything else). Callers refuse: exit 2 / `restore_skipped
  reason=key`.

Never log the canary token or CANARY_VALUE; a mismatch says only that the key does not match.
"""

from __future__ import annotations

from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from joblens.supa import crypto

CANARY_VALUE = "joblens-supabase-key-canary-v1"
SEALED_TABLES = (
    "profiles",
    "saved_jobs",
    "user_jobs",
    "fit_reports",
)  # the remote tables with a sealed `enc`
SAMPLE_PER_TABLE = 5
NO_CANARY = "no Supabase key canary: run joblens supa migrate with the production key first"


class KeyMismatch(Exception):
    """JOBLENS_SECRET_KEY does not open the data in Supabase (wrong or rotated key). Carries no key material.

    A multi-bundle restore (`restore --all`, `--email`) sets how many bundles it restored before the mismatch."""

    restored_bundles: int = 0
    total_bundles: int = 0


def _opens(box: Fernet, token: str) -> bool:
    try:
        return crypto.unseal(box, token) == CANARY_VALUE
    except (InvalidToken, ValueError):  # ValueError: not JSON after a (very unlikely) decrypt
        return False


def _row_opens(box: Fernet, token: str) -> bool:
    try:
        crypto.unseal(box, token)
    except (InvalidToken, ValueError):
        return False
    return True


def check_key(remote: Any, box: Fernet) -> str:
    """ "ok" | "absent"; raises KeyMismatch when the remote canary does not open with `box`. Never writes.

    Remote errors (unreachable, table missing) propagate: they are not a mismatch."""
    token = remote.get_key_canary()
    if token is None:
        return "absent"
    if not _opens(box, token):
        raise KeyMismatch("JOBLENS_SECRET_KEY does not match the Supabase key canary")
    return "ok"


def seal_canary(remote: Any, box: Fernet, *, sample: int = SAMPLE_PER_TABLE) -> str:
    """The admin path (`joblens supa migrate`) only.

    "ok" when the canary is there and opens; "written" when it was absent and every sampled sealed row already in
    Supabase (`sample` per table in SEALED_TABLES) opens with `box`. Raises KeyMismatch, writing nothing, when the
    canary does not open or a sampled row does not."""
    if check_key(remote, box) == "ok":
        return "ok"
    for table in SEALED_TABLES:
        for token in remote.sample_sealed(table, sample):
            if not _row_opens(box, token):
                raise KeyMismatch("existing sealed rows in Supabase do not open with JOBLENS_SECRET_KEY")
    remote.put_key_canary(crypto.seal(box, CANARY_VALUE))
    token = remote.get_key_canary()  # another writer may have won the race: check what is really there
    if token is not None and _opens(box, token):
        return "written"
    raise KeyMismatch("JOBLENS_SECRET_KEY does not match the Supabase key canary")
