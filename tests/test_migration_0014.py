"""Migration 0014 (Plan A, task A4 fix, ruling RA4-I1): identity_unlinks, the tombstones that keep an unlinked
sign-in method unlinked (a later sign-in with it is refused instead of email-linking back to the same user).

Fictional data only. A DB "at version 13" is built by the real runner with the newer migrations hidden, then seeded,
then migrated the way the live DB is at the next API restart.
"""

import sqlite3

import pytest

from joblens import db
from joblens.db import connect, migrate


def _migrate_to(conn: sqlite3.Connection, version: int, monkeypatch) -> None:
    every = db.available_migrations()
    with monkeypatch.context() as m:
        m.setattr(db, "available_migrations", lambda: [mig for mig in every if mig[0] <= version])
        migrate(conn)
    assert db.current_version(conn) == version


@pytest.fixture
def v13(tmp_path, monkeypatch):
    """Version 13 with 2 users, 3 identities and a session."""
    conn = connect(tmp_path / "v13.db")
    _migrate_to(conn, 13, monkeypatch)
    for email in ("ana@example.test", "ben@example.test"):
        conn.execute("INSERT INTO users(email, display_name) VALUES (?, 'Fictional Person')", (email,))
    conn.execute(
        "INSERT INTO identities(provider, subject, user_id) VALUES ('google', 'g-1', 1), ('github', 'gh-1', 1),"
        " ('linkedin', 'li-2', 2)"
    )
    conn.execute("INSERT INTO sessions(id, user_id, expires_at) VALUES ('ana', 1, '2999-01-01T00:00:00Z')")
    yield conn
    conn.close()


def test_fresh_db_has_identity_unlinks(tmp_path):
    conn = connect(tmp_path / "fresh.db")
    migrate(conn)
    cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(identity_unlinks)")}
    assert set(cols) == {"provider", "subject", "user_id", "unlinked_at"}
    assert all(cols[c]["notnull"] == 1 for c in cols)
    assert {c: cols[c]["pk"] for c in cols} == {"provider": 1, "subject": 2, "user_id": 0, "unlinked_at": 0}
    fks = [
        (r["from"], r["table"], r["to"], r["on_delete"])
        for r in conn.execute("PRAGMA foreign_key_list(identity_unlinks)")
    ]
    assert fks == [("user_id", "users", "id", "CASCADE")]
    conn.close()


def test_migration_keeps_identities_and_starts_empty(v13):
    migrate(v13)
    assert db.current_version(v13) >= 14
    assert v13.execute("SELECT COUNT(*) FROM identity_unlinks").fetchone()[0] == 0
    assert sorted(tuple(r) for r in v13.execute("SELECT provider, subject, user_id FROM identities")) == [
        ("github", "gh-1", 1),
        ("google", "g-1", 1),
        ("linkedin", "li-2", 2),
    ]
    assert v13.execute("SELECT COUNT(*) FROM users WHERE id > 0").fetchone()[0] == 2


def test_tombstone_is_one_per_identity_and_goes_with_its_user(v13):
    migrate(v13)
    v13.execute(
        "INSERT INTO identity_unlinks(provider, subject, user_id, unlinked_at) VALUES ('google', 'g-9', 1, 'x')"
    )
    with pytest.raises(sqlite3.IntegrityError):  # PRIMARY KEY (provider, subject)
        v13.execute(
            "INSERT INTO identity_unlinks(provider, subject, user_id, unlinked_at) VALUES ('google', 'g-9', 2, 'y')"
        )
    with pytest.raises(sqlite3.IntegrityError):  # the user must exist
        v13.execute(
            "INSERT INTO identity_unlinks(provider, subject, user_id, unlinked_at) VALUES ('github', 'gh-9', 99, 'z')"
        )
    v13.execute(
        "INSERT INTO identity_unlinks(provider, subject, user_id, unlinked_at) VALUES ('github', 'gh-8', 2, 'z')"
    )
    v13.execute("DELETE FROM users WHERE id = 1")
    assert [tuple(r) for r in v13.execute("SELECT provider, subject, user_id FROM identity_unlinks")] == [
        ("github", "gh-8", 2)
    ]
