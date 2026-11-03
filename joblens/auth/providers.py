"""OAuth providers: Google (OIDC), GitHub (OAuth app) and LinkedIn (Sign In with LinkedIn using OpenID Connect).

Authorization code flow with PKCE (S256). Identity comes from each provider's userinfo endpoint over TLS with the
fresh access token (no JWT verification needed). Every call uses joblens.auth.http.client() (10 s timeouts).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

import httpx

from joblens.auth import http
from joblens.config import Settings

log = logging.getLogger("joblens.auth")

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


class AuthError(Exception):
    """A provider-side failure with a message that is safe to show the user."""


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    authorize_url: str
    token_url: str
    userinfo_url: str
    scopes: tuple[str, ...]
    auth_params: dict[str, str] = field(default_factory=dict)
    # LinkedIn's 3-legged web flow does not support PKCE: a code_challenge/code_verifier pair makes its token
    # endpoint answer 401 invalid_client (live 2026-11-03). The confidential client secret + signed state cookie
    # still bind the callback to the request.
    pkce: bool = True


GOOGLE = Provider(
    "google",
    "Google",
    "https://accounts.google.com/o/oauth2/v2/auth",
    "https://oauth2.googleapis.com/token",
    "https://openidconnect.googleapis.com/v1/userinfo",
    ("openid", "email", "profile"),
    {"prompt": "select_account"},
)
GITHUB = Provider(
    "github",
    "GitHub",
    "https://github.com/login/oauth/authorize",
    "https://github.com/login/oauth/access_token",
    "https://api.github.com/user",
    ("read:user", "user:email"),
    {"allow_signup": "true"},
)
LINKEDIN = Provider(
    "linkedin",
    "LinkedIn",
    "https://www.linkedin.com/oauth/v2/authorization",
    "https://www.linkedin.com/oauth/v2/accessToken",
    "https://api.linkedin.com/v2/userinfo",
    ("openid", "profile", "email"),
    pkce=False,
)
PROVIDERS: dict[str, Provider] = {p.id: p for p in (GOOGLE, GITHUB, LINKEDIN)}
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GITHUB_EMAILS_URL = "https://api.github.com/user/emails"
# Providers whose verified email may link to an existing JobLens user (GitHub's may not: its email is self-managed).
EMAIL_LINKING = ("google", "linkedin")


@dataclass
class Identity:
    provider: str
    subject: str
    email: str | None
    email_verified: bool
    name: str | None


def credentials(settings: Settings, provider_id: str) -> tuple[str, str] | None:
    """(client_id, client_secret) when both are set, else None (the provider shows 'coming soon')."""
    cid = (getattr(settings, f"{provider_id}_client_id", None) or "").strip()
    sec = getattr(settings, f"{provider_id}_client_secret", None)
    secret = sec.get_secret_value().strip() if sec is not None else ""
    return (cid, secret) if cid and secret else None


def redirect_uri(settings: Settings, provider_id: str) -> str:
    """DR-003: built from PUBLIC_BASE_URL only."""
    return settings.absolute_url(f"/auth/callback/{provider_id}")


def authorize_url(
    p: Provider, client_id: str, redirect: str, state: str, challenge: str, gmail: bool = False
) -> str:
    scopes = list(p.scopes)
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect,
        "state": state,
        **({"code_challenge": challenge, "code_challenge_method": "S256"} if p.pkce else {}),
        **p.auth_params,
    }
    if p.id == "google" and gmail:
        # Incremental consent for Gmail: offline access returns a refresh token; prompt=consent makes sure of it.
        scopes.append(GMAIL_SCOPE)
        params.update({"access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"})
    params["scope"] = " ".join(scopes)
    return f"{p.authorize_url}?{urlencode(params)}"


def _json(resp: httpx.Response, what: str) -> Any:
    try:
        return resp.json()
    except ValueError as exc:
        raise AuthError(f"{what} returned an unreadable response.") from exc


def exchange_code(
    p: Provider, creds: tuple[str, str], code: str, redirect: str, verifier: str
) -> dict[str, Any]:
    """Swap the authorization code for tokens. Raises AuthError with a user-safe message."""
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect,
        "client_id": creds[0],
        "client_secret": creds[1],
    }
    if p.pkce:
        data["code_verifier"] = verifier
    try:
        with http.client() as c:
            resp = c.post(p.token_url, data=data, headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        log.warning("oauth token exchange failed", extra={"provider": p.id, "error": type(exc).__name__})
        raise AuthError(f"{p.name} didn't answer in time. Please try again.") from exc
    body = _json(resp, p.name)
    if (
        resp.status_code != 200
        or not isinstance(body, dict)
        or "error" in body
        or not body.get("access_token")
    ):
        err = body.get("error") if isinstance(body, dict) else None
        log.warning(
            "oauth token exchange rejected",
            extra={"provider": p.id, "status": resp.status_code, "error": str(err)[:60]},
        )
        raise AuthError(f"{p.name} didn't accept the sign-in. Please start again.")
    return body


def _truthy(v: Any) -> bool:
    return v is True or (isinstance(v, str) and v.strip().lower() == "true")


def fetch_identity(p: Provider, tokens: dict[str, Any]) -> Identity:
    headers = {"Authorization": f"Bearer {tokens['access_token']}", "Accept": "application/json"}
    try:
        with http.client() as c:
            resp = c.get(p.userinfo_url, headers=headers)
            info = _json(resp, p.name)
            if resp.status_code != 200 or not isinstance(info, dict):
                raise AuthError(f"{p.name} didn't share your profile. Please try again.")
            if p.id == "github":
                subject = str(info.get("id") or "")
                email, verified = None, False
                er = c.get(GITHUB_EMAILS_URL, headers={**headers, "Accept": "application/vnd.github+json"})
                if er.status_code == 200 and isinstance(emails := _json(er, p.name), list):
                    primary = next(
                        (e for e in emails if isinstance(e, dict) and e.get("primary") and e.get("verified")),
                        None,
                    )
                    if primary:
                        email, verified = str(primary.get("email") or "") or None, True
                name = info.get("name") or info.get("login")
            else:
                subject = str(info.get("sub") or "")
                email = info.get("email") or None
                verified = _truthy(info.get("email_verified"))
                name = info.get("name") or " ".join(
                    x for x in (info.get("given_name"), info.get("family_name")) if x
                )
    except httpx.HTTPError as exc:
        log.warning("oauth userinfo failed", extra={"provider": p.id, "error": type(exc).__name__})
        raise AuthError(f"{p.name} didn't answer in time. Please try again.") from exc
    if not subject:
        raise AuthError(f"{p.name} didn't return an account id.")
    return Identity(
        provider=p.id,
        subject=subject[:200],
        email=(email.strip().lower()[:320] if isinstance(email, str) and email.strip() else None),
        email_verified=bool(verified and email),
        name=(str(name).strip()[:120] or None) if name else None,
    )
