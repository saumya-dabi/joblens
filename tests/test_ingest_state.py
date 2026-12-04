import sqlite3

from joblens.db import connect, migrate
from joblens.ops import ingest_state


def _full(path):
    conn = connect(path)
    migrate(conn)
    conn.execute("INSERT INTO sources (id, kind) VALUES ('greenhouse', 'ats')")
    conn.execute("INSERT INTO users (id, email) VALUES (1, 'u@example.test')")
    for jid, owner, closed in ((10, None, None), (11, 1, None), (12, None, "2026-12-02T00:00:00Z")):
        conn.execute(
            "INSERT INTO jobs (id, fingerprint, title, company_name, description_text, posted_at, first_seen_at,"
            " last_seen_at, closed_at, owner_user_id) VALUES (?, ?, 'Analyst', 'Acme', 'long text',"
            " strftime('%Y-%m-%dT%H:%M:%SZ','now'), '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z', ?, ?)",
            (jid, f"fp{jid}", closed, owner),
        )
    conn.execute(
        "INSERT INTO job_sources (job_id, source_id, external_id, source_url, first_seen_at, last_seen_at)"
        " VALUES (10, 'greenhouse', 'x1', 'https://e.test/1', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')"
    )
    conn.commit()
    conn.close()


def test_slim_keeps_public_jobs_only(tmp_path):
    src, dst = tmp_path / "full.db", tmp_path / "state.db"
    _full(src)
    out = ingest_state.slim(src, dst)
    assert out["jobs"] == 2 and out["job_sources"] == 1 and out["sources"] == 1
    st = ingest_state.stats(dst)
    assert st["jobs"] == 2 and st["max_id"] == 12 and st["fts"] is False
    c = sqlite3.connect(dst)
    descs = dict(c.execute("SELECT id, description_text FROM jobs").fetchall())
    assert descs == {10: "long text", 12: None}  # closed: kept for dedupe, without its description
    assert c.execute("SELECT count(*) FROM users WHERE email = 'u@example.test'").fetchone()[0] == 0
    # the state stays migratable and writable without the index
    conn = connect(dst)
    migrate(conn)
    conn.execute("UPDATE jobs SET title = 'Senior Analyst' WHERE id = 10")
    conn.commit()
