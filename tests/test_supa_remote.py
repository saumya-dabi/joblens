"""The Remote protocol and its dict-backed FakeRemote (joblens.supa.remote)."""

import sys
from pathlib import Path

import pytest

from joblens.supa import remote
from joblens.supa.remote import FakeRemote, Remote

U1, U2 = "u-1111", "u-2222"


def _seed(r: FakeRemote, uid: str, n: int = 1) -> None:
    r.upsert("users", {"uid": uid, "email": f"{uid}@example.test", "display_name": uid})
    r.upsert("identities", {"provider": "google", "subject": f"g-{uid}", "user_uid": uid})
    r.upsert("identities", {"provider": "github", "subject": f"h-{uid}", "user_uid": uid})
    r.upsert("identity_unlinks", {"provider": "linkedin", "subject": f"l-{uid}", "user_uid": uid})
    r.upsert("profiles", {"uid": f"p-{uid}", "user_uid": uid, "enc": "sealed"})
    for i in range(n):
        r.upsert("saved_jobs", {"uid": f"s-{uid}-{i}", "user_uid": uid, "status": "saved", "enc": "e"})
        r.upsert("user_jobs", {"uid": f"j-{uid}-{i}", "user_uid": uid, "via": "paste", "enc": "e"})
        r.upsert("fit_reports", {"id": f"f-{uid}-{i}", "user_uid": uid, "status": "done", "enc": "e"})


def test_fake_satisfies_protocol():
    assert isinstance(FakeRemote(), Remote)


def test_importing_the_app_and_supa_does_not_import_psycopg():
    """RA5-1: psycopg is imported lazily by the Postgres Remote only, so the live API never loads it.

    Checks the checkout this test file lives in (audit SA-16), never a hard-coded path."""
    import os
    import subprocess

    repo = Path(__file__).resolve().parents[1]
    code = (
        "import joblens.main, joblens.supa, joblens.supa.remote, joblens.supa.config, joblens.supa.crypto, "
        "joblens.supa.restore, joblens.supa.worker, joblens.supa.verify, sys; "
        "print('psycopg' in sys.modules); print(joblens.__file__)"
    )
    env = {**os.environ, "PYTHONPATH": str(repo)}
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=repo, env=env
    )
    loaded, joblens_file = out.stdout.split()
    assert Path(joblens_file).resolve().is_relative_to(repo)
    assert loaded == "False"


def test_upsert_inserts_then_updates_by_key():
    r = FakeRemote()
    r.upsert("users", {"uid": U1, "email": "a@example.test", "display_name": "A"})
    r.upsert("users", {"uid": U1, "email": "b@example.test"})
    assert r.rows("users") == [{"uid": U1, "email": "b@example.test", "display_name": "A"}]


def test_upsert_composite_key_identity():
    r = FakeRemote()
    _seed(r, U1)
    _seed(r, U2)
    r.upsert("identities", {"provider": "google", "subject": f"g-{U1}", "user_uid": U2})
    assert r.user_bundle_by_identity("google", f"g-{U1}")["user"]["uid"] == U2


def test_child_without_parent_user_is_rejected():
    r = FakeRemote()
    with pytest.raises(remote.RemoteError):
        r.upsert("saved_jobs", {"uid": "s1", "user_uid": "nobody", "enc": "e"})
    assert r.rows("saved_jobs") == []


def test_unknown_table_and_missing_key_are_rejected():
    r = FakeRemote()
    with pytest.raises(ValueError):
        r.upsert("sessions", {"id": 1})
    with pytest.raises(ValueError):
        r.upsert("users", {"email": "x@example.test"})
    with pytest.raises(ValueError):
        r.delete("identities", {"provider": "google"})


def test_delete_child_row():
    r = FakeRemote()
    _seed(r, U1, n=2)
    r.delete("saved_jobs", {"uid": f"s-{U1}-0"})
    assert [x["uid"] for x in r.rows("saved_jobs")] == [f"s-{U1}-1"]
    r.delete("saved_jobs", {"uid": "missing"})  # deleting a gone row is a no-op
    r.delete("identities", {"provider": "github", "subject": f"h-{U1}"})
    assert [x["provider"] for x in r.rows("identities")] == ["google"]


@pytest.mark.parametrize("how", ["delete_user", "delete"])
def test_deleting_a_user_cascades_to_every_child_table(how):
    r = FakeRemote()
    _seed(r, U1, n=3)
    _seed(r, U2, n=2)
    if how == "delete_user":
        r.delete_user(U1)
    else:
        r.delete("users", {"uid": U1})
    assert r.all_user_uids() == [U2]
    for table in remote.CHILD_TABLES:
        assert r.rows(table), table
        assert all(row["user_uid"] == U2 for row in r.rows(table)), table
    assert r.user_bundle(U1) is None
    assert r.user_bundle_by_identity("google", f"g-{U1}") is None
    r.delete_user("never-existed")  # no-op


def test_user_bundle_holds_everything_for_one_user():
    r = FakeRemote()
    _seed(r, U1, n=2)
    _seed(r, U2, n=1)
    b = r.user_bundle(U1)
    assert b["user"]["uid"] == U1
    assert sorted(i["provider"] for i in b["identities"]) == ["github", "google"]
    assert [p["uid"] for p in b["profiles"]] == [f"p-{U1}"]
    assert len(b["saved_jobs"]) == len(b["user_jobs"]) == len(b["fit_reports"]) == 2
    assert all(row["user_uid"] == U1 for t in remote.CHILD_TABLES for row in b[t])
    assert r.user_bundle_by_identity("github", f"h-{U1}") == b
    assert r.user_bundle_by_identity("github", "unknown") is None
    assert r.user_bundle("unknown") is None


def test_bundle_is_a_copy():
    r = FakeRemote()
    _seed(r, U1)
    r.user_bundle(U1)["user"]["email"] = "changed"
    r.user_bundle(U1)["saved_jobs"].clear()
    assert r.user_bundle(U1)["user"]["email"] == f"{U1}@example.test"
    assert len(r.user_bundle(U1)["saved_jobs"]) == 1


def test_all_user_uids_sorted():
    r = FakeRemote()
    _seed(r, U2)
    _seed(r, U1)
    assert r.all_user_uids() == [U1, U2]


def test_heartbeat_writes_single_row():
    r = FakeRemote()
    r.heartbeat()
    r.heartbeat()
    rows = r.rows("heartbeat")
    assert len(rows) == 1 and rows[0]["id"] == 1 and rows[0]["at"]


def test_transaction_commits_on_success():
    r = FakeRemote()
    with r.transaction():
        _seed(r, U1)
    assert r.all_user_uids() == [U1]


def test_transaction_rolls_back_on_error():
    r = FakeRemote()
    _seed(r, U1)
    with pytest.raises(RuntimeError), r.transaction():
        r.upsert("users", {"uid": U2, "email": "x@example.test"})
        r.delete_user(U1)
        raise RuntimeError("boom")
    assert r.all_user_uids() == [U1]
    assert len(r.user_bundle(U1)["saved_jobs"]) == 1


def test_injected_failure_raises_and_rolls_back():
    r = FakeRemote()
    _seed(r, U1)
    r.fail_with = remote.RemoteError("supabase unreachable")
    with pytest.raises(remote.RemoteError), r.transaction():
        r.delete_user(U1)
    with pytest.raises(remote.RemoteError):
        r.heartbeat()
    r.fail_with = None
    assert r.all_user_uids() == [U1]


# --- audit SA-5: FakeRemote enforces the NOT NULL columns of supa/schema/0001_init.sql, like Postgres ---


def test_fake_rejects_explicit_null_in_not_null_column():
    """An explicit NULL is a NotNullViolation even when the column has a DEFAULT (the default only fills omissions)."""
    r = FakeRemote()
    with pytest.raises(remote.RemoteError, match="users upsert: NotNullViolation"):
        r.upsert("users", {"uid": U1, "email": None, "last_seen_at": None})
    assert r.rows("users") == []


def test_fake_applies_defaults_for_omitted_not_null_columns():
    r = FakeRemote()
    r.upsert("users", {"uid": U1, "email": None})  # created_at / last_seen_at omitted: their DEFAULT applies
    assert r.rows("users")[0]["uid"] == U1


def test_fake_rejects_new_row_missing_not_null_column_without_default():
    r = FakeRemote()
    r.upsert("users", {"uid": U1})
    with pytest.raises(remote.RemoteError, match="profiles upsert: NotNullViolation"):
        r.upsert("profiles", {"uid": "p-1", "user_uid": U1})  # enc NOT NULL, no default
    # an update of an existing row may omit it (Postgres keeps the stored value)
    r.upsert("profiles", {"uid": "p-1", "user_uid": U1, "enc": "e"})
    r.upsert("profiles", {"uid": "p-1", "llm_status": "done"})
    assert r.rows("profiles")[0]["enc"] == "e"


def test_fake_not_null_columns_come_from_0001():
    cols = remote.NOT_NULL_COLUMNS
    assert cols["users"] == {"created_at": True, "last_seen_at": True, "updated_at": True}
    assert cols["profiles"]["enc"] is False and cols["profiles"]["user_uid"] is False
    assert "finished_at" not in cols["fit_reports"]
    assert cols["heartbeat"] == {"at": True}
