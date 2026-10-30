"""Encrypted Google grants (oauth_grants) for Gmail sync.

Only a grant that includes gmail.readonly is stored, and only when JOBLENS_SECRET_KEY is set: the refresh and access
tokens are Fernet-encrypted (joblens.auth.crypto). `get_google_access_token` refreshes an expired access token;
a refresh token Google no longer accepts (revoked, expired) deletes the grant, so the user is asked to reconnect.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from joblens.auth import crypto, http
from joblens.auth.providers import GMAIL_SCOPE, GOOGLE, GOOGLE_REVOKE_URL, credentials
from joblens.config import Settings, get_settings
from joblens.db import transaction

log = logging.getLogger("joblens.auth.tokens")

TS = "%Y-%m-%dT%H:%M:%SZ"
EXPIRY_MARGIN = timedelta(seconds=60)


def _now() -> datetime:
    return datetime.now(UTC)


def _expiry(expires_in: Any) -> str:
    try:
        secs = int(expires_in)
    except (TypeError, ValueError):
        secs = 3600
    return (_now() + timedelta(seconds=max(0, secs))).strftime(TS)


def grant_storage_available(settings: Settings) -> bool:
    return crypto.secret_key(settings) is not None


def store_google_grant(
    conn: sqlite3.Connection, settings: Settings, user_id: int, tokens: dict[str, Any]
) -> bool:
    """Store (or update) the user's Gmail grant from a Google token response. False when not stored: no secret key,
    gmail.readonly not granted, or no refresh token now or before."""
    scope = str(tokens.get("scope") or "")
    if not grant_storage_available(settings) or GMAIL_SCOPE not in scope.split():
        return False
    access = crypto.encrypt(settings, tokens.get("access_token"))
    refresh = crypto.encrypt(settings, tokens.get("refresh_token")) if tokens.get("refresh_token") else None
    with transaction(conn):
        old = conn.execute(
            "SELECT refresh_token_enc FROM oauth_grants WHERE user_id = ? AND provider = 'google'", (user_id,)
        ).fetchone()
        refresh = refresh or (old[0] if old else None)
        if refresh is None:
            return False
        conn.execute(
            "INSERT INTO oauth_grants(user_id, provider, scope, refresh_token_enc, access_token_enc,"
            " access_expires_at) VALUES (?, 'google', ?, ?, ?, ?) ON CONFLICT(user_id, provider) DO UPDATE SET"
            " scope = excluded.scope, refresh_token_enc = excluded.refresh_token_enc,"
            " access_token_enc = excluded.access_token_enc, access_expires_at = excluded.access_expires_at,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')",
            (user_id, scope, refresh, access, _expiry(tokens.get("expires_in"))),
        )
    return True


def has_gmail_grant(conn: sqlite3.Connection, user_id: int) -> bool:
    row = conn.execute(
        "SELECT scope, refresh_token_enc FROM oauth_grants WHERE user_id = ? AND provider = 'google'",
        (user_id,),
    ).fetchone()
    return bool(row and row[1] and GMAIL_SCOPE in (row[0] or "").split())


def delete_grant(conn: sqlite3.Connection, user_id: int) -> int:
    with transaction(conn):
        return conn.execute(
            "DELETE FROM oauth_grants WHERE user_id = ? AND provider = 'google'", (user_id,)
        ).rowcount


def get_google_access_token(
    conn: sqlite3.Connection, user_id: int, settings: Settings | None = None
) -> str | None:
    """A valid Google access token for the user's Gmail grant, refreshing it when it expires within 60 s.
    None when there is no usable grant (none stored, no secret key, refresh rejected, Google unreachable)."""
    settings = settings or get_settings()
    row = conn.execute(
        "SELECT refresh_token_enc, access_token_enc, access_expires_at FROM oauth_grants"
        " WHERE user_id = ? AND provider = 'google'",
        (user_id,),
    ).fetchone()
    if row is None:
        return None
    access = crypto.decrypt(settings, row[1])
    try:
        expires = datetime.strptime(row[2] or "", TS).replace(tzinfo=UTC)
    except ValueError:
        expires = _now()
    if access and expires - EXPIRY_MARGIN > _now():
        return access
    refresh = crypto.decrypt(settings, row[0])
    creds = credentials(settings, "google")
    if not refresh or creds is None:
        return None
    try:
        with http.client() as c:
            resp = c.post(
                GOOGLE.token_url,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh,
                    "client_id": creds[0],
                    "client_secret": creds[1],
                },
                headers={"Accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        log.warning("google token refresh failed", extra={"user_id": user_id, "error": type(exc).__name__})
        return None
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code != 200 or not isinstance(body, dict) or not body.get("access_token"):
        err = body.get("error") if isinstance(body, dict) else None
        log.warning("google token refresh rejected", extra={"user_id": user_id, "error": str(err)[:60]})
        if err in ("invalid_grant", "unauthorized_client"):
            delete_grant(conn, user_id)  # revoked or expired: the user has to connect Gmail again
        return None
    with transaction(conn):
        conn.execute(
            "UPDATE oauth_grants SET access_token_enc = ?, access_expires_at = ?,"
            " refresh_token_enc = COALESCE(?, refresh_token_enc), updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')"
            " WHERE user_id = ? AND provider = 'google'",
            (
                crypto.encrypt(settings, body["access_token"]),
                _expiry(body.get("expires_in")),
                crypto.encrypt(settings, body["refresh_token"]) if body.get("refresh_token") else None,
                user_id,
            ),
        )
    return str(body["access_token"])


def grant_token_for_revoke(conn: sqlite3.Connection, settings: Settings, user_id: int) -> str | None:
    """The token to revoke (refresh token preferred: revoking it ends the whole grant)."""
    row = conn.execute(
        "SELECT refresh_token_enc, access_token_enc FROM oauth_grants WHERE user_id = ? AND provider = 'google'",
        (user_id,),
    ).fetchone()
    if row is None:
        return None
    return crypto.decrypt(settings, row[0]) or crypto.decrypt(settings, row[1])


def revoke_google_token(token: str | None) -> bool:
    """Best effort: ask Google to revoke the grant. Never raises."""
    if not token:
        return False
    try:
        with http.client() as c:
            resp = c.post(GOOGLE_REVOKE_URL, data={"token": token})
        return resp.status_code == 200
    except httpx.HTTPError as exc:
        log.warning("google revoke failed", extra={"error": type(exc).__name__})
        return False
