"""Alerts inbox, task 4 (DR-030): the signed-in user's forwarding address on the web. Routes (/api/alerts/inbox GET,
POST, DELETE and /confirmed), the /connect card (off, signed out, signed in without an address, live, pending code,
receiving), the account / privacy / delete copy, and the rule that the address shows on its owner's /connect and JSON
only. Fictional data only (asha.fictional@gmail.com)."""

from __future__ import annotations

import json
import logging
import re

import pytest
from fastapi.testclient import TestClient

from joblens.alerts import inbox
from joblens.config import Settings, get_settings
from joblens.main import create_app
from tests.test_account_page import sign_in_as
from tests.test_redesign_feed_cards import chrome  # noqa: F401 (fixture)

BASE = "https://joblens.club/"
KEY = "fictional-test-secret-key-0123456789abcdef"
FROM = "asha.fictional@gmail.com"
URL = "https://mail-settings.google.com/mail/vf-fictional-123"
CODE = "123456789"
FILTER = (
    "from:(jobalerts-noreply@linkedin.com OR jobs-noreply@linkedin.com OR naukri.com OR indeed.com OR glassdoor.com"
    " OR wellfound.com OR instahyre.com OR foundit.in OR iimjobs.com OR hirist.tech OR cutshort.io)"
)
KEYS = {
    "JOBLENS_GOOGLE_CLIENT_ID": "fake-google-client-id", "JOBLENS_GOOGLE_CLIENT_SECRET": "fake-google-secret",
    "JOBLENS_SECRET_KEY": KEY,
}  # fmt: skip
SHAPE = {
    "address", "status", "status_line", "pending_code", "pending_from", "pending_url", "confirmed_from",
    "last_mail_at", "last_platform", "last_seen", "last_new", "filter_query",
}  # fmt: skip


def _client(tmp_path, on: bool = True, **extra) -> TestClient:
    get_settings.cache_clear()
    settings = Settings(
        PUBLIC_BASE_URL=BASE,
        JOBLENS_DB_PATH=tmp_path / "inbox.db",
        JOBLENS_LLM_ENABLED="0",
        JOBLENS_ALERTS_INBOX="1" if on else "",
        **KEYS,
        **extra,
    )
    return TestClient(create_app(settings), base_url="https://testserver")


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def _main(html: str) -> str:
    return html.split('<main id="main"', 1)[1].split("</main>", 1)[0]


def _card(html: str) -> str:
    return html.split('<li class="connect-row" id="signin">', 1)[1].split(
        '<li class="connect-row" id="extension">', 1
    )[0]


def _live(c: TestClient, uid: int) -> inbox.Inbox:
    box = inbox.get_or_create(c.app.state.db, uid)
    return box


def _pending(c: TestClient, box: inbox.Inbox, code: str = CODE, frm: str = FROM) -> None:
    inbox.record_pending(c.app.state.db, box.id, code, URL, frm, c.app.state.settings)


# ------------------------------------------------------------------------------------------------ routes


def test_routes_404_while_the_flag_is_off(tmp_path):
    with _client(tmp_path, on=False) as c:
        sign_in_as(c)
        for method, path in (
            ("GET", "/api/alerts/inbox"),
            ("POST", "/api/alerts/inbox"),
            ("DELETE", "/api/alerts/inbox"),
            ("POST", "/api/alerts/inbox/confirmed"),
        ):
            assert c.request(method, path, json={"pending_from": FROM}).status_code == 404, (method, path)
        assert c.app.state.db.execute("SELECT COUNT(*) FROM alert_inboxes").fetchone()[0] == 0


def test_routes_need_a_signed_in_user(tmp_path):
    with _client(tmp_path) as c:
        for method, path in (
            ("GET", "/api/alerts/inbox"),
            ("POST", "/api/alerts/inbox"),
            ("DELETE", "/api/alerts/inbox"),
            ("POST", "/api/alerts/inbox/confirmed"),
        ):
            r = c.request(method, path, json={"pending_from": FROM})
            assert r.status_code == 401 and r.json()["error"] == "sign_in", (method, path)
        # a guest session is not enough: the address belongs to an account
        from joblens.profile.store import new_guest_session

        token, _ = new_guest_session(c.app.state.db)
        c.cookies.set("jl_sid", token)
        assert c.post("/api/alerts/inbox").status_code == 401
        assert c.app.state.db.execute("SELECT COUNT(*) FROM alert_inboxes").fetchone()[0] == 0


def test_post_from_another_origin_is_refused(tmp_path):
    with _client(tmp_path) as c:
        sign_in_as(c)
        evil = {"origin": "https://evil.example"}
        assert c.post("/api/alerts/inbox", headers=evil).status_code == 403
        assert c.delete("/api/alerts/inbox", headers=evil).status_code == 403
        assert (
            c.post("/api/alerts/inbox/confirmed", json={"pending_from": FROM}, headers=evil).status_code
            == 403
        )
        assert c.app.state.db.execute("SELECT COUNT(*) FROM alert_inboxes").fetchone()[0] == 0
        same = {"origin": "https://joblens.club"}
        assert c.post("/api/alerts/inbox", headers=same).status_code == 200


def test_post_creates_get_returns_the_same_shape(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        assert c.get("/api/alerts/inbox").status_code == 404
        r = c.post("/api/alerts/inbox")
        assert r.status_code == 200
        d = r.json()
        assert set(d) == SHAPE
        box = inbox.active_for_user(c.app.state.db, uid)
        assert box is not None and d["address"] == f"{box.local_part}@alerts.joblens.club"
        assert d["status"] == "waiting_confirmation" and d["status_line"] == "Waiting for your first alert"
        assert d["filter_query"] == FILTER
        assert d["pending_code"] is None and d["pending_url"] is None and d["confirmed_from"] is None
        assert d["last_seen"] == 0 and d["last_new"] == 0
        assert c.post("/api/alerts/inbox").json()["address"] == d["address"]  # same live address
        g = c.get("/api/alerts/inbox")
        assert g.status_code == 200 and g.json() == d
        assert "no-store" in g.headers["cache-control"]


def test_get_shows_the_pending_code_and_the_link_to_its_owner(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        box = _live(c, uid)
        _pending(c, box)
        d = c.get("/api/alerts/inbox").json()
        assert d["status"] == "pending" and d["pending_code"] == CODE and d["pending_from"] == FROM
        assert d["pending_url"] == URL


def test_pending_url_is_null_when_it_does_not_decrypt(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        box = _live(c, uid)
        c.app.state.db.execute(
            "UPDATE alert_inboxes SET pending_code = ?, pending_from = ?, pending_url_enc = 'not-a-token'"
            " WHERE id = ?",
            (CODE, FROM, box.id),
        )
        d = c.get("/api/alerts/inbox").json()
        assert d["status"] == "pending" and d["pending_url"] is None
        card = _card(_main(c.get("/connect").text))
        assert "Open Google's confirmation page" not in card


def test_confirmed_takes_the_mailbox_the_card_showed(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        box = _live(c, uid)
        # nothing pending yet: 404
        r = c.post("/api/alerts/inbox/confirmed", json={"pending_from": FROM})
        assert r.status_code == 404
        _pending(c, box)
        # a newer request replaced the one the user saw: 409, nothing confirmed
        _pending(c, box, code="987654321", frm="mallory.fictional@gmail.com")
        r = c.post("/api/alerts/inbox/confirmed", json={"pending_from": FROM})
        assert r.status_code == 409 and r.json()["error"] == "changed"
        assert inbox.active_for_user(c.app.state.db, uid).confirmed_from is None
        # the card re-fetches, shows the newer request; the user confirms that one (case-insensitive)
        r = c.post("/api/alerts/inbox/confirmed", json={"pending_from": "Mallory.Fictional@gmail.com"})
        assert r.status_code == 200
        d = r.json()
        assert set(d) == SHAPE and d["status"] == "confirmed" and d["pending_code"] is None
        assert d["confirmed_from"] == "mallory.fictional@gmail.com"


def test_confirmed_when_the_inbox_vanished_meanwhile_is_a_404(tmp_path, monkeypatch):
    """A Turn off that lands between the confirm and the re-read: 404 no_inbox, never a 500 (or an assert)."""
    from joblens.alerts import inbox_api

    real = inbox.confirm

    def confirm_then_turned_off(conn, user_id, expected_from=None):
        ok = real(conn, user_id, expected_from=expected_from)
        inbox.disable(conn, user_id)
        return ok

    monkeypatch.setattr(inbox_api.inbox_store, "confirm", confirm_then_turned_off)
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        _pending(c, _live(c, uid))
        r = c.post("/api/alerts/inbox/confirmed", json={"pending_from": FROM})
        assert r.status_code == 404 and r.json()["error"] == "no_inbox"


def test_pending_url_must_be_https(tmp_path):
    """The confirmation link reaches the JSON and the card only as an https:// URL (inbound stores only those)."""
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        box = _live(c, uid)
        for bad in ("javascript:alert(1)", "http://mail-settings.google.com/mail/vf-fictional-123"):
            inbox.record_pending(c.app.state.db, box.id, CODE, bad, FROM, c.app.state.settings)
            d = c.get("/api/alerts/inbox").json()
            assert d["status"] == "pending" and d["pending_url"] is None, bad
            card = _card(_main(c.get("/connect").text))
            assert "Open Google's confirmation page" not in card and bad not in card, bad
            assert re.search(r'<p [^>]*id="inbox-link-line"[^>]*hidden', card), bad


def test_confirmed_needs_the_pending_from_it_showed(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        _pending(c, _live(c, uid))
        for body in ({}, {"pending_from": ""}, {"pending_from": 7}, ["x"]):
            assert c.post("/api/alerts/inbox/confirmed", json=body).status_code == 400, body
        assert (
            c.post(
                "/api/alerts/inbox/confirmed", content=b"{", headers={"content-type": "application/json"}
            ).status_code
            == 400
        )
        assert inbox.active_for_user(c.app.state.db, uid).pending_code == CODE


def test_delete_turns_it_off_and_post_gives_a_new_address(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        first = c.post("/api/alerts/inbox").json()["address"]
        r = c.delete("/api/alerts/inbox")
        assert r.status_code == 200 and r.json() == {"ok": True}
        assert inbox.active_for_user(c.app.state.db, uid) is None
        assert c.get("/api/alerts/inbox").status_code == 404
        assert c.delete("/api/alerts/inbox").json() == {"ok": True}  # idempotent
        second = c.post("/api/alerts/inbox").json()["address"]
        assert second != first


def test_receiving_status_line(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        box = _live(c, uid)
        conn = c.app.state.db
        conn.execute("UPDATE alert_inboxes SET confirmed_from = ? WHERE id = ?", (FROM, box.id))
        assert c.get("/api/alerts/inbox").json()["status"] == "confirmed"
        inbox.record_mail(conn, box.id, "linkedin", 12, 3)
        d = c.get("/api/alerts/inbox").json()
        assert d["status"] == "receiving" and d["last_platform"] == "linkedin"
        assert d["last_seen"] == 12 and d["last_new"] == 3
        assert d["status_line"] == "Last alert received just now: 12 jobs, 3 new"
        conn.execute(
            "UPDATE alert_inboxes SET last_mail_at = '2020-01-01T00:00:00Z', last_seen = 1 WHERE id = ?",
            (box.id,),
        )
        assert c.get("/api/alerts/inbox").json()["status_line"].endswith("ago: 1 job, 3 new")


def test_analytics_events_carry_no_address(tmp_path, ph_events, caplog):
    caplog.set_level(logging.DEBUG)
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        address = c.post("/api/alerts/inbox").json()["address"]
        c.post("/api/alerts/inbox")  # already live: not a second "created"
        _pending(c, inbox.active_for_user(c.app.state.db, uid))
        c.post("/api/alerts/inbox/confirmed", json={"pending_from": FROM})
        c.get("/connect")
        c.delete("/api/alerts/inbox")
    names = [e["event"] for e in ph_events.events]
    assert names.count("alerts_inbox_created") == 1
    assert names.count("alerts_inbox_confirmed") == 1 and names.count("alerts_inbox_disabled") == 1
    local = address.split("@", 1)[0]
    assert local not in json.dumps(ph_events.events)
    for name in ("alerts_inbox_created", "alerts_inbox_confirmed", "alerts_inbox_disabled"):
        [ev] = ph_events.by(name)
        assert ev["distinct_id"].startswith("u_")
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert local not in logged and CODE not in logged


# ------------------------------------------------------------------------------------------------ /connect card


def test_flag_off_keeps_the_coming_soon_card(tmp_path):
    with _client(tmp_path, on=False) as c:
        uid = sign_in_as(c)
        _live(c, uid)  # even with a row (flag switched off later), nothing of it shows
        card = _card(_main(c.get("/connect").text))
    assert "Coming soon:" in _text(card)
    assert "Get my forwarding address" not in card and 'id="inbox"' not in card
    assert "alerts.joblens.club" not in card


def test_signed_out_card_asks_to_sign_in(tmp_path):
    with _client(tmp_path) as c:
        card = _card(_main(c.get("/connect").text))
    text = _text(card)
    assert "Coming soon:" not in text
    assert re.search(r"<a [^>]*data-signin[^>]*>Sign in to get your forwarding address</a>", card)
    assert 'href="#alerts"' in card  # the manual import
    assert "Get my forwarding address" not in card and 'id="inbox-live"' not in card
    # a stored grant's Sync controls stay wired for the script (hidden)
    assert 'id="gmail-tool" hidden' in card and 'id="providers"' in card


def test_signed_in_without_an_address(tmp_path):
    with _client(tmp_path) as c:
        sign_in_as(c)
        card = _card(_main(c.get("/connect").text))
    assert re.search(r'<button [^>]*id="inbox-on"[^>]*>Get my forwarding address</button>', card)
    assert re.search(r'<div [^>]*id="inbox-live"[^>]*hidden', card)
    assert "alerts.joblens.club" not in card
    assert "Sign in to get your forwarding address" not in card


def test_live_card_shows_address_steps_and_status(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        box = _live(c, uid)
        card = _card(_main(c.get("/connect").text))
    text = _text(card)
    address = f"{box.local_part}@alerts.joblens.club"
    assert f'<code id="inbox-address">{address}</code>' in card
    assert re.search(r'<button [^>]*data-copy="inbox-address"[^>]*>Copy</button>', card)
    assert 'href="https://mail.google.com/mail/u/0/#settings/fwdandpop"' in card
    assert f'<code id="inbox-filter">{FILTER}</code>' in card
    assert re.search(r'<button [^>]*data-copy="inbox-filter"[^>]*>Copy</button>', card)
    assert "Gmail filters can only be created on a computer" in text
    assert "Waiting for your first alert" in text
    assert re.search(r'<button [^>]*id="inbox-off"[^>]*>Turn off</button>', card)
    assert re.search(r'<div [^>]*id="inbox-pending"[^>]*hidden', card)
    assert "Open Google's confirmation page" not in card
    assert re.search(r'id="inbox"[^>]*data-status="waiting_confirmation"', card)


def test_pending_card_shows_code_mailbox_and_link(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        _pending(c, _live(c, uid))
        card = _card(_main(c.get("/connect").text))
    text = _text(card)
    assert f'Your Gmail confirmation code: <code id="inbox-code">{CODE}</code>' in card
    assert f"Requested by {FROM}" in text
    link = re.search(r"""<a [^>]*id="inbox-link"[^>]*>Open Google's confirmation page</a>""", card)
    assert link, card
    assert f'href="{URL}"' in link.group(0)
    assert 'target="_blank"' in link.group(0) and 'rel="noopener noreferrer"' in link.group(0)
    assert re.search(
        rf"""<button [^>]*id="inbox-confirmed"[^>]*data-from="{re.escape(FROM)}"[^>]*>I've confirmed it</button>""",
        card,
    )
    assert re.search(r'id="inbox"[^>]*data-status="pending"', card)
    # anti-hijack: anyone who knows the address can make Gmail send a code; the owner confirms only their own
    assert "Not your Gmail address? Don't confirm it; turn the address off below instead." in text


TURN_OFF = (
    "Turn off this address? Mail sent to it is deleted unread from then on, so remove the Gmail filter too. Turning"
    " it on again gives you a new address. The jobs already in your feed stay."
)


def test_turn_off_asks_first(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        _live(c, uid)
        card = _card(_main(c.get("/connect").text))
    confirm = re.search(r'<div [^>]*id="inbox-off-confirm"[^>]*hidden>(.*?)</div>\s*</div>', card, re.S)
    assert confirm, card
    assert TURN_OFF in _text(confirm.group(1))
    assert re.search(r'<button [^>]*id="inbox-off-yes"[^>]*>Turn off the address</button>', card)
    assert re.search(r'<button [^>]*id="inbox-off-no"[^>]*>Keep it</button>', card)


def test_receiving_card_shows_the_last_alert(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        box = _live(c, uid)
        conn = c.app.state.db
        conn.execute("UPDATE alert_inboxes SET confirmed_from = ? WHERE id = ?", (FROM, box.id))
        inbox.record_mail(conn, box.id, "linkedin", 12, 3)
        card = _card(_main(c.get("/connect").text))
    text = _text(card)
    assert "Last alert received just now: 12 jobs, 3 new" in text
    assert f"Forwarding confirmed for {FROM}" in text
    assert re.search(r'id="inbox"[^>]*data-status="receiving"', card)


def test_turned_off_card_says_to_remove_the_gmail_filter(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        box = _live(c, uid)
        inbox.disable(c.app.state.db, uid)
        card = _card(_main(c.get("/connect").text))
    text = _text(card)
    assert box.local_part not in card
    assert "Your forwarding address is off." in text
    assert "Remove the Gmail filter and the forwarding address in Gmail too." in text
    assert re.search(r'<button [^>]*id="inbox-on"[^>]*>Turn on</button>', card)


# ------------------------------------------------------------------------------------------------ account / privacy / delete

KEEP = "Your alert forwarding address. Each forwarded email is read and deleted within minutes; only the jobs in it are kept."


def test_account_lists_the_address_only_when_live(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        assert KEEP not in _text(c.get("/account").text)
        _live(c, uid)
        assert KEEP in _text(c.get("/account").text)
    with _client(tmp_path / "off", on=False) as c:
        uid = sign_in_as(c)
        _live(c, uid)
        assert KEEP not in _text(c.get("/account").text)


PRIVACY = "Each forwarded email is read and deleted within minutes; only the jobs in it are kept."


def test_privacy_names_the_address_when_the_flag_is_on(tmp_path):
    with _client(tmp_path) as c:
        on = _text(c.get("/privacy").text)
    with _client(tmp_path / "off", on=False) as c:
        off = _text(c.get("/privacy").text)
    assert "An alert forwarding address, if you turn one on:" in on and PRIVACY in on
    assert "alert forwarding address" not in off


def test_delete_counts_the_address(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        _live(c, uid)
        line = "Your alert forwarding address: mail sent to it is deleted unread from then on"
        page = _text(c.get("/delete").text)
        assert line in page and "Your alert forwarding address (" not in page
        # a turned-off address and the live one: still the one live address on the confirm page
        inbox.disable(c.app.state.db, uid)
        _live(c, uid)
        page = _text(c.get("/delete").text)
        assert line in page and "Your alert forwarding address (" not in page
        done = _text(c.post("/delete").text)
        # the result page counts every row Delete my data removed (turned-off ones too)
        assert "Your data is deleted" in done and "Your alert forwarding address 2" in done
        assert c.app.state.db.execute("SELECT COUNT(*) FROM alert_inboxes").fetchone()[0] == 0


def test_delete_page_omits_a_turned_off_address(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        _live(c, uid)
        inbox.disable(c.app.state.db, uid)
        page = _text(c.get("/delete").text)
    assert "alert forwarding address" not in page


def test_the_address_shows_on_its_owners_connect_page_only(tmp_path):
    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        box = _live(c, uid)
        _pending(c, box)
        assert box.local_part in c.get("/connect").text
        for path in (
            "/",
            "/?landing=1",
            "/start",
            "/check",
            "/saved",
            "/tracker",
            "/account",
            "/privacy",
            "/delete",
            "/terms",
        ):
            r = c.get(path)
            assert box.local_part not in r.text and URL not in r.text, path
        # a different signed-in user sees their own card, never this address
        c.cookies.clear()
        sign_in_as(c, email="ravi.fictional@example.org")
        page = c.get("/connect").text
        assert box.local_part not in page and URL not in page and CODE not in page
        assert c.get("/api/alerts/inbox").status_code == 404
        # and a guest
        c.cookies.clear()
        page = c.get("/connect").text
        assert box.local_part not in page and URL not in page


# ------------------------------------------------------------------------------------------------ layout (CDP)


@pytest.mark.parametrize("who", ["guest", "no_address"])
def test_card_ends_at_its_last_visible_line(tmp_path, chrome, who):  # noqa: F811
    """Hidden blocks (the stored-grant tool box, the live address panel) add no empty space under the card's last
    visible line (the measured-gap check of test_gmail_connect_off, desktop and phone)."""
    from tests.test_redesign_feed_cards import page_file, show

    with _client(tmp_path) as c:
        if who == "no_address":
            sign_in_as(c)
        html = c.get("/connect").text
    f = page_file(html, tmp_path, f"connect-{who}.html")
    for w, h, mobile in ((1440, 1000, False), (390, 844, True)):
        show(chrome, f, w, h, mobile=mobile)
        gap = chrome.eval(
            """(() => { const body = document.querySelector('#signin .connect-body');
              const shown = [...body.querySelectorAll('p, .connect-actions')].filter(e => e.getClientRects().length);
              const last = Math.max(...shown.map(e => e.getBoundingClientRect().bottom));
              return Math.round(body.getBoundingClientRect().bottom - last); })()"""
        )
        assert gap <= 1, (who, w, gap)


def test_card_end_margin_rule_is_scoped_to_the_inbox_card(tmp_path, chrome):  # noqa: F811
    """The signed-out inbox card's last-hint margin rule names that card's own tool box; the old Gmail-connect card
    (JOBLENS_GMAIL_CONNECT) keeps its own margins."""
    from tests.test_redesign_feed_cards import STATIC_DIR, page_file, show

    css = re.sub(r"/\*.*?\*/", "", (STATIC_DIR / "app.css").read_text(), flags=re.S)
    rules = [sel.strip() for sel in re.findall(r"([^{}]*p:last-child[^{}]*)\{", css)]
    signin = [s for s in rules if "#signin" in s]
    assert signin and all(".inbox-signin" in s for s in signin), signin
    with _client(tmp_path) as c:
        card = _card(_main(c.get("/connect").text))
    assert re.search(
        r'<div class="connect-tool inbox-signin">\s*<div class="connect-actions"><a [^>]*data-signin', card
    )
    with _client(tmp_path / "gmail", JOBLENS_GMAIL_CONNECT="1") as c:
        html = c.get("/connect").text
    assert "inbox-signin" not in _card(_main(html))
    show(chrome, page_file(html, tmp_path, "connect-gmail.html"), 1440, 1000, mobile=False)
    margins = chrome.eval(
        "[...document.querySelectorAll('#signin .connect-tool > p')].map(p => getComputedStyle(p).marginBottom)"
    )
    assert margins and "0px" not in margins, margins


@pytest.mark.parametrize("state", ["pending", "receiving"])
def test_card_layout_desktop_and_phone(tmp_path, chrome, state):  # noqa: F811
    from tests.test_redesign_feed_cards import page_file, show

    with _client(tmp_path) as c:
        uid = sign_in_as(c)
        box = _live(c, uid)
        if state == "pending":
            _pending(c, box, frm="asha.very.long.fictional.name.for.wrapping@gmail.com")
        else:
            c.app.state.db.execute("UPDATE alert_inboxes SET confirmed_from = ? WHERE id = ?", (FROM, box.id))
            inbox.record_mail(c.app.state.db, box.id, "linkedin", 12, 3)
        html = c.get("/connect").text
    f = page_file(html, tmp_path, f"connect-{state}.html")
    for w, h, mobile in ((1440, 1000, False), (390, 844, True), (320, 700, True)):
        show(chrome, f, w, h, mobile=mobile)
        m = chrome.eval(
            """(() => { const card = document.querySelector('#signin .connect-body').getBoundingClientRect();
              const out = []; const doc = document.documentElement;
              for (const id of ['inbox-address', 'inbox-filter', 'inbox-code', 'inbox-status', 'inbox-off']) {
                const e = document.getElementById(id); if (!e || e.closest('[hidden]')) continue;
                const r = e.getBoundingClientRect();
                if (r.right > card.right + 1 || r.left < card.left - 1) out.push(id + ' ' + r.left + '-' + r.right);
              }
              const filter = document.getElementById('inbox-filter');
              return { overflow: doc.scrollWidth - doc.clientWidth, outside: out,
                       filterLines: Math.round(filter.clientHeight / parseFloat(getComputedStyle(filter).lineHeight)),
                       live: !document.getElementById('inbox-live').hidden,
                       off: getComputedStyle(document.getElementById('inbox-off-confirm')).display }; })()"""
        )
        assert m["overflow"] <= 0, (w, m)
        assert m["outside"] == [], (w, m)
        assert m["live"] and m["off"] == "none", (w, m)
        if w <= 390:
            assert m["filterLines"] > 1, (w, m)  # the long search wraps inside the card


def test_script_turns_on_confirms_and_turns_off(tmp_path, chrome):  # noqa: F811
    """app.js's alerts-inbox block against a stubbed fetch: Turn on renders the address and polls while waiting;
    a 409 on "I've confirmed it" re-fetches and shows the newer request; Turn off asks first, then says to remove
    the Gmail filter and offers "Turn on"."""
    from tests.test_redesign_feed_cards import page_file, show

    with _client(tmp_path) as c:
        sign_in_as(c)
        html = c.get("/connect").text
    f = page_file(html, tmp_path, "connect-js.html")
    show(chrome, f, 1440, 1000, mobile=False)
    live = {
        "address": "k7x2m9qpa4@alerts.joblens.club", "status": "pending", "status_line": "Waiting for your first alert",
        "pending_code": CODE, "pending_from": FROM, "pending_url": URL, "confirmed_from": None, "last_mail_at": None,
        "last_platform": None, "last_seen": 0, "last_new": 0, "filter_query": FILTER,
    }  # fmt: skip
    newer = {
        **live,
        "pending_code": "987654321",
        "pending_from": "mallory.fictional@gmail.com",
        "pending_url": None,
    }
    answers = json.dumps(
        {
            "POST /api/alerts/inbox": [[200, live]],
            "POST /api/alerts/inbox/confirmed": [[409, {"error": "changed"}]],
            "GET /api/alerts/inbox": [[200, newer]],
            "DELETE /api/alerts/inbox": [[200, {"ok": True}]],
        }
    )
    chrome.eval(
        "(() => { window.__calls = []; window.__answers = " + answers + ";"
        " window.fetch = (url, opts) => { const m = (opts && opts.method) || 'GET';"
        "   window.__calls.push(m + ' ' + url + ' ' + ((opts && opts.body) || ''));"
        "   const a = window.__answers[m + ' ' + url].shift();"
        "   return Promise.resolve(new Response(JSON.stringify(a[1]), {status: a[0]})); }; return true; })()"
    )
    chrome.eval("document.getElementById('inbox-on').click()")
    chrome.pump(0.4)
    s = chrome.eval(
        """(() => ({ live: !document.getElementById('inbox-live').hidden,
             start: !document.getElementById('inbox-start').hidden,
             address: document.getElementById('inbox-address').textContent,
             code: document.getElementById('inbox-code').textContent,
             link: (document.getElementById('inbox-link') || {}).href || null,
             pending: !document.getElementById('inbox-pending').hidden,
             status: document.getElementById('inbox').dataset.status }))()"""
    )
    assert s == {
        "live": True, "start": False, "address": live["address"], "code": CODE, "link": URL, "pending": True,
        "status": "pending",
    }  # fmt: skip
    chrome.eval("document.getElementById('inbox-confirmed').click()")
    chrome.pump(0.5)
    s = chrome.eval(
        """(() => ({ code: document.getElementById('inbox-code').textContent,
             from: document.getElementById('inbox-from').textContent,
             dataFrom: document.getElementById('inbox-confirmed').getAttribute('data-from'),
             link: !!document.getElementById('inbox-link'),
             msg: document.getElementById('inbox-result').textContent, calls: window.__calls }))()"""
    )
    assert s["code"] == "987654321" and s["from"] == "mallory.fictional@gmail.com" and not s["link"]
    assert s["dataFrom"] == "mallory.fictional@gmail.com" and "newer forwarding request" in s["msg"]
    assert f'POST /api/alerts/inbox/confirmed {{"pending_from":"{FROM}"}}' in s["calls"]
    chrome.eval("document.getElementById('inbox-off').click()")
    assert chrome.eval("!document.getElementById('inbox-off-confirm').hidden") is True
    chrome.eval("document.getElementById('inbox-off-yes').click()")
    chrome.pump(0.4)
    s = chrome.eval(
        """(() => ({ live: !document.getElementById('inbox-live').hidden,
             note: !document.getElementById('inbox-off-note').hidden,
             on: document.getElementById('inbox-on').textContent,
             msg: document.getElementById('inbox-result').textContent }))()"""
    )
    assert s == {
        "live": False, "note": True, "on": "Turn on",
        "msg": "The address is off. Remove the Gmail filter and the forwarding address in Gmail too.",
    }  # fmt: skip
    assert [e for e in chrome.errors() if e["kind"] == "exception"] == []
