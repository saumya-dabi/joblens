"""Activation lane A (DR-026, ruling R1): the landing hero shows a LIVE cited result from the sample feed's cache.

When the cached sample ranking (joblens/web/sample.py) holds 3 deep-checked rows with a cited line or a cap line, the
hero window shows them (real open jobs, checked against the FICTIONAL sample resume); otherwise it is today's
fictional window, byte for byte. The landing request never ranks: a cold cache is primed in the background.

Fictional data only: the synthetic index from test_match_retrieve, the fictional sample resume, and test-local fixture
fits in the real engine's match_cache format (model id 'fixture-model').
"""

from __future__ import annotations

import dataclasses
import json
import re
import threading
import time
from types import SimpleNamespace

import pytest
from markupsafe import escape

from joblens.match.jdfit.engine import CAP_ONE_GAP
from joblens.match.jdfit.lines import resume_lines, resume_sha256
from joblens.profile import api as profile_api
from joblens.web import demo as D
from joblens.web import sample as S
from tests.test_redesign_feed_cards import chrome, page_file, show  # noqa: F401 - pytest fixture
from tests.test_redesign_feed_truth import fit_payload
from tests.test_sample_feed import _sample_top_ids, client  # noqa: F401 - pytest fixture

STATIC_CAPTION = (
    "Example: the ranked feed for Alex Rivera, product manager. Fictional resume, fictional jobs."
)
LIVE_LABEL = 'aria-label="Live example: real jobs ranked for a fictional sample resume"'
WIDTHS = [(320, 640), (360, 780), (390, 844), (412, 915), (768, 1024), (1024, 768), (1440, 900)]


def _lines() -> list:
    return resume_lines(D.sample(profile_api._as_of()).text)


def _seed(conn, specs: dict[int, dict]) -> None:
    """Fixture fits for the sample resume: job id -> fit_payload kwargs plus `score` and `line` (a resume line id);
    each seeded job is also seen live on Greenhouse (the synthetic index has no job_sources rows)."""
    rsha = resume_sha256(D.sample(profile_api._as_of()).text)
    conn.execute("INSERT OR IGNORE INTO sources(id, kind) VALUES ('greenhouse', 'ats')")
    for jid, spec in specs.items():
        spec = dict(spec)
        payload = fit_payload(spec.pop("score"), spec.pop("line"), **spec)
        conn.execute(
            "INSERT OR REPLACE INTO match_cache(resume_sha256, job_id, stage, result_json) VALUES (?, ?, 'rerank', ?)",
            (rsha, jid, json.dumps(payload)),
        )
        conn.execute(
            "INSERT OR IGNORE INTO job_sources(job_id, source_id, external_id, source_url) VALUES (?, 'greenhouse', ?, ?)",
            (jid, f"fixture-{jid}", f"https://example.com/jobs/{jid}"),
        )


def _three_checked(conn) -> dict[int, dict]:
    """The sample's top 3 jobs: a strong cited must-have, a capped row, a partial cited line."""
    ids = _sample_top_ids(conn, 3)
    specs = {
        ids[0]: {"score": 84, "line": "L5", "verdict": "strong"},
        ids[1]: {"score": CAP_ONE_GAP, "line": "L6", "capped": True, "gaps": ("PCI DSS compliance.",)},
        ids[2]: {"score": 66, "line": "L4", "verdict": "partial"},
    }
    _seed(conn, specs)
    return specs


def _window(page: str) -> str:
    hero = page.split('<section class="hero"', 1)[1].split("</section>", 1)[0]
    return hero.split('<div class="hero-window"', 1)[1]


def _rows(window: str) -> list[str]:
    return re.findall(r'<li class="hw-row">(.*?)</li>', window, re.S)


def _prime(client) -> None:  # noqa: F811 - a TestClient, not the fixture
    S.clear_cache()
    assert client.get(S.PATH).status_code == 200


def test_landing_shows_three_live_checked_rows_when_the_sample_is_checked(client):  # noqa: F811
    conn = client.app.state.db
    specs = _three_checked(conn)
    _prime(client)
    lines = {ln.id: ln.text for ln in _lines()}

    page = client.get("/").text
    win = _window(page)
    assert LIVE_LABEL in win and STATIC_CAPTION not in page
    rows = _rows(win)
    assert len(rows) == 3, win
    # the rows are the cached feed's first eligible items, in cached order
    (entry,) = S._cache.values()
    eligible = [int(it["job_id"]) for it in entry.items if it.get("fit")][:3]
    shown = []
    for row in rows:
        m = re.search(r'<p class="hw-title"><a href="/jobs/(\d+)">', row)
        assert m, row
        jid = int(m.group(1))
        shown.append(jid)
        assert jid in specs
        spec = specs[jid]
        if spec.get("capped"):
            assert f"Capped at {CAP_ONE_GAP}:" in row and "has no line in the sample resume." in row, row
            assert '<span class="req">PCI DSS compliance</span>' in row, row
            assert f"Score {CAP_ONE_GAP} out of 100, checked, capped at {CAP_ONE_GAP}." in row
        else:
            lid = spec["line"]
            pop = re.search(r'<span class="pop" role="tooltip" id="([^"]+)">(.*?)</span></span>', row, re.S)
            assert pop, row
            assert f"<q>{escape(lines[lid])}</q>" in pop.group(2), row
            # the popover says whose resume the line is from: the fictional sample's, never the visitor's
            assert f'<span class="pop-src">Line {lid[1:]} of the sample resume' in pop.group(2), row
            assert "your resume" not in row
            # the token opens the sample feed card with this same checked fit (the title opens the public job page)
            assert (
                f'<a class="tok" href="/jobs/sample#job-{jid}" aria-describedby="{pop.group(1)}">[{lid}]</a>'
                in row
            )
            assert "is-checked" in row and "is-estimate" not in row
        assert 'class="hw-co"' in row and 'class="hw-meta"' in row and "<span>via Greenhouse</span>" in row, (
            row
        )
    assert shown == eligible
    # every token's anchor exists on the sample feed, on the card for the same job (never a visitor profile's line)
    sample_page = client.get(S.PATH).text
    for jid in shown:
        if not specs[jid].get("capped"):
            card = sample_page.split(f'id="job-{jid}"', 1)
            assert len(card) == 2, jid
            assert f"<q>{escape(lines[specs[jid]['line']])}</q>" in card[1].split("</li>", 1)[0]
    cap = win.split('<p class="hw-caption">', 1)[1].split("</p>", 1)[0]
    assert cap == (
        "Live: real open jobs, checked against a fictional sample resume (Alex Rivera, product manager). "
        '<a href="/jobs/sample">See the full sample feed</a>'
    )
    total = entry.total
    assert f"<b>Ranked for a sample resume</b><span>Live · {total:,} jobs match, best fit first</span>" in win

    # the head counts with a thousands separator
    key = next(iter(S._cache))
    S._cache[key] = dataclasses.replace(entry, total=12345)
    assert "Live · 12,345 jobs match, best fit first" in _window(client.get("/").text)


def test_landing_keeps_the_fictional_window_on_a_cold_cache(client, monkeypatch):  # noqa: F811
    """A cold cache never ranks inside the landing request: the fictional window shows, unchanged."""
    _three_checked(client.app.state.db)
    S.clear_cache()

    def boom(conn):
        raise AssertionError("the landing request must never rank")

    monkeypatch.setattr(S, "_compute", boom)
    r = client.get("/")
    assert r.status_code == 200
    assert STATIC_CAPTION in r.text and LIVE_LABEL not in r.text
    assert 'aria-label="Example ranked feed, fictional"' in r.text

    S.clear_cache()


def _cold_landings(client, monkeypatch, warm_started: bool, n: int = 3) -> list[tuple]:  # noqa: F811
    """n cold landings with the background switch as in production (warmup.enabled: not pytest, a file database,
    JOBLENS_WARMUP unset); D.warm answers `warm_started` and never ranks. The keys of the refreshes they start."""
    primed: list[tuple] = []
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(D, "warm", lambda as_of, db=None: warm_started)
    monkeypatch.setattr(S, "_refresh_in_background", lambda key, db_path: primed.append(key))
    S.clear_cache()
    for _ in range(n):
        r = client.get("/")
        assert r.status_code == 200 and STATIC_CAPTION in r.text and LIVE_LABEL not in r.text
    S.clear_cache()
    return primed


def test_cold_landing_primes_one_background_refresh_when_nothing_else_ranks(client, monkeypatch):  # noqa: F811
    """With the background switch on, no warm-up running and no demo warm thread just started, a cold landing starts
    ONE background refresh, so the first view after a deploy primes the card; it still answers fictional at once."""
    assert client.app.state.warmup is None
    primed = _cold_landings(client, monkeypatch, warm_started=False)
    assert len(primed) == 1 and primed[0][0] == str(client.app.state.settings.db_path)


def test_cold_landing_never_primes_next_to_another_ranking(client, monkeypatch):  # noqa: F811
    """Finding 1: the prime is a full ranking. It never starts next to the startup warm-up (still running) or the
    demo warm thread this same landing just started: those rank already, and two rankings at once break the memory
    guard (and a prime racing the pre-check would cache a fit-less feed for TTL_S)."""
    assert _cold_landings(client, monkeypatch, warm_started=True) == []

    from joblens.match import warmup as W

    wu = W.Warmup(str(client.app.state.settings.db_path))
    monkeypatch.setattr(client.app.state, "warmup", wu)
    assert _cold_landings(client, monkeypatch, warm_started=False) == []
    wu.done.set()  # the warm-up finished: the next cold landing primes
    assert len(_cold_landings(client, monkeypatch, warm_started=False)) == 1


def test_cold_landing_prime_follows_the_warmup_switch(client, monkeypatch):  # noqa: F811
    """Finding 6: the prime uses the app's one background-work switch (warmup.enabled), not its own test-runner
    check: off with JOBLENS_WARMUP=0 and under pytest, so neither needs a fork in the view."""
    monkeypatch.setenv("JOBLENS_WARMUP", "0")
    assert _cold_landings(client, monkeypatch, warm_started=False) == []
    monkeypatch.delenv("JOBLENS_WARMUP")
    assert len(_cold_landings(client, monkeypatch, warm_started=False)) == 1
    # under pytest (the switch's own rule) nothing primes, whatever D.warm says
    primed: list[tuple] = []
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "x")
    monkeypatch.setattr(S, "_refresh_in_background", lambda key, db_path: primed.append(key))
    assert client.get("/").status_code == 200 and primed == []


def test_landing_survives_a_malformed_cached_fit(client, caplog):  # noqa: F811
    """Finding 4: a malformed cached fit (or a bug in the live path) never takes / down: it logs a warning and the
    hero keeps the fictional window, R1's safe default."""
    _three_checked(client.app.state.db)
    _prime(client)
    key, entry = next(iter(S._cache.items()))
    good = entry

    # a requirement that is not a dict: the row builder fails
    items = [dict(it) for it in entry.items]
    first = next(i for i, it in enumerate(items) if it.get("fit"))
    items[first]["fit"] = {**items[first]["fit"], "capped": False, "requirements": ["not a requirement"]}
    S._cache[key] = dataclasses.replace(good, items=items)
    caplog.clear()
    with caplog.at_level("WARNING", logger="joblens.web"):
        r = client.get("/")
    assert r.status_code == 200 and STATIC_CAPTION in r.text and LIVE_LABEL not in r.text
    assert any(rec.levelname == "WARNING" and rec.exc_info for rec in caplog.records), caplog.records

    # a value the live window cannot render: the template fails, the page still answers with the fictional window
    S._cache[key] = dataclasses.replace(good, total="many")
    caplog.clear()
    with caplog.at_level("WARNING", logger="joblens.web"):
        r = client.get("/")
    assert r.status_code == 200 and STATIC_CAPTION in r.text and LIVE_LABEL not in r.text
    assert any(rec.levelname == "WARNING" and rec.exc_info for rec in caplog.records), caplog.records

    S._cache[key] = good  # and the well-formed cache shows the live window again
    assert LIVE_LABEL in client.get("/").text
    S.clear_cache()


def test_cached_sample_feed_is_none_cold_and_primes_one_background_refresh(client, monkeypatch):  # noqa: F811
    """cached_sample_feed never ranks in the caller's thread: cold -> None and ONE background refresh (shared by
    concurrent callers); later calls get the cached entry; `:memory:` skips the refresh."""
    started, release = threading.Event(), threading.Event()
    calls: list[str] = []
    fake = S.SampleFeed(items=[], total=7, ranked_at=S.datetime.now(S.UTC), monotonic=time.monotonic())

    def slow(conn):
        calls.append(threading.current_thread().name)
        started.set()
        release.wait(5)
        return fake

    monkeypatch.setattr(S, "_compute", slow)
    S.clear_cache()
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=client.app.state.settings)))
    assert S.cached_sample_feed(req) is None
    assert started.wait(5)
    assert S.cached_sample_feed(req) is None  # still ranking: no second refresh
    release.set()
    for _ in range(100):
        if S.cached_sample_feed(req) is not None:
            break
        time.sleep(0.05)
    assert S.cached_sample_feed(req) is fake
    assert calls == ["sample-feed-refresh"]

    # stale: served as is, plus one background refresh
    key = next(iter(S._cache))
    S._cache[key] = dataclasses.replace(fake, monotonic=time.monotonic() - S.TTL_S - 1)
    started.clear()
    stale = S.cached_sample_feed(req)
    assert stale is not None and stale.total == 7
    assert started.wait(5)
    for _ in range(100):
        if S.cached_sample_feed(req) is fake:
            break
        time.sleep(0.05)
    assert S.cached_sample_feed(req) is fake
    assert calls == ["sample-feed-refresh", "sample-feed-refresh"]

    mem = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(settings=SimpleNamespace(db_path=":memory:")))
    )
    assert S.cached_sample_feed(mem) is None and len(calls) == 2
    S.clear_cache()


def test_landing_live_rows_skip_estimates_and_fallbacks(client, monkeypatch):  # noqa: F811
    conn = client.app.state.db
    ids = _sample_top_ids(conn, 5)
    _seed(conn, {jid: {"score": 80 - i, "line": "L5"} for i, jid in enumerate(ids[:4])})
    # a checked fit with neither a cited line nor a cap is not shown either
    gap_only = fit_payload(79, "L5", gaps=("Hands-on Kubernetes.",))
    gap_only["requirements"] = gap_only["requirements"][1:]
    rsha = resume_sha256(D.sample(profile_api._as_of()).text)
    conn.execute(
        "INSERT OR REPLACE INTO match_cache(resume_sha256, job_id, stage, result_json) VALUES (?, ?, 'rerank', ?)",
        (rsha, ids[4], json.dumps(gap_only)),
    )
    real = D.get_sample_fits
    fallback_id = ids[0]

    def with_fallback(c, job_ids):
        fits = real(c, job_ids)
        if fallback_id in fits:
            fits[fallback_id] = {**fits[fallback_id], "source": "fallback", "note": "budget"}
        return fits

    monkeypatch.setattr(D, "get_sample_fits", with_fallback)
    _prime(client)
    rows = _rows(_window(client.get("/").text))
    shown = [int(re.search(r'href="/jobs/(\d+)"', r).group(1)) for r in rows]
    assert len(shown) == 3 and fallback_id not in shown and ids[4] not in shown, shown
    assert set(shown) == set(ids[1:4])

    # only 2 eligible rows (one fallback, one gap-only, the rest estimates): the fictional window
    conn.execute("DELETE FROM match_cache WHERE stage = 'rerank' AND job_id IN (?, ?)", (ids[2], ids[3]))
    _prime(client)
    page = client.get("/").text
    assert STATIC_CAPTION in page and LIVE_LABEL not in page


def test_landing_live_rows_escape_job_text(client):  # noqa: F811
    conn = client.app.state.db
    specs = _three_checked(conn)
    jid = next(iter(specs))
    conn.execute(
        "UPDATE jobs SET title = ?, company_name = ? WHERE id = ?",
        ("PM <script>x</script>", "Acme <b>&</b> Co", jid),
    )
    _prime(client)
    page = client.get("/").text
    win = _window(page)
    assert LIVE_LABEL in win
    assert "<script>x</script>" not in page and "<b>&</b>" not in page
    assert "PM &lt;script&gt;x&lt;/script&gt;" in win and "Acme &lt;b&gt;&amp;&lt;/b&gt; Co" in win


def test_static_window_is_unchanged_when_not_live(client):  # noqa: F811
    """R1: without 3 live rows the hero window is today's fictional window (the AI-help line above it changed)."""
    page = client.get("/").text
    win = _window(page)
    assert 'role="group" aria-label="Example ranked feed, fictional">' in page
    assert "<b>Your ranked jobs</b><span>Example · 610 jobs match, best fit first</span>" in win
    assert len(_rows(win)) == 3 and STATIC_CAPTION in win and 'href="/jobs/' not in win.split("</ol>", 1)[0]
    assert (
        '<p class="ai-help" id="hero-ai-help">On: your resume text goes to a free AI provider, and the deep check of '
        "your top 10 starts when your feed opens (it uses 1 of your 3 free deep checks today unless you sign in). "
        "Off: nothing leaves JobLens.</p>"
    ) in page


# 130 characters with spaces, and a 69-character unbroken company token (the longest real content, PLAN layout rule).
LONG_TITLE = (
    "Senior Principal Product Manager, Enterprise Payments Platform Reliability and Developer Experience "
    "(Contract to Hire, APAC, EMEA)"
)
LONG_CO = "Semtech_Semiconductor_(Malaysia)_Sdn_Bhd_International_Holdings_Group"
LONG_REQ = (
    "Experience taking machine-learning products to market at enterprise scale across regulated markets."
)

FIT_JS = """(async () => {
  const vw = document.documentElement.clientWidth, win = document.querySelector('.hero-window');
  const wr = win.getBoundingClientRect(), bad = [];
  if (wr.left < -0.5 || wr.right > vw + 0.5) bad.push('window outside viewport ' + wr.left + '..' + wr.right);
  if (win.scrollWidth > win.clientWidth + 1) bad.push('window scrolls ' + win.scrollWidth + '>' + win.clientWidth);
  for (const row of win.querySelectorAll('.hw-row')) {
    const rr = row.getBoundingClientRect();
    for (const el of row.querySelectorAll('.hw-body > *')) {
      const r = el.getBoundingClientRect();
      if (r.left < rr.left - 0.5 || r.right > rr.right + 0.5) bad.push('box ' + el.className + ' ' + r.right + '>' + rr.right);
      const tw = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      for (let n = tw.nextNode(); n; n = tw.nextNode()) {
        if (!n.textContent.trim() || n.parentElement.closest('.pop, .visually-hidden')) continue;
        const rg = document.createRange(); rg.selectNodeContents(n);
        for (const t of rg.getClientRects())
          if (t.width >= 1 && (t.left < rr.left - 0.5 || t.right > rr.right + 0.5))
            bad.push('text ' + el.className + ' "' + n.textContent.trim().slice(0, 20) + '" ' + Math.round(t.right) + '>' + Math.round(rr.right));
      }
    }
  }
  const tok = win.querySelector('.hw-line .tok');
  tok.scrollIntoView({ block: 'center' });
  await new Promise(r => setTimeout(r, 50));
  tok.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
  tok.focus();
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  await new Promise(r => setTimeout(r, 200));
  const pop = tok.closest('.tok-wrap').querySelector('.pop'), p = pop.getBoundingClientRect();
  const shown = getComputedStyle(pop).display !== 'none' && p.width > 0;
  if (!shown) bad.push('popover not shown');
  if (p.left < -0.5 || p.right > vw + 0.5) bad.push('popover outside viewport ' + p.left + '..' + p.right + ' vw=' + vw);
  return { bad, sw: document.documentElement.scrollWidth, vw };
})()"""


@pytest.mark.parametrize("w,h", WIDTHS)
def test_live_hero_fits_at_every_width(client, chrome, tmp_path, w, h):  # noqa: F811
    conn = client.app.state.db
    ids = _sample_top_ids(conn, 3)
    _seed(
        conn,
        {
            ids[0]: {"score": 84, "line": "L5", "verdict": "strong", "credit": LONG_REQ},
            ids[1]: {"score": CAP_ONE_GAP, "line": "L6", "capped": True, "gaps": (LONG_REQ,)},
            ids[2]: {"score": 66, "line": "L4", "verdict": "partial", "credit": LONG_REQ},
        },
    )
    assert len(LONG_TITLE) == 130 and len(LONG_CO) == 69
    _prime(client)
    # the longest content goes straight into the cached ranking the landing reads (renaming the jobs in the index
    # would change the ranking itself: one company name for all trips the feed's per-company cap)
    key, entry = next(iter(S._cache.items()))
    items = [
        {**it, "title": LONG_TITLE, "company_name": LONG_CO, "location": "Bengaluru, Karnataka, India"}
        for it in entry.items
    ]
    S._cache[key] = dataclasses.replace(entry, items=items)
    page = client.get("/").text
    assert LIVE_LABEL in page and page.count(LONG_TITLE) >= 3
    f = page_file(page, tmp_path, f"hero-live-{w}.html")
    show(chrome, f, w, h, mobile=w < 1061, touch=w < 1061)
    m = chrome.eval(FIT_JS)
    assert m["bad"] == [], (w, m)
    assert m["sw"] <= w, (w, m)
