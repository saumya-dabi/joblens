"""Step-per-poll background work (DR-034): with JOBLENS_BACKGROUND=steps no thread runs after a response, and the
page's tick requests run a fit report or a deep check one bounded step at a time under a lease.

Fake LLM over httpx.MockTransport (tests.test_rerank_flow, tests.test_jdfit_report). Fictional data only.
"""

from __future__ import annotations

import httpx
import pytest

from joblens import jobsteps
from joblens.db import connect
from joblens.llm import LLMClient
from joblens.match import rerank_jobs
from joblens.match.jdfit import report as fit_report
from tests.test_jdfit_report import JD, REWRITE_OK, FakeTailorGemini, report_id
from tests.test_rerank_flow import TOP_N, FakeGemini

pytest_plugins = ["tests.test_rerank_flow"]


@pytest.fixture
def steps(monkeypatch):
    from joblens.llm import reset_cooldowns

    monkeypatch.setenv(jobsteps.MODE_ENV, "steps")
    reset_cooldowns()  # model cooldowns are per process: one test's fake outage must not reach the next
    yield
    reset_cooldowns()


def one(db, sql, args=()):
    c = connect(db)
    try:
        row = c.execute(sql, args).fetchone()
        return dict(row) if row else None
    finally:
        c.close()


def run(db, sql, args=()):
    c = connect(db)
    try:
        c.execute(sql, args)
        c.commit()
    finally:
        c.close()


def tick_until_done(client, url: str, limit: int = 12) -> int:
    """POST the tick URL as the page's loop does; returns how many ticks answered 200 before the 286."""
    for n in range(limit):
        r = client.post(url)
        assert r.status_code in (200, 286), r.text[:300]
        if r.status_code == 286:
            return n
    raise AssertionError("still active after the tick limit")


# ------------------------------------------------------------------------------------------------ lease


def test_lease_is_exclusive_until_released_or_expired(env, steps):
    make_client, db = env
    client, _, _ = make_client(FakeTailorGemini())
    rid = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    conn = connect(db)
    try:
        assert jobsteps.take_lease(conn, "fit_reports", rid) is True
        assert jobsteps.take_lease(conn, "fit_reports", rid) is False  # held
        jobsteps.release(conn, "fit_reports", rid)
        assert jobsteps.take_lease(conn, "fit_reports", rid) is True
        conn.execute("UPDATE fit_reports SET lease_until = ? WHERE id = ?", (jobsteps.stamp(-1), rid))
        assert jobsteps.take_lease(conn, "fit_reports", rid) is True  # an expired lease is free
        assert conn.execute("SELECT attempts FROM fit_reports WHERE id = ?", (rid,)).fetchone()[0] == 3
        conn.execute("UPDATE fit_reports SET status = 'done', lease_until = NULL WHERE id = ?", (rid,))
        assert jobsteps.take_lease(conn, "fit_reports", rid) is False  # only an active row can be leased
    finally:
        conn.close()


def test_threads_mode_is_the_default_and_ticks_do_nothing(env, monkeypatch):
    monkeypatch.delenv(jobsteps.MODE_ENV, raising=False)
    assert jobsteps.steps_mode() is False
    make_client, _ = env
    client, _, pid = make_client(FakeTailorGemini())
    rid = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    assert "data-tick" not in client.get(f"/fit/{rid}").text
    assert client.post(f"/fit/{rid}/tick").status_code == 286
    assert client.post(f"/api/feed/{pid}/rerank/tick").status_code == 286
    assert fit_report.wait_idle(30)


# ------------------------------------------------------------------------------------------------ fit report


def test_fit_report_runs_on_ticks_without_a_thread(env, steps):
    make_client, db = env
    fake = FakeTailorGemini()
    client, _, pid = make_client(fake)
    data = {"jd_text": JD, "title": "Senior PM, AI", "company": "Fictional Co", "resume": "profile"}
    rid = report_id(client.post("/check", data=data, follow_redirects=False))
    assert fit_report.is_active(rid) is False and fake.calls == 0  # nothing runs after the response
    page = client.get(f"/fit/{rid}").text
    assert f'data-tick="/fit/{rid}/tick"' in page and 'hx-trigger="every 2s"' in page
    assert one(db, "SELECT status FROM fit_reports WHERE id = ?", (rid,))["status"] == "queued"

    assert tick_until_done(client, f"/fit/{rid}/tick") <= 2
    row = one(
        db, "SELECT status, partial_json, lease_until, started_at FROM fit_reports WHERE id = ?", (rid,)
    )
    assert row["status"] == "done" and row["partial_json"] is None and row["lease_until"] is None
    assert row["started_at"]
    html = client.get(f"/fit/{rid}").text
    assert "data-tick" not in html and 'hx-trigger="every 2s"' not in html
    assert "Requirement to evidence map" in html and REWRITE_OK in html
    calls = fake.calls
    assert (
        client.post(f"/fit/{rid}/tick").status_code == 286 and fake.calls == calls
    )  # finished: no more work


def test_fit_report_tick_is_owner_only_and_skips_a_held_lease(env, steps):
    make_client, db = env
    fake = FakeTailorGemini()
    client, _, _ = make_client(fake)
    rid = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    other, _, _ = make_client(FakeTailorGemini())
    assert other.post(f"/fit/{rid}/tick").status_code == 286 and fake.calls == 0
    run(db, "UPDATE fit_reports SET lease_until = ? WHERE id = ?", (jobsteps.stamp(60), rid))
    assert client.post(f"/fit/{rid}/tick").status_code == 200 and fake.calls == 0  # another tick has the step
    run(db, "UPDATE fit_reports SET lease_until = NULL WHERE id = ?", (rid,))
    tick_until_done(client, f"/fit/{rid}/tick")
    assert one(db, "SELECT status FROM fit_reports WHERE id = ?", (rid,))["status"] == "done"


def test_fit_report_falls_back_when_the_llm_fails(env, steps):
    make_client, db = env
    client, _, _ = make_client(FakeTailorGemini(fail=True))
    rid = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    assert tick_until_done(client, f"/fit/{rid}/tick") <= fit_report.FIT_TRIES
    row = one(db, "SELECT status, note FROM fit_reports WHERE id = ?", (rid,))
    assert (row["status"], row["note"]) == ("fallback", "llm unavailable")
    assert "Estimate" in client.get(f"/fit/{rid}").text


def test_fit_report_out_of_leases_ends_as_stale(env, steps):
    make_client, db = env
    fake = FakeTailorGemini()
    client, _, _ = make_client(fake)
    rid = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    run(
        db,
        "UPDATE fit_reports SET attempts = ?, lease_until = ? WHERE id = ?",
        (fit_report.MAX_ATTEMPTS, jobsteps.stamp(-5), rid),
    )
    conn = connect(db)
    try:
        rep = fit_report.get(conn, rid)
    finally:
        conn.close()
    assert (rep["status"], rep["note"]) == ("error", "stale")  # a read already shows it
    assert client.post(f"/fit/{rid}/tick").status_code == 286 and fake.calls == 0
    row = one(db, "SELECT status, note FROM fit_reports WHERE id = ?", (rid,))
    assert (row["status"], row["note"]) == ("error", "stale")


def test_an_untouched_queued_report_is_not_stale_in_steps_mode(env, steps):
    make_client, db = env
    client, _, _ = make_client(FakeTailorGemini())
    rid = report_id(client.post("/jobs/1/fit", data={"resume": "profile"}, follow_redirects=False))
    run(db, "UPDATE fit_reports SET created_at = '2026-01-01T00:00:00Z' WHERE id = ?", (rid,))
    assert (
        'hx-trigger="every 2s"' in client.get(f"/fit/{rid}").text
    )  # still active: the next tick continues it
    tick_until_done(client, f"/fit/{rid}/tick")
    assert one(db, "SELECT status FROM fit_reports WHERE id = ?", (rid,))["status"] == "done"


# ------------------------------------------------------------------------------------------------ deep check


def test_deep_check_runs_on_ticks_without_a_thread(env, steps):
    make_client, db = env
    fake = FakeGemini()
    client, _, pid = make_client(fake)
    r = client.post(f"/api/feed/{pid}/rerank", params={"remote": "true", "min_fit": 0})
    assert r.status_code == 202 and r.json()["started"] is True and r.json()["status"] == "queued"
    assert rerank_jobs.is_active(pid) is False and fake.calls == 0
    st = client.get(f"/api/feed/{pid}/rerank").json()
    assert st["status"] == "queued" and st["n_done"] == 0
    again = client.post(f"/api/feed/{pid}/rerank")
    assert again.status_code == 202 and again.json()["started"] is False  # one check per profile
    kept = one(db, "SELECT params_json FROM rerank_jobs WHERE profile_id = ?", (pid,))["params_json"]
    assert '"remote": true' in kept and '"fallback_reason": null' in kept

    assert tick_until_done(client, f"/api/feed/{pid}/rerank/tick") <= 3
    body = client.get(f"/api/feed/{pid}/rerank").json()
    assert body["status"] == "done" and body["n_done"] == body["n_total"] > 0
    assert body["n_total"] <= TOP_N and all(it["fit"]["source"] == "llm" for it in body["items"])
    row = one(db, "SELECT lease_until, llm_keys_json FROM rerank_jobs WHERE profile_id = ?", (pid,))
    assert row["lease_until"] is None and row["llm_keys_json"] != "[]"
    calls = fake.calls
    assert client.post(f"/api/feed/{pid}/rerank/tick").status_code == 286 and fake.calls == calls


def test_deep_check_panel_carries_the_tick_url_while_active(env, steps):
    make_client, _ = env
    client, _, pid = make_client(FakeGemini())
    assert client.post(f"/api/feed/{pid}/rerank").status_code == 202
    panel = client.get(f"/p/{pid}/deep-check", headers={"HX-Request": "true"}).text
    assert f'data-tick="/api/feed/{pid}/rerank/tick"' in panel
    tick_until_done(client, f"/api/feed/{pid}/rerank/tick")
    assert "data-tick" not in client.get(f"/p/{pid}/deep-check", headers={"HX-Request": "true"}).text


def test_deep_check_fallback_reason_and_opt_out_end_in_one_tick(env, steps):
    make_client, db = env
    fake = FakeGemini()
    client, _, pid = make_client(fake, use_llm=False)
    assert client.post(f"/api/feed/{pid}/rerank").status_code == 202
    assert tick_until_done(client, f"/api/feed/{pid}/rerank/tick") <= 1
    body = client.get(f"/api/feed/{pid}/rerank").json()
    assert body["status"] == "fallback" and fake.calls == 0
    assert all(it["fit"]["source"] == "fallback" for it in body["items"])


def test_deep_check_llm_down_falls_back_after_dry_steps(env, steps):
    make_client, _ = env

    def down(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "fake outage"})

    client, _, pid = make_client(down)
    assert client.post(f"/api/feed/{pid}/rerank").status_code == 202
    assert tick_until_done(client, f"/api/feed/{pid}/rerank/tick") <= rerank_jobs.MAX_DRY_STEPS + 1
    body = client.get(f"/api/feed/{pid}/rerank").json()
    assert body["status"] == "fallback" and body["n_done"] == body["n_total"]


def test_deep_check_out_of_leases_ends_as_stale_and_can_restart(env, steps):
    make_client, db = env
    client, _, pid = make_client(FakeGemini())
    assert client.post(f"/api/feed/{pid}/rerank").status_code == 202
    run(
        db,
        "UPDATE rerank_jobs SET attempts = ?, lease_until = ? WHERE profile_id = ?",
        (rerank_jobs.MAX_ATTEMPTS, jobsteps.stamp(-5), pid),
    )
    st = client.get(f"/api/feed/{pid}/rerank").json()
    assert (st["status"], st["error"]) == ("error", "stale")
    assert client.post(f"/api/feed/{pid}/rerank/tick").status_code == 286
    assert client.post(f"/api/feed/{pid}/rerank").json()["started"] is True  # a new check may start
    tick_until_done(client, f"/api/feed/{pid}/rerank/tick")
    assert client.get(f"/api/feed/{pid}/rerank").json()["status"] == "done"


def test_deep_check_tick_is_owner_only(env, steps):
    make_client, _ = env
    client, _, pid = make_client(FakeGemini())
    other, _, _ = make_client(FakeGemini())
    assert client.post(f"/api/feed/{pid}/rerank").status_code == 202
    assert other.post(f"/api/feed/{pid}/rerank/tick").status_code in (403, 404)


# ------------------------------------------------------------------------------------------------ LLM deadline


def test_llm_call_timeout_is_cut_to_the_callers_deadline():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.extensions["timeout"]))
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"ok": 1}'}]}}]})

    client = LLMClient("gemini:fake-model", keys={"gemini": "k"}, transport=httpx.MockTransport(handler))
    assert client.complete_json("FICTIONAL prompt one", deadline_s=7.0).data == {"ok": 1}
    assert seen[0]["read"] == pytest.approx(7.0, abs=0.5)  # nearer than the 40 s per-call limit
    assert client.complete_json("FICTIONAL prompt two", deadline_s=100.0).data == {"ok": 1}
    assert seen[1]["read"] == pytest.approx(client.timeout_s)


def test_a_deadline_timeout_does_not_cool_the_model_down():
    from joblens.llm import reset_cooldowns

    reset_cooldowns()

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("fake", request=request)

    client = LLMClient("gemini:fake-model", keys={"gemini": "k"}, transport=httpx.MockTransport(slow))
    assert client.complete_json("FICTIONAL prompt", deadline_s=3.0) is None
    assert client.all_cooling() is False  # our deadline, not the model's fault
    assert client.complete_json("FICTIONAL prompt", deadline_s=100.0) is None
    assert client.all_cooling() is True  # a full-length timeout still cools it
    reset_cooldowns()


# ------------------------------------------------------------------------------------------------ AI resume read


def test_resume_read_waits_for_a_tick_in_steps_mode(tmp_path, steps):
    from tests.test_profile_api import FakeLLM, db_rows, make_client, upload

    fake = FakeLLM()
    client, _ = make_client(tmp_path, fake)
    with client:
        body = upload(client).json()
        pid = body["profile_id"]
        assert body["llm"] == "pending" and fake.calls == 0  # no background task after the response
        assert client.get(body["poll"]).json()["llm"] == "pending"
        banner = client.get(f"/p/{pid}").text
        assert f'data-tick="/api/profile/{pid}/tick"' in banner
        assert client.post(f"/api/profile/{pid}/tick").status_code == 286  # read done inside this tick
        merged = client.get(body["poll"]).json()
        assert merged["status"] == "hybrid" and merged["llm"] == "done" and fake.calls == 1
        assert "kafka" not in {
            s.lower() for s in merged["profile"]["skills"]
        }  # the merge guard still applies
        assert client.post(f"/api/profile/{pid}/tick").status_code == 286 and fake.calls == 1
        row = db_rows(tmp_path, "SELECT llm_lease_until, llm_attempts FROM profiles WHERE id = ?", (pid,))[0]
        assert row == {"llm_lease_until": None, "llm_attempts": 1}


def test_resume_read_fails_cleanly_when_the_llm_is_down(tmp_path, steps):
    from tests.test_profile_api import FakeLLM, make_client, upload

    client, fake = make_client(tmp_path, FakeLLM(status=500))
    with client:
        body = upload(client).json()
        pid = body["profile_id"]
        assert tick_until_done(client, f"/api/profile/{pid}/tick") <= 1
        assert client.get(body["poll"]).json()["llm"] == "failed"  # the rules profile stays usable


def test_resume_read_tick_respects_the_lease_and_the_owner(tmp_path, steps):
    from tests.test_profile_api import FakeLLM, make_client, upload

    fake = FakeLLM()
    client, _ = make_client(tmp_path, fake)
    with client:
        pid = upload(client).json()["profile_id"]
        run(
            tmp_path / "api.db",
            "UPDATE profiles SET llm_lease_until = ? WHERE id = ?",
            (jobsteps.stamp(60), pid),
        )
        assert client.post(f"/api/profile/{pid}/tick").status_code == 200 and fake.calls == 0
        run(
            tmp_path / "api.db",
            "UPDATE profiles SET llm_lease_until = ?, llm_attempts = 9 WHERE id = ?",
            (jobsteps.stamp(-5), pid),
        )
        assert client.post(f"/api/profile/{pid}/tick").status_code == 286 and fake.calls == 0
        assert client.get(f"/api/profile/{pid}").json()["llm"] == "failed"  # out of leases: ends, never hangs
        client.cookies.clear()
        assert client.post(f"/api/profile/{pid}/tick").status_code == 401


def test_deep_check_tick_runs_a_pending_resume_read_first(env, steps):
    make_client, db = env
    fake = FakeGemini()
    client, _, pid = make_client(fake)
    assert client.post(f"/api/feed/{pid}/rerank").status_code == 202
    run(db, "UPDATE profiles SET llm_status = 'pending' WHERE id = ?", (pid,))
    assert client.post(f"/api/feed/{pid}/rerank/tick").status_code == 200  # this tick was the resume read
    assert one(db, "SELECT llm_attempts FROM profiles WHERE id = ?", (pid,))["llm_attempts"] == 1
    job = one(db, "SELECT status, params_json FROM rerank_jobs WHERE profile_id = ?", (pid,))
    assert (
        job["status"] == "queued" and '"waited": true' in job["params_json"]
    )  # the check has not ranked yet
    tick_until_done(client, f"/api/feed/{pid}/rerank/tick")
    # the fake answers the parse prompt with the wrong shape, so the read ends as failed after its second try;
    # the check then ranks the rules profile and finishes
    assert one(db, "SELECT llm_status FROM profiles WHERE id = ?", (pid,))["llm_status"] == "failed"
    assert client.get(f"/api/feed/{pid}/rerank").json()["status"] == "done"
