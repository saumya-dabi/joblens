"""S8 security review regressions (evals/SECURITY.md): security headers, CSRF origin check, per-IP rate limits,
client-IP trust (DR-002), no inline script in templates, no stack traces in error pages. Fictional data only."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from joblens.auth import security
from joblens.config import Settings
from joblens.main import client_ip, create_app

TEMPLATES = Path(__file__).resolve().parent.parent / "joblens" / "web" / "templates"
BASE = "https://joblens.club"


@pytest.fixture
def app(tmp_path):
    settings = Settings(
        PUBLIC_BASE_URL=BASE + "/", JOBLENS_DB_PATH=tmp_path / "sec.db", JOBLENS_LLM_ENABLED=False
    )
    return create_app(settings)


@pytest.fixture
def client(app):
    with TestClient(app, base_url="https://testserver") as c:
        yield c


# ------------------------------------------------------------------------------------------------ headers


@pytest.mark.parametrize("path", ["/", "/start", "/privacy", "/api/auth/providers", "/healthz", "/nope-404"])
def test_security_headers_on_pages_api_and_errors(client, path):
    r = client.get(path)
    h = r.headers
    csp = h["content-security-policy"]
    assert "default-src 'self'" in csp and "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp and "base-uri 'self'" in csp
    assert "'unsafe-eval'" not in csp
    script_src = re.search(r"script-src ([^;]*)", csp).group(1)
    assert "'unsafe-inline'" not in script_src
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "camera=()" in h["permissions-policy"]
    assert h["cross-origin-opener-policy"] == "same-origin"
    assert h["cache-control"] == "no-store"


def test_templates_have_no_inline_script_or_event_handlers():
    """script-src 'self' only works while every script is an external file and no element has an on*= handler."""
    for f in TEMPLATES.rglob("*.html"):
        text = f.read_text(encoding="utf-8")
        for tag in re.findall(r"<script\b[^>]*>", text, flags=re.I):
            assert "src=" in tag or "application/ld+json" in tag, f"inline <script> in {f.name}: {tag}"
        assert not re.search(r"<[a-z][^>]*\son[a-z]+\s*=", text, flags=re.I), (
            f"inline on*= handler in {f.name}"
        )
        assert "javascript:" not in text.lower(), f"javascript: URL in {f.name}"


def test_no_safe_filter_or_autoescape_off_in_templates():
    for f in TEMPLATES.rglob("*.html"):
        text = f.read_text(encoding="utf-8")
        assert "|safe" not in text.replace(" ", ""), f.name
        assert "autoescape false" not in text, f.name


def test_jinja_autoescapes_user_text(client):
    r = client.get("/nope-<script>alert(1)</script>")
    assert r.status_code == 404
    assert "<script>alert(1)</script>" not in r.text


# ------------------------------------------------------------------------------------------------ CSRF


def test_csrf_cross_site_form_post_refused(client):
    for headers in (
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site", "Origin": "https://other.vercel.app"},
        {"Origin": "https://joblens.club.evil.example"},
    ):
        r = client.post("/delete", headers=headers)
        assert r.status_code == 403, headers
        assert "another site" in r.text
        r = client.post("/api/pairing", headers={**headers, "Accept": "application/json"})
        assert r.status_code == 403 and r.json()["error"] == "csrf", headers
        r = client.delete("/api/me", headers=headers)
        assert r.status_code == 403
        r = client.post("/auth/logout", headers=headers)
        assert r.status_code == 403


def test_csrf_same_origin_and_non_browser_requests_pass(client):
    ok = (
        {"Origin": BASE, "Sec-Fetch-Site": "same-origin"},
        {"Origin": "https://testserver"},  # the request's own host (local dev, tests)
        {"Sec-Fetch-Site": "none"},  # typed into the address bar / bookmark
        {},  # curl, server-to-server
    )
    for headers in ok:
        r = client.delete("/api/me", headers=headers)
        assert r.status_code == 200, (headers, r.text)


def test_csrf_unit_rules():
    def req(method, path, headers):
        scope = {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        }
        return Request(scope)

    evil = {"Origin": "https://evil.example", "Host": "tunnel.example"}
    assert security.csrf_ok(req("GET", "/delete", evil), BASE)  # safe method
    assert security.csrf_ok(
        req("POST", "/api/ext/jobs", {"Origin": "chrome-extension://abc"}), BASE
    )  # bearer
    assert not security.csrf_ok(req("POST", "/delete", evil), BASE)
    assert security.csrf_ok(req("POST", "/delete", {"Origin": BASE, "Host": "tunnel.example"}), BASE)
    assert not security.csrf_ok(req("PATCH", "/tracker/1", {"Sec-Fetch-Site": "cross-site"}), BASE)


def test_extension_routes_keep_cors_and_skip_csrf(client):
    r = client.post(
        "/api/ext/pair",
        json={"code": "ABCD-2345"},
        headers={"Origin": "chrome-extension://fictionalextensionid", "Sec-Fetch-Site": "cross-site"},
    )
    assert r.status_code == 400  # wrong code, not a CSRF 403
    assert r.headers["access-control-allow-origin"] == "chrome-extension://fictionalextensionid"


# ------------------------------------------------------------------------------------------------ rate limits


def test_rate_limit_profile_creation_per_ip(client, monkeypatch):
    lim = security.Limit(
        "profile", frozenset({"POST"}), re.compile(r"^/(api/profile|start|demo)$"), 3, 3600.0
    )
    monkeypatch.setattr(security, "LIMITS", (lim,))
    ip_a = {"X-Vercel-Forwarded-For": "203.0.113.10"}
    for _ in range(3):  # the body is rejected (415), but each attempt counts
        assert client.post("/api/profile", headers=ip_a, content=b"x").status_code == 415
    r = client.post("/api/profile", headers=ip_a, content=b"x")
    assert r.status_code == 429 and r.json()["error"] == "rate_limited"
    assert int(r.headers["retry-after"]) > 0
    assert client.post("/start", headers=ip_a).status_code == 429  # same bucket, HTML page
    other = client.post("/api/profile", headers={"X-Vercel-Forwarded-For": "203.0.113.11"}, content=b"x")
    assert other.status_code == 415
    # X-Forwarded-For is client-controlled and must not give a fresh bucket
    spoof = client.post("/api/profile", headers={**ip_a, "X-Forwarded-For": "198.51.100.1"}, content=b"x")
    assert spoof.status_code == 429


def test_rate_limiter_window_slides():
    now = [1000.0]
    rl = security.RateLimiter(clock=lambda: now[0])
    lim = security.Limit("t", frozenset({"POST"}), re.compile("^/x$"), 2, 60.0)
    assert rl.hit(lim, "ip") is None and rl.hit(lim, "ip") is None
    wait = rl.hit(lim, "ip")
    assert wait is not None and 59 <= wait <= 60
    now[0] += 61
    assert rl.hit(lim, "ip") is None


@pytest.mark.parametrize(
    "method,path,name",
    [
        ("POST", "/api/profile", "profile"),
        ("POST", "/start", "profile"),
        ("POST", "/demo", "profile"),
        ("GET", "/demo", "profile"),
        ("POST", "/api/paste", "paste"),
        ("POST", "/api/feed/12/rerank", "deep_check"),
        ("POST", "/p/12/deep-check", "deep_check"),
        ("POST", "/api/alerts/import", "alerts"),
        ("POST", "/api/alerts/inbox", "alerts_inbox"),
        ("DELETE", "/api/alerts/inbox", "alerts_inbox"),
        ("POST", "/api/alerts/inbox/confirmed", "alerts_inbox"),
        ("GET", "/api/alerts/inbox", None),
        ("POST", "/api/alerts/inbox/other", None),
        ("GET", "/p/12/deep-check", None),
        ("GET", "/api/profile/1", None),
    ],
)
def test_rate_limit_routes(method, path, name):
    lim = security.match_limit(method, path)
    assert (lim.name if lim else None) == name


def test_alerts_inbox_limit_is_30_an_hour():
    """DR-030: Turn on / Turn off / I've confirmed it; a DELETE -> POST loop would mint a new address each time."""
    lim = security.match_limit("POST", "/api/alerts/inbox")
    assert lim is not None and (lim.max_hits, lim.window_s) == (30, 3600.0)


# ------------------------------------------------------------------------------------------------ client IP


def _req(headers, peer=("192.0.2.50", 1234)):
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(k.encode(), v.encode()) for k, v in headers],
            "client": peer,
        }
    )


def test_client_ip_ignores_x_forwarded_for():
    assert client_ip(_req([("x-forwarded-for", "198.51.100.1")])) == "192.0.2.50"
    assert client_ip(_req([("x-vercel-forwarded-for", "203.0.113.7, 10.0.0.1")])) == "203.0.113.7"
    assert client_ip(_req([("x-vercel-forwarded-for", " ")])) == "192.0.2.50"


# ------------------------------------------------------------------------------------------------ errors


def test_server_error_page_has_no_stack_trace(app):
    @app.get("/api/__boom")
    def boom():
        raise RuntimeError("secret-internal-detail")

    @app.get("/__boom")
    def boom_page():
        raise RuntimeError("secret-internal-detail")

    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as c:
        for path in ("/api/__boom", "/__boom"):
            r = c.get(path)
            assert r.status_code == 500
            assert "secret-internal-detail" not in r.text and "Traceback" not in r.text


# ------------------------------------------------------------------------------------------------ body size


def test_oversized_json_body_refused_before_parsing(client):
    big = b'{"url": "https://careers.example.org/' + b"a" * (2 * 1024 * 1024) + b'"}'
    r = client.post("/api/paste", content=big, headers={"Content-Type": "application/json"})
    assert r.status_code == 413 and r.json()["error"] == "too_large"


def test_oversized_chunked_body_refused(client):
    def chunks():
        for _ in range(40):
            yield b"x" * 65536  # 2.5 MB, no Content-Length

    from joblens.profile import store

    token, _sid = store.new_guest_session(client.app.state.db)
    client.cookies.set("jl_sid", token)  # a session, so the handler gets as far as reading the body
    r = client.post("/api/paste", content=chunks(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_body_caps_per_route():
    assert security.body_limit("/api/profile", 5) == 5 * 1024 * 1024 + 64 * 1024
    assert security.body_limit("/start", 5) == 5 * 1024 * 1024 + 64 * 1024
    assert security.body_limit("/api/ext/jobs", 5) == 4 * 1024 * 1024
    assert security.body_limit("/api/alerts/import", 5) > 2 * 1024 * 1024
    assert security.body_limit("/api/paste", 5) == 1024 * 1024


def test_extension_batch_under_cap_reaches_validation(client):
    r = client.post(
        "/api/ext/jobs",
        content=b'{"platform": "linkedin", "jobs": [], "pad": "' + b"x" * (2 * 1024 * 1024) + b'"}',
        headers={"Content-Type": "application/json", "Authorization": "Bearer fictional"},
    )
    assert r.status_code in (401, 422)


# ------------------------------------------------------------------------------------------------ misc


def test_weak_hashes_are_marked_non_security_and_fingerprints_unchanged():
    """bandit B324: SHA-1 is only a dedupe key. usedforsecurity=False must not change existing fingerprints."""
    from joblens.ingest.normalize import fingerprint

    root = Path(__file__).resolve().parent.parent / "joblens"
    for f in root.rglob("*.py"):
        for m in re.finditer(r"hashlib\.(sha1|md5)\(([^\n]*)", f.read_text(encoding="utf-8")):
            assert "usedforsecurity=False" in m.group(2), f"{f.name}: {m.group(0)}"
    fp = fingerprint("Fictional Payments Co", "Senior Backend Engineer", "Austin", "US", "onsite")
    assert fp == "6347be2440ba16d16d3b1bd8abf42b5f2393c718"  # value before the change (HEAD 9133a15)


def test_session_cookie_flags_on_upload_and_logout(client):
    text = (
        "FICTIONAL resume. Senior Backend Engineer, Python, PostgreSQL, Kafka, AWS. Eight years. " * 3
    ).encode()
    r = client.post("/api/profile", files={"file": ("fictional.txt", text, "text/plain")})
    assert r.status_code == 201, r.text
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("jl_sid=")
    low = cookie.lower()
    assert "httponly" in low and "secure" in low and "samesite=lax" in low and "path=/" in low
    assert "domain=" not in low  # host-only (DR-002)
    token = cookie.split(";", 1)[0].split("=", 1)[1]
    row = client.app.state.db.execute("SELECT COUNT(*) FROM sessions WHERE id = ?", (token,)).fetchone()
    assert row[0] == 0  # the DB keeps sha256(token), never the cookie value
