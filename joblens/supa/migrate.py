"""Supabase database migrations and least-privilege role setup.

Migrations live in `joblens/supa/schema/` as `NNNN_*.sql`. Each SQL file is templated with
`{schema}` (validated identifier, defaults to "joblens"). Version numbers are integers matching NNNN.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from psycopg import sql

SCHEMA_DIR = Path(__file__).resolve().parent / "schema"
_IDENT_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def _validate_ident(name: str) -> str:
    if not _IDENT_RE.match(name):
        raise ValueError(f"invalid SQL identifier: {name!r}")
    return name


def get_migrations() -> list[tuple[int, Path]]:
    """Return all migration files sorted by version number."""
    migrations: list[tuple[int, Path]] = []
    if not SCHEMA_DIR.is_dir():
        return migrations
    for path in SCHEMA_DIR.glob("*.sql"):
        prefix = path.name.split("_")[0]
        if prefix.isdigit():
            migrations.append((int(prefix), path))
    return sorted(migrations, key=lambda m: m[0])


def apply(admin_conn: Any, schema: str = "joblens") -> list[int]:
    """Apply pending migrations to `schema` using `admin_conn` (must have schema DDL rights).

    Returns the list of version numbers applied during this call.
    """
    _validate_ident(schema)
    applied: list[int] = []

    with admin_conn.cursor() as cur:
        cur.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {};").format(sql.Identifier(schema)))
        cur.execute(
            sql.SQL(
                "CREATE TABLE IF NOT EXISTS {}.schema_version ("
                "version int PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());"
            ).format(sql.Identifier(schema))
        )
        cur.execute(sql.SQL("SELECT version FROM {}.schema_version;").format(sql.Identifier(schema)))
        done = {row[0] for row in cur.fetchall()}

        for ver, path in get_migrations():
            if ver in done:
                continue
            sql_text = path.read_text("utf-8").format(schema=schema)
            cur.execute(sql_text)
            cur.execute(
                sql.SQL("INSERT INTO {}.schema_version (version) VALUES (%s) ON CONFLICT DO NOTHING;").format(
                    sql.Identifier(schema)
                ),
                (ver,),
            )
            applied.append(ver)

    admin_conn.commit()
    return applied


def ensure_sync_role(
    admin_conn: Any,
    password: str,
    role_name: str = "joblens_sync",
    schema: str = "joblens",
) -> None:
    """Ensure the application sync role exists with LOGIN and permissions on `schema`."""
    _validate_ident(schema)
    _validate_ident(role_name)

    if not password or len(password) < 16:
        raise ValueError("sync role password must be at least 16 characters")

    with admin_conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s;", (role_name,))
        exists = cur.fetchone() is not None

        if not exists:
            cur.execute(
                sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {};").format(
                    sql.Identifier(role_name),
                    sql.Literal(password),
                )
            )
        else:
            cur.execute(
                sql.SQL("ALTER ROLE {} WITH PASSWORD {};").format(
                    sql.Identifier(role_name),
                    sql.Literal(password),
                )
            )

        cur.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO {};").format(
                sql.Identifier(schema),
                sql.Identifier(role_name),
            )
        )
        cur.execute(
            sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {} TO {};").format(
                sql.Identifier(schema),
                sql.Identifier(role_name),
            )
        )
        cur.execute(
            sql.SQL(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA {} GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {};"
            ).format(
                sql.Identifier(schema),
                sql.Identifier(role_name),
            )
        )

    admin_conn.commit()
