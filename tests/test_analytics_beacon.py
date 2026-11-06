"""PostHog task B6: the same-origin UX beacon (`POST /api/ux`) and the browser hooks in app.js and the templates.

The beacon carries the four actions only the browser sees (spec 6.1): apply_clicked, bullets_copied,
signin_prompt_opened, extension_downloaded. An allow-list of event names and of property keys and value types; anything
else is dropped, and the answer is always 204. The distinct id comes from the cookie only. Fictional data only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from joblens.analytics import identity
from joblens.config import Settings
from joblens.main import create_app
from joblens.profile import store
from joblens.web import view
from joblens.web.router import templates
from tests.test_web_pages import env  # noqa: F401 - pytest fixture

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "joblens" / "web" / "static"
TEMPLATES = ROOT / "joblens" / "web" / "templates"
SAME_ORIGIN = {"Origin": "https://testserver", "Sec-Fetch-Site": "same-origin"}
HX = {"HX-Request": "true"}


@pytest.fixture
def beacon(tmp_path, ph_events):
    settings = Settings(
        PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=tmp_path / "ux.db", JOBLENS_LLM_ENABLED=False
    )
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        yield c, ph_events


def _guest(client) -> str:
    token, sid = store.new_guest_session(client.app.state.db)
    client.cookies.set("jl_sid", token)
    return sid


def _post(client, body, headers=SAME_ORIGIN):
    raw = body if isinstance(body, str | bytes) else json.dumps(body)
    return client.post("/api/ux", content=raw, headers={"Content-Type": "application/json", **headers})


# ---------------------------------------------------------------------------------------------------- endpoint


def test_allowed_beacon_is_recorded_with_the_session_id(beacon):
    client, rec = beacon
    sid = _guest(client)
    props = {"job_id": 42, "from": "pane", "fit_state": "checked", "score": 77}
    r = _post(client, {"e": "apply_clicked", "p": props})
    assert r.status_code == 204 and r.content == b""
    (ev,) = rec.by("apply_clicked")
    assert ev["distinct_id"] == identity.guest_id(sid)
    p = ev["properties"]
    assert {k: p[k] for k in props} == props
    assert p["app"] == "joblens" and p["signed_in"] is False and p["$process_person_profile"] is False
    assert p.get("$session_id") and "$ip" in p and "$raw_user_agent" in p

    for e, given in [
        ("bullets_copied", {"count": 3}),
        ("signin_prompt_opened", {"reason": "limit", "page": "fit"}),
        # activation R4: Save without a session opens the popup with data-signin-reason="save-signin"
        ("signin_prompt_opened", {"reason": "save_signin", "page": "job"}),
        ("extension_downloaded", {}),
    ]:
        assert _post(client, {"e": e, "p": given}).status_code == 204
        (got,) = rec.by(e)
        assert got["distinct_id"] == identity.guest_id(sid)
        assert {k: got["properties"][k] for k in given} == given
        rec.events.clear()


def test_beacon_without_a_session_uses_the_visitor_id(beacon):
    client, rec = beacon
    assert _post(client, {"e": "extension_downloaded", "p": {}}).status_code == 204
    (ev,) = rec.by("extension_downloaded")
    assert re.fullmatch(r"v_[0-9a-f]{16}", ev["distinct_id"])


def test_unknown_event_or_keys_are_dropped_with_204(beacon):
    client, rec = beacon
    _guest(client)
    for body in [
        {"e": "page_scrolled", "p": {}},
        {"e": "$identify", "p": {"distinct_id": "u_fictional"}},
        {"e": "$pageview", "p": {}},
        {"e": ["apply_clicked"], "p": {}},
        {"p": {"count": 1}},
        [1, 2, 3],
        "not json at all {",
        b"\xff\xfe\x00",
        {"e": "bullets_copied", "p": "count=3"},
    ]:
        r = _post(client, body)
        assert r.status_code == 204, body
    assert rec.events == []

    # an allowed event keeps only its allowed keys with the right types and values
    r = _post(
        client,
        {
            "e": "apply_clicked",
            "p": {
                "job_id": "42",  # a string, not an int
                "from": "elsewhere",  # not in the enum
                "fit_state": "estimate",
                "score": 101,  # out of range
                "url": "https://example.com/apply?ref=fictional@example.com",
                "distinct_id": "u_fictional",
                "email": "fictional@example.com",
            },
        },
    )
    assert r.status_code == 204
    (ev,) = rec.by("apply_clicked")
    p = ev["properties"]
    assert p["fit_state"] == "estimate"
    for dropped in ("job_id", "from", "score", "url", "distinct_id", "email"):
        assert dropped not in p
    assert ev["distinct_id"] != "u_fictional"
    assert "fictional@example.com" not in json.dumps(ev)

    rec.events.clear()
    _post(client, {"e": "bullets_copied", "p": {"count": True}})  # a bool is not an int
    _post(client, {"e": "bullets_copied", "p": {"count": 51}})
    _post(client, {"e": "signin_prompt_opened", "p": {"reason": "bribe", "page": "nowhere"}})
    _post(client, {"e": "extension_downloaded", "p": {"version": "9.9.9"}})
    assert [e["event"] for e in rec.events] == [
        "bullets_copied",
        "bullets_copied",
        "signin_prompt_opened",
        "extension_downloaded",
    ]
    for e in rec.events:
        assert not ({"count", "reason", "page", "version"} & set(e["properties"]))


def test_oversized_beacon_is_dropped(beacon):
    client, rec = beacon
    big = {"e": "extension_downloaded", "p": {}, "pad": "x" * 10_000}
    assert _post(client, big).status_code == 204
    assert rec.events == []


def test_cross_site_beacon_is_refused_403(beacon):
    client, rec = beacon
    _guest(client)
    body = {"e": "extension_downloaded", "p": {}}
    for headers in (
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        {"Origin": "https://evil.example"},
    ):
        r = _post(client, body, headers)
        assert r.status_code == 403, headers
    assert rec.events == []


def test_beacon_rate_limit_429_after_120(beacon):
    client, rec = beacon
    body = {"e": "extension_downloaded", "p": {}}
    ip = {"X-Vercel-Forwarded-For": "203.0.113.66"}
    for i in range(120):
        assert _post(client, body, {**SAME_ORIGIN, **ip}).status_code == 204, i
    r = _post(client, body, {**SAME_ORIGIN, **ip})
    assert r.status_code == 429 and r.headers.get("retry-after")
    assert len(rec.by("extension_downloaded")) == 120
    # another IP has its own budget
    assert _post(client, body, {**SAME_ORIGIN, "X-Vercel-Forwarded-For": "203.0.113.67"}).status_code == 204


def test_beacon_answers_204_with_analytics_off(tmp_path):
    settings = Settings(
        PUBLIC_BASE_URL="https://joblens.club/",
        JOBLENS_DB_PATH=tmp_path / "off.db",
        JOBLENS_LLM_ENABLED=False,
    )
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        assert _post(c, {"e": "extension_downloaded", "p": {}}).status_code == 204


# ---------------------------------------------------------------------------------------------------- templates


def _apply_link(html: str) -> dict[str, str]:
    tag = re.search(r'<a\b[^>]*data-ux="apply_clicked"[^>]*>', html)
    assert tag, "an Apply link with data-ux"
    attrs = dict(re.findall(r'\b(data-ux[\w-]*)="([^"]*)"', tag.group(0)))
    assert "Apply on the original site" in html[tag.end() : tag.end() + 80]
    return attrs


def _check_attrs(attrs: dict[str, str], job_id: int, where: str) -> None:
    assert attrs["data-ux"] == "apply_clicked"
    assert attrs["data-ux-job-id"] == str(job_id)
    assert attrs["data-ux-from"] == where
    assert attrs["data-ux-fit-state"] in {"estimate", "checked", "none"}
    if attrs["data-ux-fit-state"] != "none":
        assert re.fullmatch(r"\d{1,3}", attrs["data-ux-score"]) and 0 <= int(attrs["data-ux-score"]) <= 100


def test_apply_links_carry_ux_attributes(env):  # noqa: F811
    client, pid = env
    feed = client.get(f"/p/{pid}/feed").text
    job_id = int(re.search(r'href="/jobs/(\d+)\?p=', feed).group(1))

    page = client.get(f"/jobs/{job_id}?p={pid}").text
    attrs = _apply_link(page)
    _check_attrs(attrs, job_id, "job_page")
    assert attrs["data-ux-fit-state"] == "estimate"  # the env fixture has no deep check

    pane = client.get(f"/jobs/{job_id}/pane?p={pid}", headers=HX).text
    _check_attrs(_apply_link(pane), job_id, "pane")

    job = {
        "id": 7,
        "title": "Fictional PM",
        "company_name": "Fictional Co",
        "apply_url": "https://example.com/apply",
        "sources": [],
    }
    report = templates.env.get_template("fit_report.html").render(
        start=False,
        rep={"id": "r1", "job_id": 7, "note": "", "title": "Fictional PM", "company": "Fictional Co"},
        job=job,
        st="done",
        active=False,
        fit={"score": 64, "capped": False, "must_gaps": [], "requirements": []},
        mv=None,
        tailoring=None,
        stage2={},
        trial_blocked=False,
        trial_note="",
        providers=[],
        fallback_note="",
        resume_label="your resume",
        next_url="/fit/r1",
        saved_status=None,
        saved_note=None,
        trial={"is_guest": True, "remaining": 3},
        settings=SimpleNamespace(absolute_url=lambda p: "https://joblens.club" + p),
        canonical="",
        og_image="",
        view=view,
        page="fit",
    )
    attrs = _apply_link(report)
    _check_attrs(attrs, 7, "fit_report")


def test_copy_and_extension_links_carry_ux_attributes(env):  # noqa: F811
    body = (TEMPLATES / "partials" / "fit_report_body.html").read_text()
    # The copy button's own markup is pinned by test_redesign_report, so its row carries the attributes; app.js counts
    # a click on a [data-ux] container only when it lands on a link or button inside it.
    row = re.search(r'<div class="bullet-actions"[^>]*>\s*<button[^>]*data-copy-bullets', body).group(0)
    assert 'data-ux="bullets_copied"' in row and 'data-ux-count="{{ n_ok }}"' in row
    client, _pid = env
    html = client.get("/connect").text
    link = re.search(r'<a\b[^>]*href="/static/extension/joblens-extension-[^"]*"[^>]*>', html).group(0)
    assert 'data-ux="extension_downloaded"' in link


def test_app_js_has_beacon_and_templates_stay_inline_script_free():
    js = (STATIC / "app.js").read_text()
    marker = "/* ===== analytics beacon ===== */"
    assert js.count(marker) == 1
    block = js.split(marker, 1)[1].split("function init(root)", 1)[0]
    assert js.index(marker) < js.index("function init(root)")
    assert 'navigator.sendBeacon("/api/ux"' in block and "new Blob(" in block and "application/json" in block
    assert "keepalive: true" in block
    assert "[data-ux]" in block and "data-ux-" in block
    assert '[data-signin], a[href^=\\"/signin\\"]' in block or '[data-signin], a[href^="/signin"]' in block
    assert "signin-dialog" in block and "showModal" in block and "signin_prompt_opened" in block
    assert "data-signin-reason" in block and "page-" in block
    assert block.count("}, true);") >= 2  # both listeners run in the capture phase
    assert "eval(" not in block and "innerHTML" not in block
    for f in TEMPLATES.rglob("*.html"):
        text = f.read_text()
        for tag in re.findall(r"<script\b[^>]*>", text, flags=re.I):
            assert "src=" in tag or "application/ld+json" in tag, f"inline <script> in {f.name}"
        assert not re.search(r"<[^>]+\son[a-z]+\s*=", text, flags=re.I), f"inline on*= handler in {f.name}"
