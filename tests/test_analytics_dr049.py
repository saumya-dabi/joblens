"""DR-049: analytics that a funnel can be read from. Events reach PostHog before a serverless function freezes, the
release tag names the deployed commit, the browser confirms a real visit (`page_ready`) and a picked resume file
(`resume_file_chosen`), pageviews carry `server_ms` and `cold`, deep checks carry their score bands, and a sign-in
start says whether it came from a JobLens page. Fictional data only."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

import joblens
from joblens import analytics
from joblens.auth import api as auth_api
from joblens.config import Settings
from joblens.main import create_app
from joblens.match import rerank_jobs

ROOT = Path(__file__).resolve().parents[1]
SAME_ORIGIN = {
    "Origin": "https://testserver",
    "Sec-Fetch-Site": "same-origin",
    "Content-Type": "application/json",
}


@pytest.fixture
def app_client(tmp_path, ph_events):
    settings = Settings(
        PUBLIC_BASE_URL="https://joblens.club/",
        JOBLENS_DB_PATH=tmp_path / "dr049.db",
        JOBLENS_LLM_ENABLED=False,
    )
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        yield c, ph_events


# ------------------------------------------------------------------------------------------------ release tag


def test_release_comes_from_env_then_the_build_stamp(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBLENS_RELEASE", "abc1234")
    assert analytics._release() == "abc1234"
    monkeypatch.delenv("JOBLENS_RELEASE")
    pkg = tmp_path / "joblens"
    pkg.mkdir()
    (pkg / "RELEASE").write_text("def5678\n", encoding="utf-8")
    monkeypatch.setattr(joblens, "__file__", str(pkg / "__init__.py"))
    assert analytics._release() == "def5678"
    (pkg / "RELEASE").unlink()
    assert analytics._release() == "dev"


# ------------------------------------------------------------------------------------------------ flush


def test_flush_sends_the_queue_of_an_owned_client_and_never_raises(monkeypatch):
    calls = []

    class Client:
        def flush(self):
            calls.append(1)

    class Broken:
        def flush(self):
            raise RuntimeError("network down")

    monkeypatch.setattr(analytics, "_ph", Client())
    monkeypatch.setattr(analytics, "_owned", True)
    analytics.flush(1.0)
    assert calls == [1]
    monkeypatch.setattr(analytics, "_ph", Broken())
    analytics.flush(1.0)  # no exception
    monkeypatch.setattr(analytics, "_owned", False)
    monkeypatch.setattr(analytics, "_ph", Client())
    analytics.flush(1.0)  # a test client (installed with `use`) is left alone
    assert calls == [1]


def test_flush_runs_after_each_response_only_when_switched_on(tmp_path, ph_events, monkeypatch):
    flushed = []
    monkeypatch.setattr(analytics, "flush", lambda *a, **k: flushed.append(1))
    for on, expected in ((False, 0), (True, 2)):
        flushed.clear()
        settings = Settings(
            PUBLIC_BASE_URL="https://joblens.club/",
            JOBLENS_DB_PATH=tmp_path / f"flush-{on}.db",
            JOBLENS_LLM_ENABLED=False,
            JOBLENS_ANALYTICS_FLUSH=on,
        )
        with TestClient(create_app(settings), base_url="https://testserver") as c:
            assert c.get("/privacy").status_code == 200
            assert (
                c.post(
                    "/api/ux", content=json.dumps({"e": "page_ready", "p": {}}), headers=SAME_ORIGIN
                ).status_code
                == 204
            )
        assert len(flushed) == expected


# ------------------------------------------------------------------------------------------------ pageview timing


def test_pageview_carries_server_ms_and_cold_on_the_first_request_only(app_client):
    client, rec = app_client
    client.get("/privacy")
    client.get("/terms")
    first, second = rec.by("$pageview")[-2:]
    assert isinstance(first["properties"]["server_ms"], int) and first["properties"]["server_ms"] >= 0
    assert second["properties"]["cold"] is False
    # the lifespan's own start-up may have served nothing yet, so the first page in this app is the cold one
    assert rec.by("$pageview")[0]["properties"]["cold"] is True


# ------------------------------------------------------------------------------------------------ beacons


def _ux(client, event, props):
    return client.post("/api/ux", content=json.dumps({"e": event, "p": props}), headers=SAME_ORIGIN)


def test_page_ready_and_resume_file_chosen_are_recorded_with_allowed_values_only(app_client):
    client, rec = app_client
    assert _ux(client, "page_ready", {"page": "home"}).status_code == 204
    (ready,) = rec.by("page_ready")
    assert ready["properties"]["page"] == "home"

    assert (
        _ux(
            client, "resume_file_chosen", {"page": "home", "kind": "pdf", "ok": True, "too_big": False}
        ).status_code
        == 204
    )
    (chosen,) = rec.by("resume_file_chosen")
    p = chosen["properties"]
    assert (p["page"], p["kind"], p["ok"], p["too_big"]) == ("home", "pdf", True, False)

    rec.events.clear()
    bad = {"page": "nowhere", "kind": "exe", "ok": "yes", "too_big": 1, "name": "cv-of-a-person.pdf"}
    assert _ux(client, "resume_file_chosen", bad).status_code == 204
    (dropped,) = rec.by("resume_file_chosen")
    assert not {"page", "kind", "ok", "too_big", "name"} & set(dropped["properties"])


def test_app_js_sends_page_ready_once_per_tab_and_never_the_file_name():
    js = (ROOT / "joblens" / "web" / "static" / "app.js").read_text()
    block = js.split("/* ===== analytics beacon ===== */", 1)[1].split(
        "/* ===== end analytics beacon ===== */", 1
    )[0]
    assert 'ux("page_ready"' in block and 'sessionStorage.getItem("jl_ready")' in block
    assert 'ux("resume_file_chosen"' in block
    chosen = block.split('ux("resume_file_chosen"', 1)[1].split(");", 1)[0]
    assert "f.name" not in chosen and "f.size" not in chosen


# ------------------------------------------------------------------------------------------------ deep-check bands


def test_band_props_count_ai_scores_by_band_with_the_median():
    results = {
        "1": {"source": "llm", "score": 82, "band": "High"},
        "2": {"source": "llm", "score": 55, "band": "Medium"},
        "3": {"source": "llm", "score": 30, "band": "Low"},
        "4": {"source": "llm", "score": 41, "band": "Low"},
        "5": {"source": "rules", "score": 90, "band": "High"},  # an estimate, not a check
        "6": "malformed",
    }
    assert rerank_jobs._band_props(results) == {
        "band_high": 1, "band_medium": 1, "band_low": 2, "score_median": 48,
    }  # fmt: skip
    assert rerank_jobs._band_props({}) == {"band_high": 0, "band_medium": 0, "band_low": 0}


# ------------------------------------------------------------------------------------------------ sign-in source


def _request(referer: str | None) -> Request:
    headers = [(b"referer", referer.encode())] if referer else []
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/auth/login/google",
            "headers": headers,
            "query_string": b"",
        }
    )


def test_signin_from_page_is_true_only_for_a_same_site_referer():
    settings = SimpleNamespace(public_base_url="https://joblens.club/")
    assert auth_api._same_site_referer(_request("https://joblens.club/jobs/42"), settings) is True
    assert auth_api._same_site_referer(_request("https://www.joblens.club/"), settings) is True
    assert auth_api._same_site_referer(_request("https://elsewhere.example/joblens.club"), settings) is False
    assert auth_api._same_site_referer(_request(None), settings) is False
