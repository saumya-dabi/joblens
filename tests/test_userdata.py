from joblens.db import connect, migrate
from joblens.ops import userdata

TS = "2026-12-01T00:00:00Z"


def _job(conn, jid, owner=None):
    conn.execute(
        "INSERT INTO jobs (id, fingerprint, title, company_name, first_seen_at, last_seen_at, owner_user_id)"
        " VALUES (?, ?, 'Fictional Analyst', 'Fictional Co', ?, ?, ?)",
        (jid, f"fp{jid}", TS, TS, owner),
    )


def _server(path):
    conn = connect(path)
    migrate(conn)
    conn.execute("INSERT INTO users (id, email) VALUES (1, 'person@example.test')")
    conn.execute(
        "INSERT INTO sessions (id, user_id, created_at, expires_at) VALUES ('s1', 1, ?, ?)", (TS, TS)
    )
    _job(conn, 10)  # public, saved by the user
    _job(conn, 11)  # public, nobody's: stays behind
    _job(conn, 1_000_000_000_001, owner=1)  # private
    conn.execute("INSERT INTO saved_jobs (user_id, job_id, updated_at) VALUES (1, 10, ?)", (TS,))
    conn.commit()
    conn.close()


def test_export_then_import_replaces_the_target(tmp_path):
    src, out, target = tmp_path / "server.db", tmp_path / "users.db", tmp_path / "target.db"
    _server(src)
    seed = connect(tmp_path / "seed.db")
    migrate(seed)
    base = seed.execute("SELECT count(*) FROM users").fetchone()[0]  # rows the migrations seed
    seed.close()
    got = userdata.export(src, out)
    assert got["users"] == base + 1 and got["jobs"] == 2 and got["saved_jobs"] == 1
    t = connect(target)
    migrate(t)
    t.execute("INSERT INTO users (id, email) VALUES (99, 'preview-guest@example.test')")  # a preview test row
    t.commit()
    t.close()
    done = userdata.import_(out, str(target), replace=True)
    assert done["users"] == base + 1 and done["jobs"] == 2 and done["saved_jobs"] == 1
    c = userdata.counts(str(target))
    assert c["users"] == base + 1 and c["jobs"] == 2 and c["sessions"] == 1
    conn = connect(target)
    emails = {r[0] for r in conn.execute("SELECT email FROM users")}
    assert "person@example.test" in emails and "preview-guest@example.test" not in emails
