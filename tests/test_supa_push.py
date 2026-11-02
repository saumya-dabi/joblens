"""Unit tests for Supabase sync push runner (Plan A Task A7)."""

from __future__ import annotations

import sqlite3

import pytest
from cryptography.fernet import Fernet

from joblens.db import connect, migrate
from joblens.supa import crypto
from joblens.supa.push import push_once
from joblens.supa.remote import FakeRemote, RemoteError


@pytest.fixture
def box() -> Fernet:
    return Fernet(Fernet.generate_key())


@pytest.fixture
def local_conn() -> sqlite3.Connection:
    conn = connect(":memory:")
    migrate(conn)
    return conn


@pytest.fixture
def remote() -> FakeRemote:
    return FakeRemote()


def test_create_update_delete(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    cur = local_conn.cursor()
    # 1. Create user
    cur.execute("INSERT INTO users (email, display_name) VALUES ('alice@example.test', 'Alice');")
    local_conn.commit()
    user_uid = cur.execute("SELECT uid FROM users WHERE email = 'alice@example.test';").fetchone()[0]

    res = push_once(local_conn, remote, box)
    assert res["pushed"] == 1
    assert res["deleted"] == 0
    assert res["pending"] == 0
    assert remote.tables["users"][(user_uid,)]["email"] == "alice@example.test"
    assert remote.tables["users"][(user_uid,)]["display_name"] == "Alice"

    # 2. Update user
    cur.execute("UPDATE users SET display_name = 'Alice Smith' WHERE uid = ?;", (user_uid,))
    local_conn.commit()

    res = push_once(local_conn, remote, box)
    assert res["pushed"] == 1
    assert res["deleted"] == 0
    assert res["pending"] == 0
    assert remote.tables["users"][(user_uid,)]["display_name"] == "Alice Smith"

    # 3. Delete user
    cur.execute("DELETE FROM users WHERE uid = ?;", (user_uid,))
    local_conn.commit()

    res = push_once(local_conn, remote, box)
    assert res["pushed"] == 0
    assert res["deleted"] == 1
    assert res["pending"] == 0
    assert (user_uid,) not in remote.tables["users"]


def test_coalesces_repeated_updates(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('bob@example.test', 'Bob');")
    local_conn.commit()
    user_uid = cur.execute("SELECT uid FROM users WHERE email = 'bob@example.test';").fetchone()[0]

    # Multiple updates in same batch
    for name in ["Bob 1", "Bob 2", "Bob Final"]:
        cur.execute("UPDATE users SET display_name = ? WHERE uid = ?;", (name, user_uid))
    local_conn.commit()

    cur.execute("SELECT count(*) FROM sync_outbox;")
    assert cur.fetchone()[0] >= 4  # 1 insert + 3 updates

    res = push_once(local_conn, remote, box)
    # Coalesced down to 1 upsert
    assert res["pushed"] == 1
    assert res["pending"] == 0
    assert remote.tables["users"][(user_uid,)]["display_name"] == "Bob Final"


def test_delete_after_update_does_not_resurrect(
    local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet
):
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('charlie@example.test', 'Charlie');")
    local_conn.commit()
    user_uid = cur.execute("SELECT uid FROM users WHERE email = 'charlie@example.test';").fetchone()[0]

    # Push user first
    push_once(local_conn, remote, box)
    assert (user_uid,) in remote.tables["users"]

    # In single batch: update, then delete
    cur.execute("UPDATE users SET display_name = 'Charlie Updated' WHERE uid = ?;", (user_uid,))
    cur.execute("DELETE FROM users WHERE uid = ?;", (user_uid,))
    local_conn.commit()

    res = push_once(local_conn, remote, box)
    assert res["deleted"] == 1
    assert (user_uid,) not in remote.tables["users"]


def test_user_delete_removes_everything_remote(
    local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet
):
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('dave@example.test', 'Dave');")
    user_id = cur.lastrowid

    cur.execute(
        "INSERT INTO identities (provider, subject, user_id) VALUES ('google', 'sub-dave', ?);", (user_id,)
    )
    cur.execute(
        "INSERT INTO profiles (user_id, resume_sha256, profile_json, parser) VALUES (?, 'sha-dave', '{}', 'rules');",
        (user_id,),
    )
    local_conn.commit()

    # Push all rows
    res = push_once(local_conn, remote, box)
    assert res["pushed"] == 3
    assert len(remote.tables["users"]) == 1
    assert len(remote.tables["identities"]) == 1
    assert len(remote.tables["profiles"]) == 1

    # Now delete user in SQLite
    cur.execute("DELETE FROM users WHERE id = ?;", (user_id,))
    local_conn.commit()

    push_once(local_conn, remote, box)
    assert len(remote.tables["users"]) == 0
    assert len(remote.tables["identities"]) == 0
    assert len(remote.tables["profiles"]) == 0


def test_remote_error_keeps_outbox(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('eve@example.test', 'Eve');")
    local_conn.commit()

    remote.fail_with = RemoteError("database connection lost")

    with pytest.raises(RemoteError):
        push_once(local_conn, remote, box)

    # Outbox rows must NOT be deleted
    cur.execute("SELECT count(*) FROM sync_outbox;")
    assert cur.fetchone()[0] == 1


def test_rows_added_during_push_stay_queued(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    cur = local_conn.cursor()
    # Batch limit 1 to simulate partial drain while new rows are added
    cur.execute("INSERT INTO users (email, display_name) VALUES ('frank@example.test', 'Frank');")
    cur.execute("INSERT INTO users (email, display_name) VALUES ('grace@example.test', 'Grace');")
    local_conn.commit()

    res = push_once(local_conn, remote, box, batch=1)
    assert res["pushed"] == 1
    assert res["pending"] == 1

    # Second row remains queued
    cur.execute("SELECT tbl, op FROM sync_outbox;")
    assert [(r[0], r[1]) for r in cur.fetchall()] == [("users", "upsert")]


def test_sealed_fields_not_plaintext(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('heidi@example.test', 'Heidi');")
    user_id = cur.lastrowid

    secret_profile = '{"skills": ["secret_quantum_ai", "top_secret_patent"]}'
    cur.execute(
        """
        INSERT INTO profiles (user_id, resume_sha256, profile_json, parser, resume_text)
        VALUES (?, 'sha-heidi', ?, 'rules', 'Secret resume text content');
        """,
        (user_id, secret_profile),
    )
    local_conn.commit()

    push_once(local_conn, remote, box)

    remote_profile = next(iter(remote.tables["profiles"].values()))
    enc_payload = remote_profile["enc"]
    assert "secret_quantum_ai" not in enc_payload
    assert "Secret resume text" not in enc_payload

    # Decrypt with crypto box verifies round-trip
    decrypted = crypto.unseal(box, enc_payload)
    assert "secret_quantum_ai" in decrypted["profile_json"]
    assert decrypted["resume_text"] == "Secret resume text content"


def test_large_unicode_text_round_trips(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('ivan@example.test', 'Ivan');")
    user_id = cur.lastrowid

    # 20,000-char JD with Devanagari and emoji
    chunk = "वरिष्ठ सॉफ्टवेयर इंजीनियर (Senior Software Engineer) 🚀 💻 High throughput microservices and distributed databases. "
    large_jd = (chunk * (20000 // len(chunk) + 1))[:20000]
    assert len(large_jd) == 20000
    assert "वरिष्ठ" in large_jd
    assert "🚀" in large_jd

    cur.execute(
        """
        INSERT INTO fit_reports (id, user_id, resume_source, jd_text, status, title, company)
        VALUES ('fit-ivan-1', ?, 'sample', ?, 'done', 'Devanagari Lead', 'Mascot Corp');
        """,
        (user_id, large_jd),
    )
    local_conn.commit()

    push_once(local_conn, remote, box)

    remote_rep = remote.tables["fit_reports"][("fit-ivan-1",)]
    assert remote_rep["status"] == "done"

    decrypted = crypto.unseal(box, remote_rep["enc"])
    assert decrypted["jd_text"] == large_jd
    assert len(decrypted["jd_text"]) == 20000
    assert "वरिष्ठ" in decrypted["jd_text"]
    assert "🚀" in decrypted["jd_text"]


def test_pre_0013_user_with_null_last_seen_at_pushes(
    local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet
):
    """Audit SA-5: users created before 0013 (or never touched since) have last_seen_at NULL locally, and the remote
    column is NOT NULL. The snapshot sends COALESCE(last_seen_at, created_at)."""
    cur = local_conn.cursor()
    cur.execute(
        "INSERT INTO users (email, display_name, created_at) VALUES ('old@example.test', 'Old', '2025-01-02T03:04:05Z');"
    )
    local_conn.commit()
    uid, seen = cur.execute(
        "SELECT uid, last_seen_at FROM users WHERE email = 'old@example.test';"
    ).fetchone()
    assert seen is None

    res = push_once(local_conn, remote, box)
    assert res["pending"] == 0
    assert remote.tables["users"][(uid,)]["last_seen_at"] == "2025-01-02T03:04:05Z"


# --- audit SA-6: one bad row never blocks the outbox ---


class PoisonRemote(FakeRemote):
    """A reachable remote that rejects one users row (as a CHECK / data error would), every time."""

    def __init__(self, poison_uid: str) -> None:
        super().__init__()
        self.poison_uid = poison_uid

    def upsert(self, table: str, row: dict) -> None:
        if table == "users" and row.get("uid") == self.poison_uid:
            raise RemoteError("users upsert: CheckViolation")
        super().upsert(table, row)


def _add_users(conn: sqlite3.Connection, n: int) -> list[str]:
    uids = []
    for i in range(n):
        cur = conn.execute(
            "INSERT INTO users (email, display_name) VALUES (?, ?);", (f"u{i}@example.test", f"U{i}")
        )
        uids.append(conn.execute("SELECT uid FROM users WHERE id = ?;", (cur.lastrowid,)).fetchone()[0])
    return uids


def test_poison_row_is_retried_then_dead_lettered(local_conn: sqlite3.Connection, box: Fernet):
    from joblens.config import Settings
    from joblens.health import HealthProbe
    from joblens.supa.push import DEAD_AFTER

    assert DEAD_AFTER == 5
    poison, *good = _add_users(local_conn, 4)
    remote = PoisonRemote(poison)

    res = push_once(local_conn, remote, box)
    # the 3 good rows land although the batch failed; the poison row stays queued with one attempt
    assert sorted(k[0] for k in remote.tables["users"]) == sorted(good)
    assert (res["pushed"], res["failed"], res["dead"], res["pending"]) == (3, 1, 0, 1)
    assert [tuple(r) for r in local_conn.execute("SELECT tbl, key FROM sync_outbox;")] == [("users", poison)]

    for attempt in range(2, 6):
        res = push_once(local_conn, remote, box)
        assert res["failed"] == 1
        assert res["dead"] == (1 if attempt == 5 else 0)
        assert res["pending"] == (0 if attempt == 5 else 1)

    dead = local_conn.execute(
        "SELECT tbl, key, op, attempts, last_error, dead_at, queued_at FROM sync_dead;"
    ).fetchall()
    assert len(dead) == 1
    tbl, key, op, attempts, last_error, dead_at, queued_at = dead[0]
    assert (tbl, key, op, attempts, last_error) == ("users", poison, "upsert", 5, "RemoteError")
    assert dead_at and queued_at
    assert local_conn.execute("SELECT count(*) FROM sync_outbox;").fetchone()[0] == 0

    settings = Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app/", JOBLENS_DB_PATH=":memory:")
    probe = HealthProbe(":memory:", shared=local_conn, settings=settings)
    assert probe.check().supa["dead"] == 1


def test_outage_never_counts_toward_dead_letter(
    local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet
):
    """An unreachable remote fails every row: that is an outage, not 5 poison rows. Nothing is dead-lettered."""
    _add_users(local_conn, 2)
    remote.fail_with = RemoteError("connect failed: OperationalError")
    for _ in range(7):
        with pytest.raises(RemoteError):
            push_once(local_conn, remote, box)
    assert local_conn.execute("SELECT count(*) FROM sync_outbox;").fetchone()[0] == 2
    assert local_conn.execute("SELECT count(*) FROM sync_dead;").fetchone()[0] == 0
    remote.fail_with = None
    assert push_once(local_conn, remote, box)["pushed"] == 2


class DarkRemote(FakeRemote):
    """Black-holed network: every connect fails. With PgRemote each call waits out the 10 s connect_timeout, so the
    number of calls is the time a push takes to give up."""

    def __init__(self) -> None:
        super().__init__()
        self.connects = 0

    def transaction(self):  # type: ignore[override]
        self.connects += 1
        raise RemoteError("connect failed: OperationalError")

    def heartbeat(self) -> None:
        self.connects += 1
        raise RemoteError("connect failed: OperationalError")


def test_outage_probes_once_and_never_retries_each_op(local_conn: sqlite3.Connection, box: Fernet):
    """Review AF2 Important 1: a failed batch probes reachability BEFORE the per-op fallback. A 50-op batch during
    an outage costs 2 connects (batch + probe), not 52, and counts no row attempt."""
    _add_users(local_conn, 50)
    remote = DarkRemote()
    with pytest.raises(RemoteError):
        push_once(local_conn, remote, box)
    assert remote.connects == 2
    assert local_conn.execute("SELECT count(*) FROM sync_attempts;").fetchone()[0] == 0
    assert local_conn.execute("SELECT count(*) FROM sync_outbox;").fetchone()[0] == 50


class LinkDropRemote(PoisonRemote):
    """Reachable at first (and rejects the poison row); the link drops after `ok_txns` transactions."""

    def __init__(self, poison_uid: str, ok_txns: int) -> None:
        super().__init__(poison_uid)
        self.txns = 0
        self.ok_txns = ok_txns

    def transaction(self):  # type: ignore[override]
        self.txns += 1
        if self.txns > self.ok_txns:
            self.fail_with = RemoteError("connect failed: OperationalError")
        return super().transaction()


def test_link_drop_during_fallback_stops_and_counts_nothing(local_conn: sqlite3.Connection, box: Fernet):
    """Review AF2 Important 1: the link drops after one per-op commit. The fallback stops at the first
    connection-type failure, keeps the committed op, counts no attempt for the rest and raises (worker backs off)."""
    *good, poison = _add_users(local_conn, 4)
    remote = LinkDropRemote(poison, ok_txns=2)  # txn 1 = batch (fails on poison), txn 2 = good[0] commits
    with pytest.raises(RemoteError, match="connect failed"):
        push_once(local_conn, remote, box)
    assert remote.txns == 3  # stopped at the first connection failure: good[2] and poison were never tried
    assert [k[0] for k in remote.tables["users"]] == [good[0]]
    assert sorted(r[0] for r in local_conn.execute("SELECT key FROM sync_outbox;")) == sorted(
        [*good[1:], poison]
    )
    assert local_conn.execute("SELECT count(*) FROM sync_attempts;").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("exc", "connection"),
    [
        (RemoteError("connect failed: OperationalError"), True),
        (RemoteError("transaction failed: OperationalError"), True),
        (RemoteError("users upsert: OperationalError"), True),  # connection dropped mid-statement
        (RemoteError("users upsert: InterfaceError"), True),
        (RemoteError("users delete: AdminShutdown"), True),
        (ConnectionResetError(), True),
        (TimeoutError(), True),
        (RemoteError("users upsert: CheckViolation"), False),
        (RemoteError("users upsert: UndefinedColumn"), False),
        (RemoteError("users upsert: QueryCanceled"), False),  # statement timeout: the row itself is too slow
        (RemoteError("identity_unlinks: user_uid has no row in users"), False),
        (ValueError("users: missing key column(s) uid"), False),
    ],
)
def test_connection_error_classification(exc: Exception, connection: bool):
    from joblens.supa.push import is_connection_error

    assert is_connection_error(exc) is connection


def test_dead_delete_is_requeued_not_lost(local_conn: sqlite3.Connection, box: Fernet):
    """Review AF2 Important 2: a dead-lettered delete has no local row, so `backfill` cannot bring it back.
    `requeue_dead` moves dead rows (deletes included) back to the outbox; the delete then reaches the remote."""
    from joblens.supa.verify import backfill, requeue_dead

    class NoDeleteRemote(FakeRemote):
        broken = True

        def delete(self, table: str, key: dict) -> None:
            if self.broken and table == "users":
                raise RemoteError("users delete: InsufficientPrivilege")
            super().delete(table, key)

    (uid,) = _add_users(local_conn, 1)
    remote = NoDeleteRemote()
    push_once(local_conn, remote, box)
    assert (uid,) in remote.tables["users"]
    local_conn.execute("DELETE FROM users WHERE uid = ?;", (uid,))
    for _ in range(5):
        push_once(local_conn, remote, box)
    assert [tuple(r) for r in local_conn.execute("SELECT tbl, key, op FROM sync_dead;")] == [
        ("users", uid, "delete")
    ]
    assert (
        backfill(local_conn) == 0
    )  # nothing local to re-enqueue: backfill is not the recovery path for deletes

    assert requeue_dead(local_conn) == 1
    assert local_conn.execute("SELECT count(*) FROM sync_dead;").fetchone()[0] == 0
    # requeued as an upsert (AF3 item 7): the users row is gone locally, so the push still deletes it remotely
    assert [tuple(r) for r in local_conn.execute("SELECT tbl, key, op FROM sync_outbox;")] == [
        ("users", uid, "upsert")
    ]
    assert (
        local_conn.execute("SELECT count(*) FROM sync_attempts;").fetchone()[0] == 0
    )  # fresh attempt budget
    remote.broken = False
    res = push_once(local_conn, remote, box)
    assert (res["deleted"], res["pending"]) == (1, 0)
    assert (uid,) not in remote.tables["users"]


def test_row_that_recovers_leaves_no_attempt_counter(local_conn: sqlite3.Connection, box: Fernet):
    """A row that failed some attempts and then pushes leaves no attempt bookkeeping behind."""
    poison, *_ = _add_users(local_conn, 2)
    remote = PoisonRemote(poison)
    push_once(local_conn, remote, box)
    push_once(local_conn, remote, box)
    remote.poison_uid = "nobody"
    res = push_once(local_conn, remote, box)
    assert (res["pushed"], res["failed"], res["pending"]) == (1, 0, 0)
    assert local_conn.execute("SELECT count(*) FROM sync_attempts;").fetchone()[0] == 0
    assert local_conn.execute("SELECT count(*) FROM sync_dead;").fetchone()[0] == 0


def test_probe_f_child_queued_before_its_user_pushes_first_time(
    local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet
):
    """Audit Probe F: an identity_unlinks op queued ahead of its user's users op (batch=1) used to fail on every
    attempt (FK: user_uid has no row in users). The parent user is now upserted in the same remote transaction."""
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('f@example.test', 'F');")
    user_id = cur.lastrowid
    uid = cur.execute("SELECT uid FROM users WHERE id = ?;", (user_id,)).fetchone()[0]
    cur.execute(
        "INSERT INTO identity_unlinks (provider, subject, user_id) VALUES ('github', 'gh-f', ?);",
        (user_id,),
    )
    cur.execute("DELETE FROM sync_outbox;")
    cur.execute(
        "INSERT INTO sync_outbox (tbl, key, op) VALUES ('identity_unlinks', 'github|gh-f', 'upsert');"
    )
    cur.execute("INSERT INTO sync_outbox (tbl, key, op) VALUES ('users', ?, 'upsert');", (uid,))

    res = push_once(local_conn, remote, box, batch=1)
    assert res["failed"] == 0
    assert ("github", "gh-f") in remote.tables["identity_unlinks"]
    assert (uid,) in remote.tables["users"]
    assert local_conn.execute("SELECT count(*) FROM sync_attempts;").fetchone()[0] == 0
    res = push_once(local_conn, remote, box, batch=1)
    assert (res["failed"], res["pending"]) == (0, 0)


def test_every_child_table_upserts_its_missing_parent(
    local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet
):
    """Same for profiles / saved_jobs / user_jobs / fit_reports / identities: only the child op is queued."""
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email) VALUES ('kids@example.test');")
    user_id = cur.lastrowid
    uid = cur.execute("SELECT uid FROM users WHERE id = ?;", (user_id,)).fetchone()[0]
    cur.execute(
        "INSERT INTO identities (provider, subject, user_id) VALUES ('google', 'g-kids', ?);", (user_id,)
    )
    cur.execute(
        "INSERT INTO profiles (user_id, resume_sha256, profile_json, parser) VALUES (?, 'sha', '{}', 'rules');",
        (user_id,),
    )
    cur.execute("INSERT INTO jobs (fingerprint, title, company_name) VALUES ('fp-k', 'T', 'C');")
    job_id = cur.lastrowid
    cur.execute("INSERT INTO saved_jobs (user_id, job_id) VALUES (?, ?);", (user_id, job_id))
    cur.execute("INSERT INTO user_jobs (user_id, job_id, via) VALUES (?, ?, 'paste');", (user_id, job_id))
    cur.execute(
        "INSERT INTO fit_reports (id, user_id, resume_source, jd_text, status) VALUES ('fr-k', ?, 'sample', 'jd', 'done');",
        (user_id,),
    )
    cur.execute("DELETE FROM sync_outbox WHERE tbl = 'users';")
    res = push_once(local_conn, remote, box, batch=1)  # one child op, no users op anywhere ahead of it
    assert res["failed"] == 0 and (uid,) in remote.tables["users"]
    while res["pending"]:
        res = push_once(local_conn, remote, box, batch=1)
        assert res["failed"] == 0
    for table in ("identities", "profiles", "saved_jobs", "user_jobs", "fit_reports"):
        assert len(remote.tables[table]) == 1, table


# --- AF3 / audit SA-9: an identity that moves between users inside one batch is not lost ---


def _two_users(conn: sqlite3.Connection) -> tuple[int, int, str, str]:
    from joblens.auth import store
    from joblens.auth.providers import Identity

    u, _ = store.find_or_create_user(conn, Identity("google", "g-U", None, False, "U"))
    store.link_identity(conn, u, Identity("github", "h-X", None, False, None))
    v, _ = store.find_or_create_user(conn, Identity("google", "g-V", None, False, "V"))
    conn.commit()
    uid_u = conn.execute("SELECT uid FROM users WHERE id = ?;", (u,)).fetchone()[0]
    uid_v = conn.execute("SELECT uid FROM users WHERE id = ?;", (v,)).fetchone()[0]
    return u, v, uid_u, uid_v


def test_identity_moved_between_users_in_one_batch_lands_on_the_new_user(
    local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet
):
    """Audit Probe I: X is unlinked from U and linked to V before the worker pushes. The batch holds X delete + X
    upsert; the delete is applied first, so the conflict check sees no X and the remote ends X -> V."""
    from joblens.auth import store
    from joblens.auth.providers import Identity

    u, v, uid_u, uid_v = _two_users(local_conn)
    push_once(local_conn, remote, box)
    assert remote.tables["identities"][("github", "h-X")]["user_uid"] == uid_u

    store.unlink_identity(local_conn, u, "github")
    store.link_identity(local_conn, v, Identity("github", "h-X", None, False, None))
    res = push_once(local_conn, remote, box)
    assert res["pending"] == 0
    assert remote.tables["identities"][("github", "h-X")]["user_uid"] == uid_v
    assert local_conn.execute("SELECT count(*) FROM sync_conflicts;").fetchone()[0] == 0


def test_identity_conflict_is_recorded_durably(
    local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet
):
    """A real conflict (the remote binds X to another user and no delete is queued) is kept in sync_conflicts for the
    operator, not only logged; the op leaves the outbox as before."""
    _u, _v, uid_u, uid_v = _two_users(local_conn)
    remote.upsert("users", {"uid": "u_remote_other", "created_at": "2026-11-01T00:00:00Z"})
    remote.upsert("identities", {"provider": "github", "subject": "h-X", "user_uid": "u_remote_other"})
    res = push_once(local_conn, remote, box)
    assert res["pending"] == 0
    assert remote.tables["identities"][("github", "h-X")]["user_uid"] == "u_remote_other"
    rows = local_conn.execute(
        "SELECT tbl, key, local_user_uid, remote_user_uid FROM sync_conflicts;"
    ).fetchall()
    assert [tuple(r) for r in rows] == [("identities", "github|h-X", uid_u, "u_remote_other")]
    del uid_v


def test_identity_conflict_counts_in_healthz(tmp_path, box: Fernet):
    from joblens.config import Settings
    from joblens.health import HealthProbe

    settings = Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app/", JOBLENS_DB_PATH=tmp_path / "h.db")
    conn = connect(settings.db_path)
    migrate(conn)
    conn.execute(
        "INSERT INTO sync_conflicts (tbl, key, local_user_uid, remote_user_uid) VALUES ('identities', 'g|s', 'a', 'b');"
    )
    conn.commit()
    conn.close()
    probe = HealthProbe(settings.db_path, settings=settings)
    try:
        assert probe.check().supa["conflicts"] == 1
    finally:
        probe.close()
