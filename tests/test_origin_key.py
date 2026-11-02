"""B4 origin lock (docs/superpowers/plans/2026-10-31-plan-b-aws-production.md): CloudFront adds the secret header
X-JobLens-Origin-Key to every request it forwards to the EC2 origin. With JOBLENS_ORIGIN_KEY set, the app refuses
(403) every request that does not carry the matching header, except from a loopback socket peer (health checks and
local tools on the instance). Fictional key values only."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.logging import JsonFormatter
from joblens.main import create_app

KEY = "fictional-origin-key-Q7mZ2xK9pL4vN8rT1wY6bC3dF5hJ"  # url-safe, like the operator's generated key
HEADER = "X-JobLens-Origin-Key"
CLOUDFRONT = ("203.0.113.40", 41000)  # TEST-NET-3 stand-in for a CloudFront origin-facing address
PATHS = ("/", "/api/auth/providers", "/healthz")  # a page, an API route, the health check


def _client(tmp_path, origin_key, peer=CLOUDFRONT) -> TestClient:
    settings = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/",
        JOBLENS_DB_PATH=tmp_path / "origin.db",
        JOBLENS_LLM_ENABLED=False,
        JOBLENS_ORIGIN_KEY=origin_key,
    )
    return TestClient(create_app(settings), base_url="https://testserver", client=peer)


@pytest.fixture
def locked(tmp_path):
    """The app with an origin key set, reached from a CloudFront address (not loopback)."""
    with _client(tmp_path, KEY) as c:
        yield c


@pytest.mark.parametrize("origin_key", [None, "", "   "], ids=["unset", "empty", "blank"])
def test_no_key_configured_allows_all(tmp_path, origin_key):
    with _client(tmp_path, origin_key) as c:
        for path in PATHS:
            assert c.get(path).status_code == 200, path
            assert c.get(path, headers={HEADER: "anything"}).status_code == 200, path
    with _client(
        tmp_path, KEY
    ) as c:  # control: the same request from the same peer is refused once a key is set
        assert c.get("/healthz").status_code == 403


WRONG_KEYS = {
    "missing": None,
    "empty": "",
    "prefix": KEY[:-1],
    "longer": KEY + "x",
    "case": KEY.swapcase(),
    "last-char": KEY[:-1] + "x",
    "non-ascii": b"\xff\xfe" + KEY.encode(),  # latin-1 bytes in the header: a 403, never a 500
}


@pytest.mark.parametrize("presented", WRONG_KEYS.values(), ids=WRONG_KEYS.keys())
def test_wrong_or_missing_key_403(locked, presented):
    headers = {} if presented is None else {HEADER: presented}
    api = locked.get("/api/auth/providers", headers=headers)
    assert api.status_code == 403 and api.json()["error"] == "origin_key"
    page = locked.get("/", headers=headers)
    assert page.status_code == 403 and page.headers["content-type"].startswith("text/html")
    health = locked.get("/healthz", headers=headers)
    assert health.status_code == 403
    for r in (api, page, health):
        assert KEY not in r.text  # never echoes the configured key ...
        if isinstance(presented, str) and presented:
            assert presented not in r.text  # ... or the presented header
        assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("configured", [KEY, f"  {KEY}\n"], ids=["exact", "padded"])
def test_right_key_200(tmp_path, configured):
    with _client(tmp_path, configured) as c:
        for path in PATHS:
            assert c.get(path).status_code == 403, path  # control: the lock is on
            assert c.get(path, headers={HEADER: KEY}).status_code == 200, path


@pytest.mark.parametrize("host", ["127.0.0.1", "::1"])
def test_loopback_bypasses_key(tmp_path, host):
    with _client(tmp_path, KEY, peer=(host, 50000)) as local:
        for path in PATHS:
            assert local.get(path).status_code == 200, path
    with _client(tmp_path, KEY) as remote:  # control: the same app from a CloudFront address needs the key
        assert remote.get("/healthz").status_code == 403


@pytest.mark.parametrize(
    "header,value",
    [
        ("X-Vercel-Forwarded-For", "127.0.0.1"),
        ("X-Vercel-Forwarded-For", "::1"),
        ("X-Forwarded-For", "127.0.0.1"),
    ],
)
def test_forwarded_loopback_claim_needs_key(locked, header, value):
    """Only the socket peer counts: client_ip() trusts X-Vercel-Forwarded-For, which any caller can send."""
    assert locked.get("/healthz", headers={header: value}).status_code == 403


def test_key_not_logged(locked, caplog):
    wrong = "fictional-wrong-key-Hn4Rt8Wq2Zp6Lx0Vb3Mc7Kd1Fs5G"
    with caplog.at_level(logging.DEBUG):
        assert locked.get("/api/auth/providers", headers={HEADER: KEY}).status_code == 200
        assert locked.get("/api/auth/providers", headers={HEADER: wrong}).status_code == 403
        assert locked.get("/", headers={HEADER: wrong}).status_code == 403
    requests = [r for r in caplog.records if r.name == "joblens.api" and r.getMessage() == "request"]
    # the refusals reach the request log too, so the key check below has teeth
    assert [r.status for r in requests] == [200, 403, 403]
    lines = [JsonFormatter().format(r) for r in caplog.records]  # the JSON lines journald keeps
    assert [line for line in lines if KEY in line or wrong in line] == []
