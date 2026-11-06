"""Point the Vercel project `joblens` at a tunnel origin through the REST API (DR-002, spike S4 #24).

The production deployment contains exactly one file, vercel.json with an external rewrite of every path to the
tunnel plus `headers` rules that set X-Robots-Tag (the quick tunnel injects `x-robots-tag: none` on every response;
see vercel_json). No index.html or any other static file: a static file at a path would shadow the rewrite.

Token: VERCEL_TOKEN from the environment, else the Vercel CLI login (~/.local/share/com.vercel.cli/auth.json).
The CLI access token lives 8 h; when it is expired (or about to be) it is refreshed with the stored refresh token
through Vercel's OAuth token endpoint, exactly as the CLI does, and the rotated tokens are written back to the
same file (0600, atomic) so the CLI keeps working. Token values are never logged.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

import httpx

from joblens.ops import PROJECT_ROOT

API = "https://api.vercel.com"
ISSUER = "https://vercel.com"
CLI_CLIENT_ID = "cl_HYyOPBNtFMfHhaUn9L4QPfTZz6TP47bp"  # public client id of the Vercel CLI (device flow)
CLI_AUTH = Path(os.environ.get("VERCEL_CLI_AUTH", Path.home() / ".local/share/com.vercel.cli/auth.json"))
PROJECT_JSON = Path(
    os.environ.get("JOBLENS_VERCEL_PROJECT", PROJECT_ROOT / "deploy/vercel/.vercel/project.json")
)


class VercelError(RuntimeError):
    pass


def project() -> dict:
    """{orgId, projectId, projectName} from the gitignored .vercel/project.json."""
    return json.loads(PROJECT_JSON.read_text())


def _write_json_0600(path: Path, data: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".auth.tmp.")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def refresh_cli_token(auth: dict, client: httpx.Client) -> dict:
    """Exchange the CLI refresh token for a new access token; returns the updated auth dict."""
    meta = client.get(f"{ISSUER}/.well-known/openid-configuration").json()
    r = client.post(
        meta["token_endpoint"],
        data={
            "client_id": CLI_CLIENT_ID,
            "grant_type": "refresh_token",
            "refresh_token": auth["refreshToken"],
        },
    )
    if r.status_code != 200:
        err = (
            r.json().get("error", r.status_code)
            if r.headers.get("content-type", "").startswith("application/json")
            else r.status_code
        )
        raise VercelError(f"CLI token refresh failed: {err} (run `npx vercel login` once)")
    tok = r.json()
    auth = dict(auth)
    auth["token"] = tok["access_token"]
    auth["expiresAt"] = int(time.time()) + int(tok.get("expires_in", 0))
    if tok.get("refresh_token"):
        auth["refreshToken"] = tok["refresh_token"]
    return auth


def token(client: httpx.Client, min_valid_s: int = 300) -> tuple[str, str]:
    """(token, source). source is 'env', 'cli' or 'cli-refreshed'."""
    if os.environ.get("VERCEL_TOKEN"):
        return os.environ["VERCEL_TOKEN"], "env"
    auth = json.loads(CLI_AUTH.read_text())
    expires = int(auth.get("expiresAt") or 0)
    if expires and expires - time.time() > min_valid_s:
        return auth["token"], "cli"
    if not auth.get("refreshToken"):
        if not expires:
            return auth["token"], "cli"  # legacy non-expiring CLI token
        raise VercelError("CLI token expired and no refresh token (run `npx vercel login` once)")
    auth = refresh_cli_token(auth, client)
    _write_json_0600(CLI_AUTH, auth)
    return auth["token"], "cli-refreshed"


# Indexable pages (keep in step with joblens.web.router.SITEMAP_PATHS; a test checks it) plus the crawler files.
PUBLIC_PATHS = (
    "/", "/start", "/check", "/connect", "/privacy", "/terms", "/jobs/sample", "/robots.txt", "/sitemap.xml",
)  # fmt: skip
# Icon files Google's favicon crawler (Googlebot-Image) must be allowed to index: with `noindex` on them Google kept
# the default globe next to joblens.club in its results (2026-11-06). Only these exact files; the rest of /static
# stays noindex. Keep in step with base.html's icon links (tests/test_search_favicon.py checks it).
ICON_PATHS = (
    "/favicon.ico", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png",
    "/static/favicon.ico", "/static/favicon.svg", "/static/icon-192.png", "/static/apple-touch-icon.png",
)  # fmt: skip


def _robots_headers() -> list[dict]:
    """X-Robots-Tag per path: `all` on PUBLIC_PATHS and ICON_PATHS, `noindex` everywhere else.

    The Cloudflare quick tunnel adds `x-robots-tag: none` (twice) to every response and Vercel passes it through the
    external rewrite, which made the whole site non-indexable (Lighthouse is-crawlable, scorecard S6). A vercel.json
    `headers` rule replaces the upstream header rather than appending to it (measured 30 Oct 2026 on a throwaway
    project: one `x-robots-tag` value per response). The rules do not overlap, so each path gets exactly one value.
    Private pages also carry <meta name=robots content=noindex> and robots.txt disallows /p/, /api/ and /demo.
    """
    names = [p.lstrip("/").replace(".", "\\.") for p in (*PUBLIC_PATHS, *ICON_PATHS) if p != "/"]
    alt = "|".join(names)
    allow, deny = [{"key": "X-Robots-Tag", "value": "all"}], [{"key": "X-Robots-Tag", "value": "noindex"}]
    rules = [{"source": "/", "headers": allow if "/" in PUBLIC_PATHS else deny}]
    if alt:
        rules.append({"source": f"/({alt})", "headers": allow})
    rules.append({"source": f"/((?!(?:{alt})$).+)" if alt else "/(.+)", "headers": deny})
    return rules


def vercel_json(origin: str) -> dict:
    """The whole production deployment: one catch-all external rewrite to the tunnel plus the robots header rules."""
    return {
        "rewrites": [{"source": "/(.*)", "destination": f"{origin.rstrip('/')}/$1"}],
        "headers": _robots_headers(),
    }


def config_sha(origin: str) -> str:
    """sha256 of the generated vercel.json; proxy-sync redeploys when it differs from the deployed one."""
    canon = json.dumps(vercel_json(origin), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


def deploy_rewrite(origin: str, *, timeout_s: float = 120) -> dict:
    """Create a production deployment whose only file is vercel.json -> origin; wait until READY.

    Returns {id, url, state, token_source, created_s, ready_s}. Raises VercelError on failure.
    """
    proj = project()
    body = {
        "name": proj["projectName"],
        "project": proj["projectId"],
        "target": "production",
        "files": [{"file": "vercel.json", "data": json.dumps(vercel_json(origin))}],
        "projectSettings": {"framework": None},
    }
    t0 = time.monotonic()
    with httpx.Client(timeout=30) as c:
        tok, source = token(c)
        h = {"Authorization": f"Bearer {tok}"}
        params = {"teamId": proj["orgId"]}
        r = c.post(
            f"{API}/v13/deployments",
            params={**params, "skipAutoDetectionConfirmation": "1"},
            json=body,
            headers=h,
        )
        if r.status_code >= 300:
            raise VercelError(f"create deployment: HTTP {r.status_code} {r.text[:200]}")
        d = r.json()
        created = time.monotonic() - t0
        while d.get("readyState") not in ("READY", "ERROR", "CANCELED"):
            if time.monotonic() - t0 > timeout_s:
                raise VercelError(f"deployment {d.get('id')} not READY after {timeout_s:.0f}s")
            time.sleep(1.5)
            d = c.get(f"{API}/v13/deployments/{d['id']}", params=params, headers=h).json()
        if d["readyState"] != "READY":
            raise VercelError(f"deployment {d.get('id')} ended {d['readyState']}")
    return {
        "id": d["id"],
        "url": f"https://{d.get('url')}",
        "state": d["readyState"],
        "token_source": source,
        "created_s": round(created, 1),
        "ready_s": round(time.monotonic() - t0, 1),
    }
