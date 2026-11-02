"""Supabase schema migration 0002 (audit SA-4) and least-privilege role setup (audit SA-18). No network."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest

from joblens.supa import migrate

SCHEMA_DIR = Path(migrate.__file__).resolve().parent / "schema"
DATA_TABLES = (
    "users",
    "identities",
    "identity_unlinks",
    "profiles",
    "saved_jobs",
    "user_jobs",
    "fit_reports",
)


def _rls_tables(sql_text: str) -> set[str]:
    return set(re.findall(r"ALTER TABLE \{schema\}\.(\w+) ENABLE ROW LEVEL SECURITY", sql_text))


def _policy_tables(sql_text: str) -> set[str]:
    found = re.findall(
        r"CREATE POLICY joblens_sync_all ON \{schema\}\.(\w+)\s+FOR ALL TO joblens_sync"
        r"\s+USING \(true\) WITH CHECK \(true\)",
        sql_text,
    )
    return set(found)


def test_0002_creates_a_sync_policy_for_every_rls_table_of_0001():
    rls = _rls_tables((SCHEMA_DIR / "0001_init.sql").read_text("utf-8"))
    assert len(rls) == 9  # the 9 tables 0001 locks down
    policies_sql = (SCHEMA_DIR / "0002_sync_policies.sql").read_text("utf-8")
    assert _policy_tables(policies_sql) == rls


def test_0002_is_idempotent_and_leaves_anon_authenticated_policy_less():
    raw = (SCHEMA_DIR / "0002_sync_policies.sql").read_text("utf-8")
    text = "\n".join(line for line in raw.splitlines() if not line.lstrip().startswith("--"))
    for table in _rls_tables((SCHEMA_DIR / "0001_init.sql").read_text("utf-8")):
        drop = f"DROP POLICY IF EXISTS joblens_sync_all ON {{schema}}.{table};"
        create = f"CREATE POLICY joblens_sync_all ON {{schema}}.{table}"
        assert drop in text
        assert text.index(drop) < text.index(create)
    # every policy targets joblens_sync only; none for anon / authenticated / public
    assert re.findall(r"\bTO (\w+)", text) and set(re.findall(r"FOR ALL TO (\w+)", text)) == {"joblens_sync"}
    for role in ("anon", "authenticated", "public", "PUBLIC"):
        assert f"TO {role}" not in text
    # the role must exist before CREATE POLICY ... TO joblens_sync (migrate applies schema before ensure_sync_role)
    assert text.index("CREATE ROLE joblens_sync") < text.index("CREATE POLICY")
    # str.format templating (migrate.apply) must leave the SQL intact: no stray braces besides {schema}
    assert "{" not in raw.replace("{schema}", "")
    assert raw.format(schema="joblens")  # does not raise


def test_migrations_list_includes_0002():
    assert [v for v, _ in migrate.get_migrations()][:2] == [1, 2]


class _RecordingConn:
    """A stand-in admin connection: records every statement ensure_sync_role executes."""

    def __init__(self) -> None:
        self.statements: list[str] = []
        self.role_exists = True

    def cursor(self) -> _RecordingConn:
        return self

    def __enter__(self) -> _RecordingConn:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, query, params=None) -> None:
        text = query if isinstance(query, str) else query.as_string(None)
        self.statements.append(text)

    def fetchone(self):
        return (1,) if self.role_exists else None

    def commit(self) -> None:
        return None


def _grant_sql(role_exists: bool = True) -> list[str]:
    conn = _RecordingConn()
    conn.role_exists = role_exists
    migrate.ensure_sync_role(conn, password="p" * 20)
    return conn.statements


def test_sync_role_grants_exclude_schema_version():
    stmts = _grant_sql()
    grants = [s for s in stmts if s.lstrip().upper().startswith("GRANT") or "DEFAULT PRIVILEGES" in s.upper()]
    assert grants
    for s in grants:
        assert "schema_version" not in s, s
        if "GRANT" in s.upper() and "ON TABLE" not in s.upper() and "SCHEMA" in s.upper():
            # schema-level grants: USAGE only, never "ALL TABLES IN SCHEMA" (that includes schema_version)
            assert "ALL TABLES" not in s.upper(), s
    granted = " ".join(s for s in grants if s.upper().startswith("GRANT SELECT"))
    for table in (*DATA_TABLES, "heartbeat"):
        assert f'"joblens"."{table}"' in granted, table
    # and anything granted earlier on schema_version (the old ALL TABLES grant) is revoked
    assert any(s.upper().startswith("REVOKE") and '"joblens"."schema_version"' in s for s in stmts)


def test_sync_role_gets_login_even_when_the_migration_pre_created_it():
    """0002 creates joblens_sync NOLOGIN if missing (policies need the role); ensure_sync_role then gives LOGIN."""
    alter = [s for s in _grant_sql(role_exists=True) if s.upper().startswith("ALTER ROLE")]
    assert alter and "LOGIN" in alter[0].upper()


def test_migrate_connect_failure_never_leaks_the_password(tmp_path, monkeypatch, capsys, caplog):
    import psycopg

    from joblens import cli

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    fake_pw = "FakeAdminPw-9f8e7d6c5b4a"
    monkeypatch.setenv(
        "SUPABASE_DB_URL", "postgresql://postgres.ref:[YOUR-PASSWORD]@db.example.test:5432/postgres"
    )
    monkeypatch.setenv("SUPABASE_DB_PASSWORD", fake_pw)
    monkeypatch.setenv("SUPABASE_SYNC_PASSWORD", "s" * 24)

    def boom(dsn, *a, **k):
        raise psycopg.OperationalError(f'connection to server failed: password "{fake_pw}" dsn={dsn}')

    monkeypatch.setattr(psycopg, "connect", boom)
    caplog.set_level(logging.DEBUG)
    rc = cli.main(["supa", "migrate"])
    out, err = capsys.readouterr()
    assert rc == 1
    assert "OperationalError" in err  # the class name only
    for text in (out, err, caplog.text):
        assert fake_pw not in text
        assert "db.example.test" not in text


def test_admin_connect_raises_sanitized_remote_error(monkeypatch):
    import psycopg

    from joblens.supa.remote import RemoteError

    def boom(*a, **k):
        raise psycopg.OperationalError("password=hunter2-secret")

    monkeypatch.setattr(psycopg, "connect", boom)
    with pytest.raises(RemoteError) as ei:
        migrate.connect_admin("postgresql://x:hunter2-secret@h/db")
    assert "hunter2-secret" not in str(ei.value)
    assert ei.value.__cause__ is None and ei.value.__suppress_context__


# --- AF3 / audit SA-3: the key canary table (schema migration 0003) ---


def test_0003_key_canary_table_is_locked_down_like_the_others():
    raw = (SCHEMA_DIR / "0003_key_canary.sql").read_text("utf-8")
    text = "\n".join(line for line in raw.splitlines() if not line.lstrip().startswith("--"))
    assert "CREATE TABLE IF NOT EXISTS {schema}.key_canary" in text
    assert _rls_tables(text) == {"key_canary"}
    assert _policy_tables(text) == {"key_canary"}
    assert text.index("DROP POLICY IF EXISTS joblens_sync_all ON {schema}.key_canary;") < text.index(
        "CREATE POLICY"
    )
    assert text.index("CREATE ROLE joblens_sync") < text.index("CREATE POLICY")
    assert "{" not in raw.replace("{schema}", "")
    assert raw.format(schema="joblens")
    assert [v for v, _ in migrate.get_migrations()][:3] == [1, 2, 3]


def test_sync_role_may_read_and_insert_the_canary_but_never_change_it():
    stmts = _grant_sql()
    canary = [s for s in stmts if '"joblens"."key_canary"' in s]
    assert canary, "ensure_sync_role grants nothing on key_canary"
    grants = [s for s in canary if s.upper().startswith("GRANT")]
    assert grants == ['GRANT SELECT, INSERT ON TABLE "joblens"."key_canary" TO "joblens_sync";']
    # an older grant (if any) of UPDATE/DELETE is revoked
    assert any(s.upper().startswith("REVOKE UPDATE, DELETE") for s in canary)
