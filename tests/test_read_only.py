"""B7 read-only maintenance mode (docs/superpowers/plans/2026-10-31-plan-b-aws-production.md): during the cutover from
the Oracle VM to AWS, JOBLENS_READ_ONLY=true keeps browsing up while every write is refused with a 503 and
Retry-After: 600. Unsafe methods (POST/PUT/PATCH/DELETE) on any path and sign-in (GET /auth/login/*,
/auth/callback/*) are refused; other GETs and /healthz work. The origin-key 403 still comes first."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app

COPY = (
    "JobLens is moving to a new server. Browsing works; uploads, saves and sign-in are back in a few minutes."
)
KEY = "fictional-origin-key-R3aD0nLyX9pL4vN8rT1wY6bC3dF5h"
HEADER = "X-JobLens-Origin-Key"
CLOUDFRONT = ("203.0.113.41", 41000)  # TEST-NET-3, not loopback

# (method, path): pages, API routes, the extension API (CSRF exempt), auth, uploads.
WRITES = [
    ("POST", "/start"),
    ("POST", "/api/profile"),
    ("POST", "/api/paste"),
    ("POST", "/api/ext/jobs"),
    ("POST", "/auth/logout"),
    ("PUT", "/api/profile/1"),
    ("PATCH", "/api/profile/1"),
    ("DELETE", "/api/profile/1"),
    ("DELETE", "/p/1/feed"),
]
SIGN_IN = ["/auth/login/google", "/auth/login/github", "/auth/callback/google", "/auth/callback/linkedin"]
READS = ["/", "/start", "/api/auth/providers", "/healthz"]


def _client(tmp_path, read_only, origin_key=None, peer=("testclient", 50000)) -> TestClient:
    settings = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/",
        JOBLENS_DB_PATH=tmp_path / "ro.db",
        JOBLENS_LLM_ENABLED=False,
        JOBLENS_READ_ONLY=read_only,
        JOBLENS_ORIGIN_KEY=origin_key,
    )
    return TestClient(
        create_app(settings), base_url="https://testserver", client=peer, follow_redirects=False
    )


@pytest.fixture
def ro(tmp_path):
    with _client(tmp_path, True) as c:
        yield c


def _assert_maintenance(r, *, api: bool):
    assert r.status_code == 503, (r.request.method, r.request.url, r.status_code)
    assert r.headers["retry-after"] == "600"
    assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store"
    if api:
        assert r.headers["content-type"].startswith("application/json")
        assert r.json() == {"error": "read_only", "detail": COPY}
    else:
        assert r.headers["content-type"].startswith("text/html")
        assert COPY in r.text


# ------------------------------------------------------------------------------------------------ settings


def test_default_off(monkeypatch):
    monkeypatch.delenv("JOBLENS_READ_ONLY", raising=False)
    assert Settings(_env_file=None).read_only is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("true", True),
        ("1", True),
        ("yes", True),
        ("on", True),
        ("false", False),
        ("0", False),
        ("off", False),
    ],
)
def test_env_var_parses_as_bool(monkeypatch, raw, expected):
    monkeypatch.setenv("JOBLENS_READ_ONLY", raw)
    assert Settings(_env_file=None).read_only is expected


@pytest.mark.parametrize("raw", ["", "  "], ids=["empty", "blank"])
def test_blank_env_var_is_off(monkeypatch, raw):
    """`JOBLENS_READ_ONLY=` in an .env is off, not a startup crash (like a blank JOBLENS_ORIGIN_KEY)."""
    monkeypatch.setenv("JOBLENS_READ_ONLY", raw)
    assert Settings(_env_file=None).read_only is False


# ------------------------------------------------------------------------------------------------ read-only on


@pytest.mark.parametrize(("method", "path"), WRITES, ids=[f"{m} {p}" for m, p in WRITES])
def test_unsafe_methods_503(ro, method, path):
    r = ro.request(method, path, content=b"{}", headers={"content-type": "application/json"})
    _assert_maintenance(r, api=path.startswith("/api/"))


@pytest.mark.parametrize("path", SIGN_IN)
def test_sign_in_503(ro, path):
    _assert_maintenance(ro.get(path, params={"code": "x", "state": "y"}), api=False)


@pytest.mark.parametrize("path", READS)
def test_reads_work(ro, path):
    r = ro.get(path)
    assert r.status_code == 200, path
    assert "retry-after" not in r.headers


def test_head_and_options_are_not_refused(ro):
    # The routes answer these as they always do (GET-only routes give 405); read-only mode adds no 503.
    for r in (ro.head("/"), ro.options("/"), ro.head("/healthz")):
        assert r.status_code != 503 and "retry-after" not in r.headers


def test_healthz_reports_read_only(ro):
    body = ro.get("/healthz").json()
    assert body["status"] == "ok" and body["read_only"] is True


def test_refused_before_csrf_rate_limits_and_body(ro):
    """A refused write never reads a body (no 413), never consumes rate-limit budget, and wins over the CSRF 403."""
    cross = ro.post("/start", headers={"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"})
    _assert_maintenance(cross, api=False)
    big = ro.post("/api/paste", headers={"content-length": str(50 * 1024 * 1024)}, content=b"")
    _assert_maintenance(big, api=True)
    for _ in range(70):  # over the paste limit (60/hour)
        assert ro.post("/api/paste", json={"text": "x"}).status_code == 503
    assert ro.app.state.rate_limiter._hits == {}


def test_html_vs_json_split_follows_refuse(ro):
    """Same split as the other refusals: /api/* is JSON; a page answers JSON only to a JSON-only Accept header."""
    _assert_maintenance(ro.post("/start", headers={"accept": "text/html"}), api=False)
    _assert_maintenance(ro.post("/api/paste", headers={"accept": "text/html"}), api=True)


# ------------------------------------------------------------------------------------------------ read-only off


def test_off_leaves_behaviour_unchanged(tmp_path):
    with _client(tmp_path, False) as c:
        for method, path in WRITES:
            r = c.request(method, path, content=b"{}", headers={"content-type": "application/json"})
            assert r.status_code != 503 and "retry-after" not in r.headers, (method, path, r.status_code)
        for path in SIGN_IN:
            assert c.get(path).status_code != 503, path
        for path in READS:
            assert c.get(path).status_code == 200, path
        assert "read_only" not in c.get("/healthz").json()


# ------------------------------------------------------------------------------------------------ origin key first


def test_origin_key_403_takes_precedence(tmp_path):
    with _client(tmp_path, True, origin_key=KEY, peer=CLOUDFRONT) as c:
        for method, path in WRITES[:3]:
            r = c.request(method, path)
            assert r.status_code == 403, (method, path)
            assert "retry-after" not in r.headers
        assert c.get("/auth/login/google").status_code == 403
        # With the right key the request reaches the read-only check.
        _assert_maintenance(c.post("/start", headers={HEADER: KEY}), api=False)
        assert c.get("/", headers={HEADER: KEY}).status_code == 200
