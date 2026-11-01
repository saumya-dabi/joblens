"""Supabase connection strings, built from SUPABASE_DB_URL plus a password (never logged).

SUPABASE_DB_URL is the pooler URL exactly as the Supabase dashboard shows it, with the literal `[YOUR-PASSWORD]`
placeholder, e.g. `postgresql://postgres.<ref>:[YOUR-PASSWORD]@aws-0-<region>.pooler.supabase.com:5432/postgres`.
The password is percent-encoded (`quote(pw, safe="")`) and substituted for the placeholder. The raw URL is never fed
to `urlsplit`: its `[...]` reads as an IPv6 literal.

- `admin_dsn`: user `postgres.<ref>` + SUPABASE_DB_PASSWORD (migrations, role setup).
- `sync_dsn`: same host/port/db, user `joblens_sync.<ref>` (the pooler routes on the `.<ref>` suffix) +
  SUPABASE_SYNC_PASSWORD. This is what the app uses.

Missing or malformed pieces give None; callers treat that as "sync disabled".
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from urllib.parse import quote

from joblens.config import Settings

PLACEHOLDER = "[YOUR-PASSWORD]"
SYNC_ROLE = "joblens_sync"
ENV_NAMES = ("SUPABASE_DB_URL", "SUPABASE_DB_PASSWORD", "SUPABASE_SYNC_PASSWORD")

# scheme://user:[YOUR-PASSWORD]@rest  (user has no ':', '@' or '/')
_URL_RE = re.compile(r"^(postgres(?:ql)?://)([^:@/\s]+):" + re.escape(PLACEHOLDER) + r"@(\S+)$")


def _get(env: Mapping[str, str], name: str) -> str | None:
    value = (env.get(name) or "").strip()
    return value or None


def _parts(env: Mapping[str, str]) -> tuple[str, str, str] | None:
    url = _get(env, "SUPABASE_DB_URL")
    m = _URL_RE.match(url) if url else None
    return (m.group(1), m.group(2), m.group(3)) if m else None


def _build(scheme: str, user: str, password: str, rest: str) -> str:
    return f"{scheme}{user}:{quote(password, safe='')}@{rest}"


def admin_dsn(env: Mapping[str, str]) -> str | None:
    """The admin DSN (SUPABASE_DB_URL user + SUPABASE_DB_PASSWORD), or None when a piece is missing."""
    parts, password = _parts(env), _get(env, "SUPABASE_DB_PASSWORD")
    if parts is None or password is None:
        return None
    scheme, user, rest = parts
    return _build(scheme, user, password, rest)


def sync_user(admin_user: str) -> str | None:
    """`postgres.<ref>` -> `joblens_sync.<ref>`; plain `postgres` (direct connection) -> `joblens_sync`."""
    if admin_user == "postgres":
        return SYNC_ROLE
    prefix = "postgres."
    if admin_user.startswith(prefix) and len(admin_user) > len(prefix):
        return f"{SYNC_ROLE}.{admin_user[len(prefix) :]}"
    return None


def sync_dsn(env: Mapping[str, str]) -> str | None:
    """The app's DSN (role joblens_sync + SUPABASE_SYNC_PASSWORD), or None when a piece is missing."""
    parts, password = _parts(env), _get(env, "SUPABASE_SYNC_PASSWORD")
    if parts is None or password is None:
        return None
    scheme, user, rest = parts
    sync = sync_user(user)
    return _build(scheme, sync, password, rest) if sync else None


def settings_env(settings: Settings) -> dict[str, str]:
    """The SUPABASE_* values held by `settings`, as the env mapping `admin_dsn`/`sync_dsn` take."""
    fields = {
        "SUPABASE_DB_URL": settings.supabase_db_url,
        "SUPABASE_DB_PASSWORD": settings.supabase_db_password,
        "SUPABASE_SYNC_PASSWORD": settings.supabase_sync_password,
    }
    return {name: secret.get_secret_value() for name, secret in fields.items() if secret is not None}
