from joblens.db import available_migrations, connect, current_version, migrate


def test_wal_and_foreign_keys(tmp_path):
    conn = connect(tmp_path / "a.db")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_migrations_apply_once(tmp_path):
    conn = connect(tmp_path / "a.db")
    applied = migrate(conn)
    assert applied == [n for n, _, _ in available_migrations()]
    assert migrate(conn) == []
    assert current_version(conn) == applied[-1]


def test_fts5_tracks_inserts_updates_deletes(tmp_path):
    conn = connect(tmp_path / "a.db")
    migrate(conn)
    conn.execute(
        "INSERT INTO jobs(fingerprint, title, company_name, location_raw, description_text)"
        " VALUES ('fp1', 'Senior Product Manager', 'Fictional Corp', 'Bengaluru, India', 'Own the roadmap')"
    )
    hits = conn.execute("SELECT rowid FROM jobs_fts WHERE jobs_fts MATCH 'product manag*'").fetchall()
    assert len(hits) == 1
    conn.execute("UPDATE jobs SET title = 'Staff Data Engineer' WHERE fingerprint = 'fp1'")
    assert conn.execute("SELECT count(*) FROM jobs_fts WHERE jobs_fts MATCH 'product'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM jobs_fts WHERE jobs_fts MATCH 'engineer'").fetchone()[0] == 1
    conn.execute("DELETE FROM jobs")
    assert conn.execute("SELECT count(*) FROM jobs_fts WHERE jobs_fts MATCH 'engineer'").fetchone()[0] == 0


def test_job_sources_cascade(tmp_path):
    conn = connect(tmp_path / "a.db")
    migrate(conn)
    conn.execute("INSERT INTO sources(id, kind) VALUES ('greenhouse', 'ats')")
    conn.execute("INSERT INTO jobs(fingerprint, title, company_name) VALUES ('fp', 'X', 'Y')")
    conn.execute("INSERT INTO job_sources(job_id, source_id, external_id) VALUES (1, 'greenhouse', '123')")
    conn.execute("DELETE FROM jobs")
    assert conn.execute("SELECT count(*) FROM job_sources").fetchone()[0] == 0
