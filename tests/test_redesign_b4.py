"""Redesign fix Batch 4 (audit RA-23, RA-25, RA-28, RA-30 and the LinkedIn sign-in rule): connect brand marks and
storage copy, closed postings in neutral styles, the deep-check bar's countdown and running count, the copy button.
Fictional data only."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings, get_settings
from joblens.main import create_app
from joblens.web import stats as web_stats
from joblens.web.router import templates
from tests.test_redesign_feed_cards import chrome  # noqa: F401 - pytest fixture

STATIC = Path(__file__).resolve().parents[1] / "joblens" / "web" / "static"
GOOGLE_COLOURS = ("#4285F4", "#34A853", "#FBBC05", "#EA4335")


def _connect(tmp_path, **creds) -> str:
    get_settings.cache_clear()
    web_stats.clear()
    settings = Settings(PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=tmp_path / "c.db", **creds)
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        html = c.get("/connect").text
    get_settings.cache_clear()
    return html.split('<main id="main"', 1)[1].split("</main>", 1)[0]


def _dialog(tmp_path, **creds) -> str:
    """v3: the provider buttons live in the sign-in popup (on every guest page), no longer on the /connect card."""
    get_settings.cache_clear()
    web_stats.clear()
    settings = Settings(PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=tmp_path / "c.db", **creds)
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        html = c.get("/connect").text
    get_settings.cache_clear()
    return re.search(r'<dialog id="signin-dialog".*?</dialog>', html, re.S).group(0)


ALL = {
    "JOBLENS_GOOGLE_CLIENT_ID": "g-id", "JOBLENS_GOOGLE_CLIENT_SECRET": "g-secret",
    "JOBLENS_GITHUB_CLIENT_ID": "h-id", "JOBLENS_GITHUB_CLIENT_SECRET": "h-secret",
    "JOBLENS_LINKEDIN_CLIENT_ID": "l-id", "JOBLENS_LINKEDIN_CLIENT_SECRET": "l-secret",
}  # fmt: skip


def _provider_button(main: str, pid: str) -> str | None:
    m = re.search(rf'<a class="btn btn-provider btn-{pid}" href="/auth/login/{pid}\?next=/connect" data-provider="{pid}">(.*?)</a>',
                  main, re.S)  # fmt: skip
    return m.group(1) if m else None


def test_connect_provider_buttons_carry_inline_brand_marks(tmp_path):
    main = _dialog(tmp_path, **ALL)
    for pid, name in (("google", "Google"), ("github", "GitHub"), ("linkedin", "LinkedIn")):
        btn = _provider_button(main, pid)
        assert btn, pid
        svg = re.search(
            r'<svg class="pmark pmark-' + pid + r'"[^>]*aria-hidden="true"[^>]*>.*?</svg>', btn, re.S
        )
        assert svg, f"{pid}: inline svg mark"
        assert "http" not in svg.group(0).replace('xmlns="http://www.w3.org/2000/svg"', ""), (
            pid
        )  # no external URL
        assert f"Continue with {name}" in btn  # v3 R1
    google = re.search(r'<svg class="pmark pmark-google".*?</svg>', main, re.S).group(0)
    for colour in GOOGLE_COLOURS:  # Google's multicolour G (sign-in branding guidelines)
        assert colour.lower() in google.lower(), colour
    assert "coming soon" not in main.lower()


@pytest.mark.parametrize("configured", [True, False])
def test_linkedin_sign_in_shows_iff_configured(tmp_path, configured):
    creds = dict(ALL) if configured else {k: v for k, v in ALL.items() if "LINKEDIN" not in k}
    main = _dialog(tmp_path, **creds)
    assert (_provider_button(main, "linkedin") is not None) is configured
    assert ("/auth/login/linkedin" in main) is configured
    soon = re.search(r'<span class="btn btn-provider btn-linkedin btn-soon" aria-disabled="true">(.*?)</span>\s*</li>',
                     main, re.S)  # fmt: skip
    assert (soon is not None) is (not configured)
    if soon:
        assert "Continue with LinkedIn" in soon.group(1) and "coming soon" in soon.group(1).lower()
    assert _provider_button(main, "google") and _provider_button(main, "github")


def test_connect_storage_copy_credits_joblens_not_the_provider(tmp_path):
    main = _connect(
        tmp_path, **ALL, JOBLENS_GMAIL_CONNECT="1"
    )  # the Gmail card exists only with the flag (DR-029)
    assert (
        "JobLens keeps the email and name your provider shares (and an encrypted read-only token if you connect "
        "Gmail alerts)." in main
    )
    assert "Google stores your email" not in main and "GitHub stores" not in main
    low = main.lower()
    assert "open source" not in low and "open-source" not in low
    assert not re.search(r'href="https://github\.com/[^"]+', main)  # never the repo


def test_connect_script_keeps_the_server_rendered_provider_buttons():
    js = (STATIC / "app.js").read_text()
    body = js.split("function renderProviders", 1)[1].split("function loadProviders", 1)[0]
    assert 'list.innerHTML = ""' not in body  # the marks come from the server; the script never rebuilds them


def test_closed_posting_uses_neutral_styles_not_the_gap_colour():
    """RA-23: gap colour is for verdicts only."""
    css = (STATIC / "app.css").read_text() + (STATIC / "fit.css").read_text()
    for sel in (".tag-closed", ".banner-closed"):
        rule = re.search(rf"{re.escape(sel)}\s*{{([^}}]*)}}", css)
        assert rule, sel
        assert "--gap" not in rule.group(1), sel
    job = (STATIC.parent / "templates" / "job.html").read_text()
    assert "banner-gap" not in job and "banner banner-closed job-banner" in job


def test_reset_countdown_reads_hours_and_minutes():
    from joblens.web.view import reset_countdown

    assert reset_countdown(datetime(2026, 11, 2, 18, 48, tzinfo=UTC)) == "5 h 12 min"
    assert reset_countdown(datetime(2026, 11, 2, 23, 59, 30, tzinfo=UTC)) == "1 min"
    assert reset_countdown(datetime(2026, 11, 2, 0, 0, tzinfo=UTC)) == "24 h 0 min"


def test_deep_check_bar_limit_has_the_countdown_and_running_counts_unchecked():
    """RA-28: DESIGN.md wording: "They reset at 00:00 UTC, in 5 h 12 min." and "Checking 6 jobs…" (still unchecked)."""
    tpl = templates.env.get_template("partials/deep_check.html")
    trial = {"is_guest": True, "allowed": False, "remaining": 0, "providers": []}
    html = tpl.render(deep={"status": "none", "n_total": 10, "fits": {}, "counts": {}, "trial": trial},
                      profile_id=1, ids="1", use_llm=True, message=None,
                      now=datetime(2026, 11, 2, 18, 48, tzinfo=UTC))  # fmt: skip
    assert "They reset at 00:00 UTC, in 5 h 12 min." in html
    running = tpl.render(deep={"status": "running", "n_done": 4, "n_total": 10, "fits": {}}, profile_id=1, ids="1",
                         use_llm=True, message=None)  # fmt: skip
    assert "Checking 6 jobs&hellip;" in running or "Checking 6 jobs…" in running
    assert "Checking 10 jobs" not in running
    done = tpl.render(deep={"status": "running", "n_done": 10, "n_total": 10, "fits": {}}, profile_id=1, ids="1",
                      use_llm=True, message=None)  # fmt: skip
    assert "Checking 1 job&hellip;" in done or "Checking 1 job…" in done  # never "1 jobs"


def test_copy_button_hidden_without_js_and_announces():
    """RA-30: the copy button is hidden until the script runs, says the result in a polite status, and falls back to
    selecting the text when the clipboard API is missing or refuses."""
    body = (STATIC.parent / "templates" / "partials" / "fit_report_body.html").read_text()
    btn = re.search(r"<button[^>]*data-copy-bullets[^>]*>", body).group(0)
    assert " hidden" in btn
    assert re.search(r'id="copy-status"[^>]*role="status"[^>]*aria-live="polite"|role="status"[^>]*id="copy-status"',
                     body)  # fmt: skip
    js = (STATIC / "app.js").read_text()
    copy = js.split("copy passing bullets", 1)[1].split("function init(", 1)[0]
    assert 'removeAttribute("hidden")' in js or ".hidden = false" in copy
    assert "copy-status" in copy and "selectNodeContents" in copy and "addRange" in copy
    assert "Copied" in copy and "Couldn" in copy


def test_connect_sections_follow_the_design_order(tmp_path):
    """DR-048 (Add jobs): what works today first: paste a link, import an alert email, the extension. Gmail leads
    only when one of its ways is on (here: Gmail sign-in sync). The jump links read in the same order as the sections."""
    main = _connect(tmp_path, **ALL, JOBLENS_GMAIL_CONNECT=True)
    rows = re.findall(r'<li class="connect-row" id="([\w-]+)"', main)
    assert rows == ["signin", "paste", "alerts", "extension"], rows
    jumps = re.findall(
        r'<li><a href="#([\w-]+)">', main.split('class="connect-jump"', 1)[1].split("</ul>", 1)[0]
    )
    assert [j for j in jumps if j in rows] == [r for r in rows if r in jumps], (jumps, rows)


def test_connect_script_never_says_coming_soon_over_working_buttons():
    """When the providers API can't be read, the script must not mark sign-in "Coming soon" over the server-rendered
    working buttons (LinkedIn/Google/GitHub configured)."""
    js = (STATIC / "app.js").read_text()
    body = js.split("function loadProviders", 1)[1].split("var gmailBtn", 1)[0]
    guard = body.find('querySelector("#signin-dialog a[data-provider]")')  # v3: the buttons are in the popup
    assert guard != -1 and guard < body.find('pill("auth", "Coming soon")'), body


def test_start_ai_opt_out_comes_before_the_upload(tmp_path, chrome):  # noqa: F811
    """RD-B4-1: picking a file submits at once, so the "Use the AI step" opt-out must come before the upload control
    in DOM (tab and screen-reader) order and in visual order at desktop and phone widths. Otherwise the resume text
    could reach the AI provider before the user meets the switch (privacy.html: "switch it off when you upload")."""
    from tests.test_redesign_feed_cards import page_file, show

    get_settings.cache_clear()
    web_stats.clear()
    settings = Settings(PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=tmp_path / "s.db")
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        html = c.get("/start").text
    get_settings.cache_clear()
    form = html.split('<form id="upload-form"', 1)[1].split("</form>", 1)[0]
    controls = re.findall(r'<(?:input|button|a)\b[^>]*\b(?:id="([\w-]+)"|href="([^"]+)")', form)
    order = [i or h for i, h in controls]
    assert order.index("use-llm") < order.index("resume-file"), order
    assert form.find('class="toggle-field"') < form.find('class="upload-drop"')
    f = page_file(html, tmp_path, "start.html")
    for w, h, mobile in ((1440, 900, False), (390, 844, True)):
        show(chrome, f, w, h, mobile=mobile)
        m = chrome.eval("""(() => {
          const t = document.querySelector('.toggle-field').getBoundingClientRect();
          const u = document.getElementById('upload-label').getBoundingClientRect();
          return {toggleBottom: t.bottom, uploadTop: u.top};
        })()""")
        assert m["toggleBottom"] <= m["uploadTop"], (w, m)


def test_coming_soon_has_one_casing_and_no_unstyled_classes(tmp_path):
    """Review minors: "Coming soon" reads the same on the badge and the script's pills; no class without a rule."""
    main = _dialog(tmp_path)  # v3: no keys configured: every provider shows the badge in the popup
    assert "Coming soon" in main and "coming soon" not in main
    js = (STATIC / "app.js").read_text()
    assert '"coming soon"' not in js
    tpl = STATIC.parent / "templates"
    assert "is-on" not in (tpl / "partials" / "save_button.html").read_text()
    assert "scards" not in (tpl / "saved.html").read_text()
