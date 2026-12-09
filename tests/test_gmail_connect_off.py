"""Gmail connect is OFF unless JOBLENS_GMAIL_CONNECT is set (2026-11-06, DR-029).

gmail.readonly is a RESTRICTED Google scope: until JobLens passes Google's verification and a paid security assessment,
asking for it shows every visitor Google's "this app isn't verified" screen and caps the project at 100 users for
life. With the flag off, nothing asks Google for Gmail access: the providers API says gmail=false, ?gmail=1 is a
"coming soon" page, and the copy stops promising Gmail sync. A grant stored before the switch keeps syncing (no new
consent screen is involved). The forwarding address that replaces it is a separate build.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from joblens.auth.providers import GMAIL_SCOPE
from joblens.config import Settings, get_settings
from joblens.main import create_app
from tests.test_account_page import sign_in_as
from tests.test_auth import fake, make_client, make_env  # noqa: F401 (fixture)
from tests.test_redesign_feed_cards import chrome  # noqa: F401 (fixture)

BASE = "https://joblens.club/"
KEYS = {
    "JOBLENS_GOOGLE_CLIENT_ID": "fake-google-client-id", "JOBLENS_GOOGLE_CLIENT_SECRET": "fake-google-secret",
    "JOBLENS_GITHUB_CLIENT_ID": "fake-github-client-id", "JOBLENS_GITHUB_CLIENT_SECRET": "fake-github-secret",
    "JOBLENS_LINKEDIN_CLIENT_ID": "fake-linkedin-client-id", "JOBLENS_LINKEDIN_CLIENT_SECRET": "fake-linkedin-secret",
    "JOBLENS_SECRET_KEY": "fictional-test-secret-key-0123456789abcdef",
}  # fmt: skip


def _client(tmp_path, **extra) -> TestClient:
    get_settings.cache_clear()
    settings = Settings(
        PUBLIC_BASE_URL=BASE, JOBLENS_DB_PATH=tmp_path / "g.db", JOBLENS_LLM_ENABLED="0", **KEYS, **extra
    )
    return TestClient(create_app(settings), base_url="https://testserver")


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def _main(html: str) -> str:
    return html.split('<main id="main"', 1)[1].split("</main>", 1)[0]


def _gmail_card(html: str) -> str:
    return html.split('<li class="connect-row" id="signin">', 1)[1].split(
        '<li class="connect-row" id="extension">', 1
    )[0]


def test_flag_defaults_off_and_blank_means_off():
    assert Settings(PUBLIC_BASE_URL=BASE).gmail_connect is False
    assert Settings(PUBLIC_BASE_URL=BASE, JOBLENS_GMAIL_CONNECT="").gmail_connect is False
    assert Settings(PUBLIC_BASE_URL=BASE, JOBLENS_GMAIL_CONNECT="1").gmail_connect is True


def test_off_never_asks_google_for_gmail(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch, gmail_connect=False)
    with make_client(tmp_path) as c:
        google = {p["id"]: p for p in c.get("/api/auth/providers").json()["providers"]}["google"]
        assert google["enabled"] is True and google["gmail"] is False
        r = c.get(
            "/auth/login/google?gmail=1", headers={"accept": "application/json"}, follow_redirects=False
        )
        assert r.status_code == 404 and r.json()["error"] == "coming_soon"
        page = c.get("/auth/login/google?gmail=1&next=/connect", follow_redirects=False)
        assert page.status_code == 404 and "accounts.google.com" not in page.headers.get("location", "")
        # plain Google sign-in still works and asks only for openid email profile
        r = c.get("/auth/login/google", params={"next": "/connect"}, follow_redirects=False)
        assert r.status_code == 302
        scope = parse_qs(urlsplit(r.headers["location"]).query)["scope"][0]
        assert scope.split() == ["openid", "email", "profile"] and GMAIL_SCOPE not in scope
    assert fake.requests == []  # nothing reached Google


def test_on_keeps_the_gmail_connect_flow(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)  # the auth suite runs with the flag on (rollback path)
    with make_client(tmp_path) as c:
        google = {p["id"]: p for p in c.get("/api/auth/providers").json()["providers"]}["google"]
        assert google["gmail"] is True
        r = c.get("/auth/login/google?gmail=1", follow_redirects=False)
        assert (
            r.status_code == 302
            and GMAIL_SCOPE in parse_qs(urlsplit(r.headers["location"]).query)["scope"][0]
        )


def test_off_connect_card_promises_no_gmail_sign_in(tmp_path):
    with _client(tmp_path) as c:
        main = _main(c.get("/connect").text)
    card = _gmail_card(main)
    text = _text(card)
    assert re.search(r'<h2 class="h3"[^>]*>Gmail job alerts</h2>', card)
    assert "Coming soon:" in text and "forwarding address" in text and "never opens your inbox" in text
    assert 'href="#alerts"' in card  # the manual import works today
    assert "data-signin" not in card and "/auth/login/" not in card and "gmail=1" not in main
    assert "needs a Google sign-in" not in text and "read-only token" not in text
    # the controls a stored grant still uses stay wired (hidden until the script sees the grant)
    assert 'id="providers"' in card and 'id="signin-status"' in card and 'id="gmail-sync"' in card
    jumps = main.split('<ul class="connect-jump"', 1)[1].split("</ul>", 1)[0]
    assert ">Gmail alerts</a>" in jumps and "read-only" not in jumps


def test_on_connect_card_is_the_old_gmail_sign_in(tmp_path):
    with _client(tmp_path, JOBLENS_GMAIL_CONNECT="1") as c:
        main = _main(c.get("/connect").text)
    card = _gmail_card(main)
    assert "Gmail alert sync needs a Google sign-in" in _text(card) and "data-signin" in card
    assert ">Gmail alerts, read-only</a>" in main


def test_copy_elsewhere_stops_promising_gmail_sync(tmp_path):
    with _client(tmp_path) as c:
        dialog = re.search(r'<dialog id="signin-dialog".*?</dialog>', c.get("/privacy").text, re.S).group(0)
        landing = c.get("/").text
        sign_in_as(c)
        account = _main(c.get("/account").text)
    assert "Gmail job-alert sync is separate and optional" not in _text(dialog)
    assert "Adding your job-alert emails is separate and optional" in _text(dialog)
    assert "never your inbox" in _text(dialog)
    promises = landing.split('aria-labelledby="priv-h"', 1)[1].split("</section>", 1)[0]
    assert "Gmail alert sync is read-only access you can revoke" not in promises
    assert (
        "<strong>Never a job-board password</strong> <span>Alerts, links and the extension all work without one."
        in (promises)
    )
    stored = account.split('id="stored"', 1)[1].split("</section>", 1)[0]
    assert "Gmail job-alert access: none." in _text(stored) and "If you connect it" not in stored


def test_off_card_has_no_empty_tool_box_below_the_text(tmp_path, chrome):  # noqa: F811
    """With Gmail connect off and no stored grant, every control in the card's tool box is hidden, so the box must
    not add its 16 px top margin (live 2026-11-06: 16 px of empty space under the last line, desktop and phone)."""
    from tests.test_redesign_feed_cards import page_file, show

    with _client(tmp_path) as c:
        html = c.get("/connect").text
    f = page_file(html, tmp_path, "connect.html")
    for w, h, mobile in ((1440, 1000, False), (390, 844, True)):
        show(chrome, f, w, h, mobile=mobile)
        gap = chrome.eval(
            """(() => { const body = document.querySelector('#signin .connect-body');
              const last = [...body.children].filter(e => e.tagName === 'P').pop();
              return Math.round(body.getBoundingClientRect().bottom - last.getBoundingClientRect().bottom); })()"""
        )
        assert gap <= 1, (w, gap)


def test_off_the_coming_soon_card_comes_last(tmp_path):
    """DR-048: with both Gmail ways off, the card that only promises comes after the three that work today."""
    with _client(tmp_path) as c:
        main = _main(c.get("/connect").text)
    rows = re.findall(r'<li class="connect-row" id="([\w-]+)"', main)
    assert rows == ["paste", "alerts", "extension", "signin"], rows
    jumps = re.findall(
        r'<li><a href="#([\w-]+)">', main.split('<ul class="connect-jump"', 1)[1].split("</ul>", 1)[0]
    )
    assert jumps == rows
