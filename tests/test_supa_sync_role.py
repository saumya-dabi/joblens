"""The sync role can actually read and write (audit SA-4). Marked `supabase`: deselected by default (pyproject addopts).

Every DML here runs as `joblens_sync` through the sync DSN, never the admin/owner DSN (the owner bypasses RLS, which
is how SA-4 went unnoticed). Runs against the migrated `joblens` schema (`joblens supa migrate` first) with rows whose
keys carry a unique `zz-af2-test-<hex>` prefix; they are deleted at the end even when an assertion fails. Skips cleanly
when no sync DSN is configured. Never prints or logs a credential.
"""

from __future__ import annotations

import contextlib
import os
import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest

from joblens.supa import config as supa_config
from joblens.supa.pg import PgRemote

pytestmark = pytest.mark.supabase


def _credentials() -> dict[str, str]:
    creds: dict[str, str] = {}
    env_file = Path.home() / ".hermes" / ".env"
    if env_file.exists():
        for line in env_file.read_text("utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if k.strip() in supa_config.ENV_NAMES:
                    creds[k.strip()] = v.strip().strip('"').strip("'")
    for k in supa_config.ENV_NAMES:
        if os.environ.get(k):
            creds[k] = os.environ[k]
    return creds


@pytest.fixture(scope="module")
def sync_remote() -> Iterator[PgRemote]:
    dsn = supa_config.sync_dsn(_credentials())
    if not dsn:
        pytest.skip("Supabase sync DSN not configured (SUPABASE_DB_URL + SUPABASE_SYNC_PASSWORD)")
    remote = PgRemote(dsn, schema="joblens")
    yield remote
    remote.close()


def test_sync_role_upsert_select_delete_heartbeat(sync_remote: PgRemote):
    uid = f"zz-af2-test-{secrets.token_hex(8)}"
    try:
        with sync_remote.transaction():
            sync_remote.upsert("users", {"uid": uid, "email": None, "display_name": "af2 probe"})
            sync_remote.upsert("identities", {"provider": "test", "subject": uid, "user_uid": uid})
            sync_remote.upsert("profiles", {"uid": f"{uid}-p", "user_uid": uid, "enc": "sealed-probe"})

        # SELECT as the sync role sees the rows (default-deny RLS would return nothing)
        assert uid in sync_remote.all_user_uids()
        bundle = sync_remote.user_bundle_by_identity("test", uid)
        assert bundle is not None
        assert bundle["user"]["uid"] == uid
        assert [p["uid"] for p in bundle["profiles"]] == [f"{uid}-p"]

        # UPDATE through upsert
        sync_remote.upsert("users", {"uid": uid, "display_name": "af2 probe 2"})
        assert sync_remote.user_bundle(uid)["user"]["display_name"] == "af2 probe 2"

        # heartbeat (its own table and policy)
        sync_remote.heartbeat()

        # DELETE cascades
        sync_remote.delete_user(uid)
        assert sync_remote.user_bundle(uid) is None
        assert sync_remote.user_bundle_by_identity("test", uid) is None
    finally:
        with contextlib.suppress(
            Exception
        ):  # best-effort cleanup; the assertion above reports the real failure
            sync_remote.delete_user(uid)


def test_sync_role_cannot_touch_schema_version(sync_remote: PgRemote):
    """Least privilege (audit SA-18): migration bookkeeping is not writable by the app role."""
    import psycopg

    conn = sync_remote._get_conn()
    with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.cursor() as cur:
        cur.execute("INSERT INTO joblens.schema_version (version) VALUES (-1);")
    conn.rollback()
