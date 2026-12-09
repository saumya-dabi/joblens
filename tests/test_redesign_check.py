"""Check a job (/check) form redesign (.superpowers/jdcheck/critique.md): paste | link as two alternatives (tabs with JS,
stacked with a full-width "or" divider without), a full-width JD box with persistent help, title + company in one row,
one resume statement when there is only one choice, a short intro, and the CTA in the first screen.

Fictional data only: the synthetic index from test_match_retrieve and the fictional sample resume."""

from __future__ import annotations

import re
from pathlib import Path

from tests.test_web_pages import env, plain  # noqa: F401 - pytest fixtures

STATIC = Path(__file__).resolve().parents[1] / "joblens" / "web" / "static"


def _form(html: str) -> str:
    return html.split('<form class="panel check-form"', 1)[1].split("</form>", 1)[0]


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def test_paste_and_link_are_one_group_with_the_rule_stated_once(plain):  # noqa: F811
    form = _form(plain.get("/check").text)
    group = form.split('<fieldset class="check-src"', 1)[1].split("</fieldset>", 1)[0]
    assert 'id="jd-text"' in group and 'id="jd-url"' in group
    hint = re.search(r'<p class="hint" id="src-hint">(.*?)</p>', group, re.S)
    assert hint and "One is enough" in hint.group(1)
    # without JS both fields post, so the precedence rule shows; with the tabs the open tab decides (app.js)
    assert '<span class="js-hide"> If you fill in both, the pasted text is used.</span>' in hint.group(1)
    assert 'aria-describedby="src-hint"' in form.split('<fieldset class="check-src"', 1)[1].split(">", 1)[0]
    # the divider sits BETWEEN the two fields, as its own full-width row (critique 2)
    paste, rest = group.split('<div class="check-or"', 1)
    assert 'id="jd-text"' in paste and 'id="jd-url"' in rest
    # the precedence rule is no longer buried at the end of the link help
    assert "Used only when the text box is empty" not in form


def test_tabs_are_progressive_enhancement(plain):  # noqa: F811
    form = _form(plain.get("/check").text)
    tabs = re.search(r'<div class="seg" data-src-tabs hidden>(.*?)</div>', form, re.S)
    assert tabs, "the segmented control is hidden until app.js wires it"
    labels = [_text(b) for b in re.findall(r"<button [^>]*>.*?</button>", tabs.group(1), re.S)]
    assert labels == ["Paste text", "Use a link"]
    assert all('type="button"' in b for b in re.findall(r"<button [^>]*>", tabs.group(1)))
    js = (STATIC / "app.js").read_text()
    assert "data-src-tabs" in js and 'role", "tablist"' in js and "aria-selected" in js
    assert "ArrowRight" in js  # arrow keys move between the two tabs
    assert "the open tab decides" in js and "f.disabled = true" in js


def test_a_failed_link_reopens_on_the_link_tab(plain):  # noqa: F811
    r = plain.post("/check", data={"url": "ftp://example.com/job"}, headers={"origin": "https://testserver"})
    assert r.status_code == 422 and "The link should start with https://." in r.text
    assert 'data-src="link"' in r.text
    assert 'data-src="paste"' in plain.get("/check").text


def test_jd_box_is_full_width_with_persistent_help_and_one_line_placeholder(plain):  # noqa: F811
    form = _form(plain.get("/check").text)
    ta = re.search(r"<textarea ([^>]*)>", form).group(1)
    assert 'maxlength="60000"' in ta and 'name="jd_text"' in ta
    assert 'placeholder="Paste the full job posting here"' in ta
    assert 'aria-describedby="jd-text-help"' in ta
    help_ = re.search(r'<p class="hint" id="jd-text-help">(.*?)</p>', form, re.S).group(1)
    assert "requirements" in help_ and "60,000 characters" in help_
    count = re.search(r'<span class="jd-count"[^>]*>', form)
    assert count and 'aria-live="polite"' in count.group(0)
    css = (STATIC / "fit.css").read_text()
    rule = re.search(r"\.check-form textarea \{([^}]*)\}", css).group(1)
    assert "width: 100%" in rule and "resize: vertical" in rule and "min-height: 232px" in rule
    assert re.search(
        r"@media \(max-width: 599px\) \{[^}]*\.check-form textarea \{[^}]*min-height: 180px", css
    )


def test_form_is_a_grid_that_beats_the_narrow_flex_rule():
    """Root cause of critique 1 and 4: `.narrow form {display: flex}` (0,1,1) beat `.check-form` (0,1,0)."""
    css = (STATIC / "fit.css").read_text()
    assert re.search(r"\.check-page \.check-form \{[^}]*display: grid", css)
    row = re.search(r"@media \(min-width: 600px\) \{[^}]*\.check-row \{([^}]*)\}", css)
    assert row and "repeat(2, minmax(0, 1fr))" in row.group(1)


def test_title_and_company_share_one_row(plain):  # noqa: F811
    form = _form(plain.get("/check").text)
    row = form.split('<div class="check-row">', 1)[1].split("</div>\n    </div>", 1)[0]
    assert 'id="jd-title"' in row and 'id="jd-company"' in row


def test_single_resume_is_a_statement_with_an_upload_button(plain):  # noqa: F811
    form = _form(plain.get("/check").text)
    box = form.split('class="field resume-choice"', 1)[1].split("</fieldset>", 1)[0]
    assert 'type="radio"' not in box
    assert '<input type="hidden" name="resume" value="sample">' in box
    assert "The fictional sample resume" in _text(box)
    assert re.search(r'<a class="btn btn-secondary btn-sm" href="/start">', box)


def test_two_resumes_stay_radios(env):  # noqa: F811
    client, _ = env
    box = (
        _form(client.get("/check").text).split('class="field resume-choice"', 1)[1].split("</fieldset>", 1)[0]
    )
    assert box.count('type="radio"') == 2


def test_intro_is_short_and_must_have_never_breaks(plain):  # noqa: F811
    html = plain.get("/check").text
    lead = re.search(r'<p class="lead">(.*?)</p>', html, re.S).group(1)
    assert len(_text(lead)) <= 170 and _text(lead).count(". ") <= 1
    assert '<span class="nw">must-have</span>' in lead


def test_behaviour_kept_cta_and_ai_copy(plain):  # noqa: F811
    form = _form(plain.get("/check").text)
    assert 'method="post" action="/check"' in plain.get("/check").text
    assert re.search(
        r'<button class="btn btn-primary btn-lg" type="submit">.*Check the fit</button>', form, re.S
    )
    assert "Your resume text and the job text go to a free AI provider" in form
