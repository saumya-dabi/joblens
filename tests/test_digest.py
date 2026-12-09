"""DR-047: the email digest of new jobs. Off by default; opt-in per signed-in user; one-click unsubscribe; capped;
nothing sent when nothing is new. Providers and the mail sender are faked; all people and jobs are fictional."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from joblens import digest
from tests.test_auth import db, fake, make_client, make_env  # noqa: F401 (fixture)
from tests.test_multi_device import device_sign_in, use

NOW = datetime(2026, 12, 10, 3, 30, tzinfo=UTC)
PICKS = [digest.Pick(i, f"Fictional Role {i}", f"Fictional Co {i}", "Remote", "high") for i in range(1, 4)]


def _user(c) -> int:
    return db(c).execute("SELECT user_id FROM identities").fetchone()[0]  # not the id-0 sentinel user


class Outbox:
    def __init__(self, fail: bool = False):
        self.sent: list[tuple[dict, dict]] = []
        self.fail = fail

    def __call__(self, payload, headers):
        if self.fail:
            raise OSError("fictional network error")
        self.sent.append((payload, headers))
        return "fake-id"


def _run(conn, outbox, picks=PICKS, now=NOW):
    return digest.run(
        conn, sender=outbox, from_addr="JobLens <digest@example.test>", base_url="https://joblens.example",
        now=now, picker=lambda _c, _u, _s: list(picks),
    )  # fmt: skip


def test_off_by_default_no_section_and_no_route(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    monkeypatch.delenv("JOBLENS_DIGEST_ENABLED", raising=False)
    with make_client(tmp_path) as c:
        device_sign_in(c, None)
        assert 'id="digest"' not in c.get("/account").text
        assert c.post("/account/digest", data={"digest": "daily"}, follow_redirects=False).status_code == 404


def test_choose_send_and_unsubscribe(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    monkeypatch.setenv("JOBLENS_DIGEST_ENABLED", "1")
    with make_client(tmp_path) as c:
        conn = db(c)
        device_sign_in(c, None)
        page = c.get("/account").text
        assert 'id="digest"' in page and 'name="digest" value="off" checked' in page
        r = c.post("/account/digest", data={"digest": "daily"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/account?digest=saved#digest"
        assert 'value="daily" checked' in c.get("/account?digest=saved").text
        uid = _user(c)
        token = conn.execute("SELECT digest_token FROM users WHERE id = ?", (uid,)).fetchone()[0]
        assert token and len(token) >= 24

        box = Outbox()
        assert _run(conn, box) == {"due": 1, "sent": 1, "nothing_new": 0, "capped": 0, "failed": 0}
        payload, headers = box.sent[0]
        assert payload["subject"] == "3 new jobs for your resume today"
        assert "https://joblens.example/jobs/1?from=digest" in payload["text"]
        assert headers == {
            "List-Unsubscribe": f"<https://joblens.example/digest/unsubscribe?t={token}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }
        # sent today: not due again until tomorrow's run
        assert _run(conn, box, now=NOW + timedelta(hours=2))["due"] == 0
        assert _run(conn, box, now=NOW + timedelta(days=1))["sent"] == 1

        # the link: a GET only asks; the mail app's one-click POST turns it off
        use(c, None)
        ask = c.get(f"/digest/unsubscribe?t={token}")
        assert "Stop the emails" in ask.text and digest.get_choice(conn, uid) == "daily"
        done = c.post(f"/digest/unsubscribe?t={token}", content=b"List-Unsubscribe=One-Click",
                      headers={"content-type": "application/x-www-form-urlencoded"})  # fmt: skip
        assert done.status_code == 200 and "No more job emails" in done.text
        assert digest.get_choice(conn, uid) is None
        assert "didn't work" in c.post("/digest/unsubscribe", data={"t": "not-a-token"}).text
        assert _run(conn, box, now=NOW + timedelta(days=3))["due"] == 0


def test_nothing_new_sends_nothing_and_a_failure_records_nothing(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    monkeypatch.setenv("JOBLENS_DIGEST_ENABLED", "1")
    with make_client(tmp_path) as c:
        conn = db(c)
        device_sign_in(c, None)
        uid = _user(c)
        digest.set_choice(conn, uid, "weekly")
        box = Outbox()
        assert _run(conn, box, picks=[])["nothing_new"] == 1 and not box.sent
        assert _run(conn, Outbox(fail=True))["failed"] == 1
        assert conn.execute("SELECT digest_sent_at FROM users WHERE id = ?", (uid,)).fetchone()[0] is None
        assert digest.run(conn, sender=None, from_addr="", base_url="https://x.example", now=NOW,
                          picker=lambda *_: PICKS)["sent"] == 1  # fmt: skip
        assert conn.execute("SELECT digest_sent_at FROM users WHERE id = ?", (uid,)).fetchone()[0] is None


def test_daily_cap(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    monkeypatch.setenv("JOBLENS_DIGEST_ENABLED", "1")
    monkeypatch.setattr(digest, "DAILY_CAP", 1)
    with make_client(tmp_path) as c:
        conn = db(c)
        device_sign_in(c, None)
        uid = _user(c)
        digest.set_choice(conn, uid, "daily")
        conn.execute(
            "INSERT INTO users(email, digest, digest_token) VALUES ('second@example.test', 'daily', 'tok-fictional-2')"
        )
        counts = _run(conn, Outbox())
        assert counts["sent"] == 1 and counts["capped"] == 1


def test_email_holds_no_resume_text_and_escapes_titles():
    user = {"digest": "weekly", "digest_token": "tok"}  # render reads it like a row
    picks = [digest.Pick(7, "Data <Lead>", "Fictional & Co", "", "medium")]
    subject, text, html, unsub = digest.render(user, picks, "https://joblens.example/")
    assert subject == "1 new job for your resume this week"
    assert "Data &lt;Lead&gt;" in html and "Fictional &amp; Co" in html and "<Lead>" not in html
    assert unsub == "https://joblens.example/digest/unsubscribe?t=tok" and unsub in text


def test_a_user_without_a_profile_gets_no_picks(tmp_path, monkeypatch, fake):  # noqa: F811
    make_env(monkeypatch)
    with make_client(tmp_path) as c:
        device_sign_in(c, None)
        assert digest.pick_jobs(db(c), _user(c), NOW - timedelta(days=1)) == []


def test_welcome_back_links_to_the_narrowest_posted_filter():
    from joblens.web.router import _age_since

    def ago(days: float) -> str:
        return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    assert [_age_since(ago(d)) for d in (0.2, 2, 6.5, 10, 20, 90)] == ["1", "3", "7", "14", "30", "30"]
