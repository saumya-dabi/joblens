#!/usr/bin/env python3
"""PostHog insights and dashboards for JobLens and the portfolio (spec 2026-11-05 section 7, DR-027).

Idempotent: dashboards and insights are looked up by exact name and updated in place, and text tiles
are matched by their first line, so a second run creates nothing new.

Usage:
    python docs/ops/posthog_dashboards.py            # upsert everything, then verify
    python docs/ops/posthog_dashboards.py --check    # only run every insight query through /query (creates nothing)
    python docs/ops/posthog_dashboards.py --verify   # only verify existing objects (creates nothing)

Auth: POSTHOG_PERSONAL_API_KEY from the environment, else /home/opc/.hermes/.env; sent only in an
Authorization: Bearer header. It is never printed or written anywhere.

Scope: creates/updates insights, dashboards and dashboard tiles only. Never changes project settings,
never deletes anything, never sends events.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

API = "https://us.posthog.com"
PROJECT = 712125
ENV_FILE = "/home/opc/.hermes/.env"
UI = f"{API}/project/{PROJECT}"


# --------------------------------------------------------------------------- HTTP


def _key() -> str:
    import os

    given = os.environ.get("POSTHOG_PERSONAL_API_KEY", "").strip()
    if given:
        return given
    with open(ENV_FILE, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line.startswith("export "):
                line = line[len("export ") :]
            if line.startswith("POSTHOG_PERSONAL_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("POSTHOG_PERSONAL_API_KEY not found in " + ENV_FILE)


_KEY = None


def call(method: str, path: str, body=None, timeout: int = 120) -> tuple[int, Any]:
    """Return (status, parsed JSON or text). Never raises on HTTP errors."""
    global _KEY
    if _KEY is None:
        _KEY = _key()
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        API + path,
        method=method,
        data=data,
        headers={"Authorization": "Bearer " + _KEY, "Content-Type": "application/json"},
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            if exc.code == 429 and attempt < 3:
                time.sleep(10 * (attempt + 1))
                continue
            try:
                return exc.code, json.loads(text)
            except ValueError:
                return exc.code, text[:2000]
    return 0, "retries exhausted"


def ok(status: int, payload: Any, what: str) -> Any:
    if status not in (200, 201, 202):
        raise SystemExit(f"FAILED {what}: HTTP {status}: {json.dumps(payload)[:1500]}")
    return payload


def paged(path: str) -> list[dict]:
    out: list[dict] = []
    url = path
    while url:
        status, page = call("GET", url)
        ok(status, page, "GET " + url)
        out.extend(page.get("results", []))
        nxt = page.get("next")
        url = nxt[len(API) :] if nxt else None
    return out


# --------------------------------------------------------------------------- query builders


def ev(key: str, value, operator: str = "exact") -> dict:
    return {"type": "event", "key": key, "operator": operator, "value": value}


def hogql(expr: str) -> dict:
    return {"type": "hogql", "key": expr}


APP_JL = ev("app", ["joblens"])
APP_PF = ev("app", ["portfolio"])
ACCOUNTS = hogql("startsWith(distinct_id, 'u_')")
GUESTS = hogql("startsWith(distinct_id, 'g_')")
ACTIVATED = [
    hogql("event IN ('deep_check_completed', 'fit_report_completed')"),
    ev("status", ["done", "partial"]),
    # the /demo profile and sample-resume reports are not real seekers (spec 6.1 `is_demo`)
    hogql("coalesce(properties.is_demo, false) != true"),
]

# QA sessions that are not internal by IP: the 2026-11-06 live checks through Cloudflare WARP (a fresh guest IP so the
# AI path runs). Their ids never recur (g_ is per session, v_ is salted per day), so excluding them is exact. Any new QA
# run from a non-VM IP must add its ids here (or run from the VM, whose events carry internal=true).
QA_IDS = (
    "d_ce1e45b1e6a14927",
    "g_1d820e1f851b76f7cc0f",
    "g_64a4a34996d103efc87a",
    "v_f3bdfd7bacb9c0bf",
)
QA_EXCLUDE = "distinct_id NOT IN (" + ", ".join(f"'{i}'" for i in QA_IDS) + ")"
# Project test-account filters (every insight here sets filterTestAccounts): the internal cohort, internal=true events
# (VM + internal emails), and the QA ids above.
TEST_FILTERS = [
    {"key": "id", "type": "cohort", "value": 692984, "operator": "not_in"},
    {"key": "internal", "type": "event", "value": ["true"], "operator": "is_not"},
    {"key": QA_EXCLUDE, "type": "hogql", "value": None},
]
REAL_TRAFFIC = "coalesce(properties.internal, false) != true AND " + QA_EXCLUDE

# Spec 7: visit -> activation without merging people. A guest session's first event carries `visitor_id` (the v_ id of
# the request that started it), so v_ pageviews join to g_ sessions, and g_ sessions to their activation events.
VISIT_TO_ACTIVATION = """
SELECT toStartOfWeek(v.day) AS week, count(DISTINCT v.vid) AS visitors,
       count(DISTINCT s.vid) AS started_a_session, count(DISTINCT a.vid) AS activated
FROM (
  SELECT distinct_id AS vid, toDate(min(timestamp)) AS day FROM events
  WHERE event = '$pageview' AND properties.app = 'joblens' AND startsWith(distinct_id, 'v_')
    AND timestamp > now() - INTERVAL 90 DAY AND {real}
  GROUP BY distinct_id
) AS v
LEFT JOIN (
  SELECT properties.visitor_id AS vid FROM events
  WHERE event IN ('resume_uploaded', 'demo_started', 'fit_check_started') AND properties.app = 'joblens'
    AND properties.visitor_id IS NOT NULL AND timestamp > now() - INTERVAL 90 DAY AND {real}
  GROUP BY properties.visitor_id
) AS s ON s.vid = v.vid
LEFT JOIN (
  SELECT s2.vid AS vid FROM (
    SELECT properties.visitor_id AS vid, distinct_id AS gid FROM events
    WHERE event IN ('resume_uploaded', 'demo_started', 'fit_check_started') AND properties.app = 'joblens'
      AND properties.visitor_id IS NOT NULL AND timestamp > now() - INTERVAL 90 DAY AND {real}
  ) AS s2
  INNER JOIN (
    SELECT DISTINCT distinct_id AS gid FROM events
    WHERE event IN ('deep_check_completed', 'fit_report_completed') AND properties.app = 'joblens'
      AND properties.status IN ('done', 'partial') AND coalesce(properties.is_demo, false) != true
      AND timestamp > now() - INTERVAL 90 DAY AND {real}
  ) AS act ON act.gid = s2.gid
) AS a ON a.vid = v.vid
GROUP BY week ORDER BY week DESC
""".replace("{real}", REAL_TRAFFIC)


# DR-049: the funnel's visitors. Server pageviews also come from scanners and scripts that never run JavaScript (on
# 2026-12-18, 3,388 landing ids in 6 weeks, 288 with a second page, 1,218 more that landed on a 404), so a visit
# counts here only from a browser user agent on a real page. The 2026-12-18 delivery probes are left out by their agent.
PROBES = "NOT (coalesce(properties.$raw_user_agent, '') ILIKE '%jl-delivery-probe%')"
REAL = "properties.app = 'joblens' AND " + REAL_TRAFFIC + " AND " + PROBES
PEOPLE = (
    REAL + " AND NOT match(lower(coalesce(properties.$raw_user_agent, '')), "
    "'headless|lighthouse|playwright|puppeteer|python|curl|wget|httpx|go-http|node|java/|okhttp|scrapy|^$')"
)

# DR-049: visit to value per week, one row per anonymous visitor (v_), joined to its guest session through
# `visitor_id` (no people merged, spec 5). js_confirmed and file_chosen exist from DR-049's deploy onward.
STITCHED = """
SELECT toStartOfWeek(v.t0) AS week,
  count() AS landed,
  countIf(v.pvs >= 2) AS second_page,
  countIf(coalesce(b.ready, 0) > 0) AS js_confirmed,
  countIf(coalesce(b.chosen, 0) > 0) AS file_chosen,
  countIf(coalesce(s.up, 0) > 0) AS uploaded,
  countIf(coalesce(s.dm, 0) > 0) AS demo,
  countIf(coalesce(g.feed, 0) > 0) AS feed,
  countIf(coalesce(g.dcr, 0) > 0) AS deep_check_asked,
  countIf(coalesce(g.df, 0) > 0) AS first_checked_score,
  countIf(coalesce(g.dc, 0) > 0) AS deep_check_done,
  countIf(coalesce(g.intent, 0) > 0) AS saved_or_applied,
  countIf(coalesce(g.si, 0) > 0) AS signed_in
FROM (
  SELECT distinct_id AS vid, min(timestamp) AS t0, countIf(toInt(properties.status) < 400) AS pvs,
         argMin(properties.$pathname, timestamp) AS ep
  FROM events
  WHERE event = '$pageview' AND startsWith(distinct_id, 'v_') AND timestamp > now() - INTERVAL 90 DAY AND {people}
  GROUP BY distinct_id
  HAVING ep != '(not found)'
) AS v
LEFT JOIN (
  SELECT distinct_id AS vid, countIf(event = 'page_ready') AS ready, countIf(event = 'resume_file_chosen') AS chosen
  FROM events
  WHERE event IN ('page_ready', 'resume_file_chosen') AND timestamp > now() - INTERVAL 90 DAY AND {real}
  GROUP BY distinct_id
) AS b ON b.vid = v.vid
LEFT JOIN (
  SELECT properties.visitor_id AS vid, countIf(event = 'resume_uploaded') AS up, countIf(event = 'demo_started') AS dm
  FROM events
  WHERE event IN ('resume_uploaded', 'demo_started', 'fit_check_started') AND properties.visitor_id IS NOT NULL
    AND timestamp > now() - INTERVAL 90 DAY AND {real}
  GROUP BY properties.visitor_id
) AS s ON s.vid = v.vid
LEFT JOIN (
  SELECT m.vid AS vid, sum(e.feed) AS feed, sum(e.dcr) AS dcr, sum(e.df) AS df, sum(e.dc) AS dc,
         sum(e.intent) AS intent, sum(e.si) AS si
  FROM (
    SELECT DISTINCT properties.visitor_id AS vid, distinct_id AS gid FROM events
    WHERE event IN ('resume_uploaded', 'demo_started', 'fit_check_started') AND properties.visitor_id IS NOT NULL
      AND timestamp > now() - INTERVAL 90 DAY AND {real}
  ) AS m
  INNER JOIN (
    SELECT distinct_id AS gid,
      countIf(event = 'feed_viewed') AS feed,
      countIf(event = 'deep_check_requested') AS dcr,
      countIf(event = 'deep_check_first_result' AND coalesce(properties.is_demo, false) != true) AS df,
      countIf(event = 'deep_check_completed' AND properties.status IN ('done', 'partial')
              AND coalesce(properties.is_demo, false) != true) AS dc,
      countIf(event IN ('job_saved', 'apply_clicked')) AS intent,
      countIf(event = 'signed_in') AS si
    FROM events
    WHERE timestamp > now() - INTERVAL 90 DAY AND {real}
    GROUP BY distinct_id
  ) AS e ON e.gid = m.gid
  GROUP BY m.vid
) AS g ON g.vid = v.vid
GROUP BY week
ORDER BY week DESC
""".replace("{people}", PEOPLE).replace("{real}", REAL)

ENTRY_PAGES = """
SELECT ep AS entry_page, count() AS visitors, countIf(pvs >= 2) AS saw_a_second_page,
       round(100 * countIf(pvs >= 2) / count(), 1) AS second_page_pct
FROM (
  SELECT distinct_id, argMin(properties.$pathname, timestamp) AS ep, countIf(toInt(properties.status) < 400) AS pvs
  FROM events
  WHERE event = '$pageview' AND startsWith(distinct_id, 'v_') AND timestamp > now() - INTERVAL 30 DAY AND {people}
  GROUP BY distinct_id
)
GROUP BY ep ORDER BY visitors DESC LIMIT 20
""".replace("{people}", PEOPLE)

SOURCES = """
SELECT src AS source, count() AS visitors, countIf(pvs >= 2) AS saw_a_second_page,
       round(100 * countIf(pvs >= 2) / count(), 1) AS second_page_pct
FROM (
  SELECT distinct_id,
    argMin(coalesce(nullIf(properties.utm_source, ''), properties.$referring_domain, '(direct)'), timestamp) AS src,
    argMin(properties.$pathname, timestamp) AS ep, countIf(toInt(properties.status) < 400) AS pvs
  FROM events
  WHERE event = '$pageview' AND startsWith(distinct_id, 'v_') AND timestamp > now() - INTERVAL 30 DAY AND {people}
  GROUP BY distinct_id
  HAVING ep != '(not found)'
)
GROUP BY src ORDER BY visitors DESC LIMIT 15
""".replace("{people}", PEOPLE)

TRAFFIC_QUALITY = """
SELECT toDate(timestamp) AS day,
  countIf(properties.$pathname = '(not found)') AS pageviews_404,
  countIf(properties.$pathname != '(not found)' AND match(lower(coalesce(properties.$raw_user_agent, '')),
    'headless|lighthouse|playwright|puppeteer|python|curl|wget|httpx|go-http|node|java/|okhttp|scrapy|^$')) AS scripted,
  countIf(properties.$pathname != '(not found)' AND NOT match(lower(coalesce(properties.$raw_user_agent, '')),
    'headless|lighthouse|playwright|puppeteer|python|curl|wget|httpx|go-http|node|java/|okhttp|scrapy|^$')) AS browser_pages
FROM events
WHERE event = '$pageview' AND timestamp > now() - INTERVAL 30 DAY AND {real}
GROUP BY day ORDER BY day DESC
""".replace("{real}", REAL)

TRACKED_EVENTS = [
    "resume_uploaded", "resume_parsed", "demo_started", "feed_viewed", "job_viewed", "deep_check_requested",
    "deep_check_first_result", "deep_check_completed", "job_saved", "apply_clicked", "signin_started", "signed_in",
    "page_ready", "resume_file_chosen", "limit_reached", "$exception",
]  # fmt: skip


def node(event, name=None, math=None, props=None, **extra) -> dict:
    n = {"kind": "EventsNode", "event": event, "name": name or event or "All events"}
    if math:
        n["math"] = math
    if props:
        n["properties"] = props
    n.update(extra)
    return n


def trends(
    series,
    app,
    *,
    interval="day",
    date_from="-30d",
    breakdown=None,
    breakdowns=None,
    display="ActionsLineGraph",
    trends_filter=None,
) -> dict:
    src = {
        "kind": "TrendsQuery",
        "series": series,
        "interval": interval,
        "dateRange": {"date_from": date_from},
        "properties": [app],
        "filterTestAccounts": True,
        "trendsFilter": {"display": display, **(trends_filter or {})},
    }
    if breakdown:
        prop, btype = breakdown if isinstance(breakdown, tuple) else (breakdown, "event")
        src["breakdownFilter"] = {"breakdown": prop, "breakdown_type": btype, "breakdown_limit": 25}
    if breakdowns:
        src["breakdownFilter"] = {
            "breakdowns": [{"property": p, "type": "event"} for p in breakdowns],
            "breakdown_limit": 25,
        }
    return src


def funnel(series, app, *, date_from="-30d", funnels_filter=None) -> dict:
    return {
        "kind": "FunnelsQuery",
        "series": series,
        "dateRange": {"date_from": date_from},
        "properties": [app],
        "filterTestAccounts": True,
        "funnelsFilter": funnels_filter or {},
    }


UNIQUE_IDS = {"math": "hogql", "math_hogql": "count(DISTINCT distinct_id)"}


# --------------------------------------------------------------------------- the catalogue

DASH_ACT = "JobLens · activation"
DASH_HEALTH = "JobLens · health"
DASH_PF = "Portfolio · recruiter signals"

DASHBOARDS = {
    DASH_ACT: "Is JobLens activating seekers? WAS, the visit-to-intent funnel, limits and sign-in. "
    "Server-side events, app=joblens, test accounts filtered. Built by docs/ops/posthog_dashboards.py.",
    DASH_HEALTH: "Is JobLens healthy? Exceptions, upload failures, Gemini calls and latency, deep-check "
    "fallbacks. Server-side events, app=joblens, test accounts filtered. Built by docs/ops/posthog_dashboards.py.",
    DASH_PF: "Are recruiters engaging with saumya.dabi.live? Visitors, résumé downloads, contact/demo "
    "clicks, reads, subscribes. posthog-js, app=portfolio, test accounts filtered. Built by docs/ops/posthog_dashboards.py.",
}

TEXT_TILES = {
    DASH_ACT: (
        "### How to read WAS\n"
        "**WAS** = weekly unique ids with `deep_check_completed` or `fit_report_completed` in status "
        "`done`/`partial`.\n\n"
        "- **accounts (u_)** are people: a signed-in user keeps one id.\n"
        "- **guest sessions (g_)** are *sessions*, not people: a guest gets a new id per JobLens session "
        "and no tracking cookie is set, so a returning guest counts again.\n"
        "- **accounts + guest sessions** is their sum, never read it as unique people.\n\n"
        "The funnel counts unique `$session_id`s (one per browser visit across `v_` → `g_` → `u_`).\n\n"
        "### DR-049: read the stitched table first\n"
        "- **People-like visitors** = `v_` ids with a browser user agent that landed on a real page. Server pageviews "
        "also count scanners; `js_confirmed` (`page_ready`) is the stronger test from DR-049's deploy on.\n"
        "- `v_` is salted per day, so a row is a visit-day, not a person. Small numbers: read counts, not rates."
    ),
    DASH_PF: (
        "### Portfolio · recruiter signals\n"
        "All events come from posthog-js with `app = portfolio`; browsers marked with `?internal=1` "
        "carry `internal: true` and are removed by the test-account filter. Visitors are unique "
        "browsers (first-party storage), not people. `archive_filtered` is folded into "
        "`layer_view_changed` (not charted here)."
    ),
}

FUNNEL_STEPS = [
    node("$pageview", "Visit ($pageview)"),
    node(
        None,
        "Session started (upload / demo / fit check)",
        props=[hogql("event IN ('resume_uploaded', 'demo_started', 'fit_check_started')")],
    ),
    node("feed_viewed"),
    node("deep_check_completed"),
    node(
        None, "Intent (job_saved or apply_clicked)", props=[hogql("event IN ('job_saved', 'apply_clicked')")]
    ),
]

INSIGHTS = [
    # ---------------------------------------------------------------- JobLens · activation
    {
        "name": "JL · WAS (weekly activated seekers): accounts + guest sessions",
        "description": "How many unique ids finished a deep check or fit report (done/partial) each week: "
        "accounts (u_, people) and guest sessions (g_, a new id per session, so sessions not people), "
        "plus their sum.",
        "dashboard": DASH_ACT,
        "source": trends(
            [
                node(None, "accounts (u_)", props=ACTIVATED + [ACCOUNTS], **UNIQUE_IDS),
                node(None, "guest sessions (g_)", props=ACTIVATED + [GUESTS], **UNIQUE_IDS),
            ],
            APP_JL,
            interval="week",
            date_from="-90d",
            trends_filter={
                "formulaNodes": [
                    {"formula": "A", "custom_name": "accounts (u_)"},
                    {"formula": "B", "custom_name": "guest sessions (g_)"},
                    {"formula": "A + B", "custom_name": "accounts + guest sessions"},
                ]
            },
        ),
    },
    {
        "name": "JL · Activation funnel by unique sessions",
        "description": "Of browser visits (unique $session_id), how many start a session (upload, demo or fit "
        "check), view the feed, finish a deep check, then save a job or click apply? Caveat (DR-049): on Vercel the "
        "$session_id is kept per function instance, so one visit can split; read the stitched table instead.",
        "dashboard": DASH_ACT,
        "source": funnel(
            FUNNEL_STEPS,
            APP_JL,
            funnels_filter={
                "funnelAggregateByHogQL": "properties.$session_id",
                "funnelVizType": "steps",
                "funnelOrderType": "ordered",
                "funnelWindowInterval": 1,
                "funnelWindowIntervalUnit": "day",
            },
        ),
    },
    {
        "name": "JL · Visit to activation (weekly, by visitor id)",
        "description": "Of anonymous visitors (v_ ids with a pageview), how many started a session (upload, demo or "
        "fit check, joined through visitor_id) and how many of those sessions finished a deep check or fit "
        "report? Joined in SQL, no people merged (spec 5).",
        "dashboard": DASH_ACT,
        "source": {"kind": "HogQLQuery", "query": VISIT_TO_ACTIVATION},
        "table": True,
    },
    {
        "name": "JL · limit_reached by limit",
        "description": "Which guest or global limit (guest deep checks, resume reads, AI budget, cooling, rate "
        "limit) changed what users got, per day?",
        "dashboard": DASH_ACT,
        "source": trends([node("limit_reached")], APP_JL, breakdown="limit", display="ActionsBar"),
    },
    {
        "name": "JL · Sign-in starts vs completes",
        "description": "How many sign-ins are started (/auth/login) versus completed (OAuth callback success) "
        "per day?",
        "dashboard": DASH_ACT,
        "source": trends([node("signin_started", "Sign-in started"), node("signed_in", "Signed in")], APP_JL),
    },
    {
        "name": "JL · Visit to value, stitched (weekly, people-like visitors)",
        "description": "DR-049. Each anonymous browser visitor (v_, browser user agent, landed on a real page) and how "
        "far it got: a second page, JavaScript ran (page_ready), a resume file picked, uploaded or demo, feed, deep "
        "check asked, first checked score, deep check done, saved or applied, signed in. Joined through visitor_id; "
        "v_ is salted per day, so a visitor is a visit-day, not a person.",
        "dashboard": DASH_ACT,
        "source": {"kind": "HogQLQuery", "query": STITCHED},
        "table": True,
    },
    {
        "name": "JL · Entry pages, people-like visitors (30 days)",
        "description": "DR-049. Where browser visitors land and how many open a second page.",
        "dashboard": DASH_ACT,
        "source": {"kind": "HogQLQuery", "query": ENTRY_PAGES},
        "table": True,
    },
    {
        "name": "JL · Sources, people-like visitors (30 days)",
        "description": "DR-049. Which referrer or utm_source sends browser visitors, and how many open a second page.",
        "dashboard": DASH_ACT,
        "source": {"kind": "HogQLQuery", "query": SOURCES},
        "table": True,
    },
    {
        "name": "JL · Sign-in: prompt, start from a page, completed (weekly)",
        "description": "DR-049. signin_started also counts scanners that GET every sign-in link; from_page=true keeps "
        "the starts that came from a JobLens page (same-site referer).",
        "dashboard": DASH_ACT,
        "source": trends(
            [
                node("signin_prompt_opened", "Sign-in prompt opened"),
                node("signin_started", "Started from a JobLens page", props=[ev("from_page", ["true"])]),
                node("signed_in", "Signed in"),
            ],
            APP_JL,
            interval="week",
            date_from="-90d",
        ),
    },
    {
        "name": "JL · Time to first checked score, p50 / p90 seconds (weekly)",
        "description": "DR-041. Seconds from queueing a deep check to its first checked score, real (non-demo) checks.",
        "dashboard": DASH_ACT,
        "source": trends(
            [
                node(
                    "deep_check_first_result",
                    "p50",
                    math="median",
                    math_property="seconds",
                    props=[hogql("coalesce(properties.is_demo, false) != true")],
                ),
                node(
                    "deep_check_first_result",
                    "p90",
                    math="p90",
                    math_property="seconds",
                    props=[hogql("coalesce(properties.is_demo, false) != true")],
                ),
            ],
            APP_JL,
            interval="week",
            date_from="-90d",
            trends_filter={"aggregationAxisFormat": "duration"},
        ),
    },
    {
        "name": "JL · Deep-check verdicts by band (J6, weekly)",
        "description": "DR-049. How AI-checked scores fall on finished real deep checks: High (70+), Medium (50-69), "
        'Low (under 50). A feed where Low dominates reads as "not qualified" (J6).',
        "dashboard": DASH_ACT,
        "source": trends(
            [
                node(
                    "deep_check_completed",
                    "High",
                    math="sum",
                    math_property="band_high",
                    props=[hogql("coalesce(properties.is_demo, false) != true")],
                ),
                node(
                    "deep_check_completed",
                    "Medium",
                    math="sum",
                    math_property="band_medium",
                    props=[hogql("coalesce(properties.is_demo, false) != true")],
                ),
                node(
                    "deep_check_completed",
                    "Low",
                    math="sum",
                    math_property="band_low",
                    props=[hogql("coalesce(properties.is_demo, false) != true")],
                ),
            ],
            APP_JL,
            interval="week",
            date_from="-90d",
            display="ActionsBar",
        ),
    },
    # ---------------------------------------------------------------- JobLens · health
    {
        "name": "JL · $exception by path",
        "description": "Which routes raise server exceptions, per day (path normalised to the route template)?",
        "dashboard": DASH_HEALTH,
        "source": trends([node("$exception")], APP_JL, breakdown="path", display="ActionsBar"),
    },
    {
        "name": "JL · resume_upload_failed by reason",
        "description": "Why are resume uploads rejected (too large, unsupported type, password, no text, "
        "malformed, no file)?",
        "dashboard": DASH_HEALTH,
        "source": trends([node("resume_upload_failed")], APP_JL, breakdown="reason", display="ActionsBar"),
    },
    {
        "name": "JL · AI calls ($ai_generation) by outcome",
        "description": "How do Gemini call attempts end (ok, rotated, 429, 5xx, timeout, bad_json), per day?",
        "dashboard": DASH_HEALTH,
        "source": trends([node("$ai_generation")], APP_JL, breakdown="outcome", display="ActionsBar"),
    },
    {
        "name": "JL · AI calls ($ai_generation) by model",
        "description": "Which Gemini models take the call attempts, per day?",
        "dashboard": DASH_HEALTH,
        "source": trends([node("$ai_generation")], APP_JL, breakdown="$ai_model", display="ActionsBar"),
    },
    {
        "name": "JL · AI latency p50 / p95 by model",
        "description": "How slow are Gemini calls: median and 95th percentile $ai_latency (seconds) per model, "
        "per day?",
        "dashboard": DASH_HEALTH,
        "source": trends(
            [
                node("$ai_generation", "p50 latency", math="median", math_property="$ai_latency"),
                node("$ai_generation", "p95 latency", math="p95", math_property="$ai_latency"),
            ],
            APP_JL,
            breakdown="$ai_model",
            trends_filter={"aggregationAxisFormat": "duration"},
        ),
    },
    {
        "name": "JL · Deep-check fallback share",
        "description": "What share of finished deep checks fell back to the rules-only ranking "
        "(status=fallback / all deep_check_completed), per week?",
        "dashboard": DASH_HEALTH,
        "source": trends(
            [
                node("deep_check_completed", "fallback", props=[ev("status", ["fallback"])]),
                node("deep_check_completed", "all deep checks"),
            ],
            APP_JL,
            interval="week",
            date_from="-90d",
            trends_filter={
                "formulaNodes": [{"formula": "A / B * 100", "custom_name": "fallback share (%)"}],
                "aggregationAxisFormat": "percentage",
            },
        ),
    },
    {
        "name": "JL · Tracked events per day (a gap means broken tracking)",
        "description": "DR-049. Daily count of each funnel event. An event that drops to zero while pageviews go on "
        "is a tracking break or a dead step.",
        "dashboard": DASH_HEALTH,
        "source": trends(
            [
                node(
                    None,
                    "events",
                    props=[hogql("event IN (" + ", ".join(f"'{e}'" for e in TRACKED_EVENTS) + ")")],
                )
            ],
            APP_JL,
            breakdown=("event", "hogql"),
            display="ActionsBar",
        ),
    },
    {
        "name": "JL · Traffic quality per day (404 probes, scripts, browser pages)",
        "description": "DR-049. Pageviews split into 404s (path probes), scripted or headless clients, and browser "
        "pages. Only the last feeds the funnel.",
        "dashboard": DASH_HEALTH,
        "source": {"kind": "HogQLQuery", "query": TRAFFIC_QUALITY},
        "table": True,
    },
    {
        "name": "JL · Server time per page, p95 ms, cold vs warm",
        "description": "DR-049 (J8). The handler's time for full pages (server_ms), p95, split by cold (the first "
        "request a new function instance served) and warm.",
        "dashboard": DASH_HEALTH,
        "source": trends(
            [
                node(
                    "$pageview",
                    "p95 server_ms",
                    math="p95",
                    math_property="server_ms",
                    props=[hogql("properties.server_ms IS NOT NULL")],
                )
            ],
            APP_JL,
            breakdown="cold",
        ),
    },
    {
        "name": "JL · Events by release",
        "description": "DR-049. Which deployed commit sent the events (release), so a change can be read before "
        "and after.",
        "dashboard": DASH_HEALTH,
        "source": trends([node(None, "events")], APP_JL, breakdown="release", display="ActionsBar"),
    },
    # ---------------------------------------------------------------- Portfolio · recruiter signals
    {
        "name": "PF · Visitors by country",
        "description": "Where do portfolio visitors come from (unique browsers with a $pageview, by GeoIP "
        "country)?",
        "dashboard": DASH_PF,
        "source": trends(
            [node("$pageview", "Visitors", math="dau")],
            APP_PF,
            breakdown="$geoip_country_name",
            display="ActionsBarValue",
        ),
    },
    {
        "name": "PF · Visitors by referring domain",
        "description": "Which sites send portfolio visitors (unique browsers by the session's entry referring "
        "domain)?",
        "dashboard": DASH_PF,
        "source": trends(
            [node("$pageview", "Visitors", math="dau")],
            APP_PF,
            breakdown=("$entry_referring_domain", "session"),
            display="ActionsBarValue",
        ),
    },
    {
        "name": "PF · Résumé downloads by variant",
        "description": "Which résumé variant (ai_product, fintech_b2b, product_strategy, general) do visitors "
        "download?",
        "dashboard": DASH_PF,
        "source": trends([node("resume_downloaded")], APP_PF, breakdown="variant", display="ActionsBar"),
    },
    {
        "name": "PF · Résumé downloads by source",
        "description": "Which entry point (hero, contact, footer, command menu, console, blog, case study) leads "
        "to a résumé download?",
        "dashboard": DASH_PF,
        "source": trends([node("resume_downloaded")], APP_PF, breakdown="source", display="ActionsBar"),
    },
    {
        "name": "PF · Contact clicks by channel",
        "description": "How often do visitors reach out, and through which channel (email, copy email, "
        "LinkedIn, GitHub)?",
        "dashboard": DASH_PF,
        "source": trends([node("contact_clicked")], APP_PF, breakdown="channel", display="ActionsBar"),
    },
    {
        "name": "PF · Demo clicks by demo",
        "description": "Which live demo CTA (JobLens, Check any JD, CreditLens) do visitors click?",
        "dashboard": DASH_PF,
        "source": trends([node("demo_clicked")], APP_PF, breakdown="demo", display="ActionsBar"),
    },
    {
        "name": "PF · Case-study quick looks by case",
        "description": "Which case studies do visitors preview with Quick look?",
        "dashboard": DASH_PF,
        "source": trends([node("case_study_previewed")], APP_PF, breakdown="case", display="ActionsBarValue"),
    },
    {
        "name": "PF · Posts finished by slug",
        "description": "Which posts and case studies are read to the end (post_finished)?",
        "dashboard": DASH_PF,
        "source": trends([node("post_finished")], APP_PF, breakdown="slug", display="ActionsBarValue"),
    },
    {
        "name": "PF · Subscribe clicks by method",
        "description": "How do readers subscribe (feed copy, Feedly, Inoreader, NewsBlur, LinkedIn follow)?",
        "dashboard": DASH_PF,
        "source": trends([node("subscribe_clicked")], APP_PF, breakdown="method", display="ActionsBar"),
    },
]


# --------------------------------------------------------------------------- upsert


def viz(source: dict) -> dict:
    return {"kind": "InsightVizNode", "source": source}


def same_query(wanted: Any, stored: Any) -> bool:
    """True when every key we send matches what PostHog stored (ignores keys the server adds, e.g. version)."""
    if isinstance(wanted, dict):
        return isinstance(stored, dict) and all(same_query(v, stored.get(k)) for k, v in wanted.items())
    if isinstance(wanted, list):
        return (
            isinstance(stored, list)
            and len(wanted) == len(stored)
            and all(same_query(w, s) for w, s in zip(wanted, stored, strict=True))
        )
    return wanted == stored


def live_dashboards() -> dict[str, dict]:
    found: dict[str, dict] = {}
    for d in paged(f"/api/projects/{PROJECT}/dashboards/?limit=200"):
        if d.get("deleted"):
            continue
        if d["name"] in DASHBOARDS and (d["name"] not in found or d["id"] < found[d["name"]]["id"]):
            found[d["name"]] = d
    return found


def live_insights() -> dict[str, dict]:
    names = {i["name"] for i in INSIGHTS}
    found: dict[str, dict] = {}
    for i in paged(f"/api/projects/{PROJECT}/insights/?limit=200&saved=true&basic=true"):
        if i.get("deleted") or i.get("name") not in names:
            continue
        if i["name"] not in found or i["id"] < found[i["name"]]["id"]:
            found[i["name"]] = i
    return found


def upsert_dashboards() -> dict[str, int]:
    have = live_dashboards()
    ids: dict[str, int] = {}
    for name, desc in DASHBOARDS.items():
        if name in have:
            d = have[name]
            if d.get("description") != desc:
                ok(
                    *call("PATCH", f"/api/projects/{PROJECT}/dashboards/{d['id']}/", {"description": desc}),
                    "patch dashboard " + name,
                )
            print(f"dashboard exists  {d['id']:>9}  {name}")
            ids[name] = d["id"]
        else:
            d = ok(
                *call("POST", f"/api/projects/{PROJECT}/dashboards/", {"name": name, "description": desc}),
                "create dashboard " + name,
            )
            print(f"dashboard created {d['id']:>9}  {name}")
            ids[name] = d["id"]
    return ids


def upsert_insights(dash_ids: dict[str, int]) -> dict[str, dict]:
    have = live_insights()
    result: dict[str, dict] = {}
    for spec in INSIGHTS:
        name = spec["name"]
        did = dash_ids[spec["dashboard"]]
        query = (
            {"kind": "DataTableNode", "source": spec["source"]} if spec.get("table") else viz(spec["source"])
        )
        body = {"name": name, "description": spec["description"], "query": query}
        if name in have:
            iid = have[name]["id"]
            status, cur = call("GET", f"/api/projects/{PROJECT}/insights/{iid}/")
            ok(status, cur, "get insight " + name)
            dashboards = sorted(set(cur.get("dashboards") or []) | {did})
            body["dashboards"] = dashboards
            changed = (
                cur.get("description") != body["description"]
                or not same_query(body["query"], cur.get("query"))
                or sorted(cur.get("dashboards") or []) != dashboards
            )
            if changed:
                cur = ok(
                    *call("PATCH", f"/api/projects/{PROJECT}/insights/{iid}/", body), "patch insight " + name
                )
                print(f"insight updated   {iid:>9}  {name}")
            else:
                print(f"insight unchanged {iid:>9}  {name}")
        else:
            body["dashboards"] = [did]
            body["saved"] = True
            cur = ok(*call("POST", f"/api/projects/{PROJECT}/insights/", body), "create insight " + name)
            print(f"insight created   {cur['id']:>9}  {name}")
        result[name] = {
            "id": cur["id"],
            "short_id": cur["short_id"],
            "kind": spec["source"]["kind"],
            "dashboard": spec["dashboard"],
        }
    return result


def upsert_text_tiles(dash_ids: dict[str, int]) -> None:
    for dname, body in TEXT_TILES.items():
        did = dash_ids[dname]
        status, dash = call("GET", f"/api/projects/{PROJECT}/dashboards/{did}/")
        ok(status, dash, "get dashboard " + dname)
        first = body.splitlines()[0]
        tile = next(
            (
                t
                for t in dash.get("tiles", [])
                if t.get("text") and (t["text"].get("body") or "").startswith(first) and not t.get("deleted")
            ),
            None,
        )
        if tile is None:
            ok(
                *call(
                    "POST",
                    f"/api/projects/{PROJECT}/dashboards/{did}/create_text_tile/",
                    {"type": "text", "body": body},
                ),
                "create text tile " + dname,
            )
            print(f"text tile created            {dname}")
        elif tile["text"].get("body") != body:
            ok(
                *call(
                    "POST",
                    f"/api/projects/{PROJECT}/dashboards/{did}/update_text_tile/",
                    {"tile_id": tile["id"], "body": body},
                ),
                "update text tile " + dname,
            )
            print(f"text tile updated {tile['id']:>9}  {dname}")
        else:
            print(f"text tile unchanged {tile['id']:>7}  {dname}")


# --------------------------------------------------------------------------- property types

# PostHog types an event property project-wide from the first value it sees. `status` is an int on `$pageview` (the
# HTTP code) and a string on deep_check_completed / fit_report_completed (done/partial/fallback/error): it was
# auto-typed Numeric on 2026-11-06, so HogQL `properties.status` read the strings as NULL. Pin what the insights need.
PROPERTY_TYPES = {"status": "String"}


def property_types_ok(*, fix: bool) -> bool:
    good = True
    for name, want in PROPERTY_TYPES.items():
        found = [
            d
            for d in paged(
                f"/api/projects/{PROJECT}/property_definitions/?type=event&search={name}&limit=100"
            )
            if d.get("name") == name
        ]
        if not found:
            print(f"property {name}: not seen yet (nothing to pin)")
            continue
        have = found[0].get("property_type")
        if have == want:
            print(f"property {name}: {want} ok")
            continue
        if not fix:
            print(f"property {name}: {have}, want {want} (run without --verify to pin it)")
            good = False
            continue
        status, res = call(
            "PATCH",
            f"/api/projects/{PROJECT}/property_definitions/{found[0]['id']}/",
            {"property_type": want},
        )
        ok(status, res, "pin property type " + name)
        print(f"property {name}: {have} -> {want}")
    return good


def test_filters_ok(*, fix: bool) -> bool:
    status, proj = call("GET", f"/api/projects/{PROJECT}/")
    ok(status, proj, "get project")
    have = proj.get("test_account_filters") or []
    missing = [f for f in TEST_FILTERS if f not in have]
    if not missing:
        print(f"test account filters: {len(have)} ok (internal cohort, internal=true, {len(QA_IDS)} QA ids)")
        return True
    if not fix:
        print(f"test account filters: {len(missing)} missing (run without --verify to set them)")
        return False
    status, res = call("PATCH", f"/api/projects/{PROJECT}/", {"test_account_filters": have + missing})
    ok(status, res, "set test account filters")
    print(f"test account filters: added {len(missing)}")
    return True


# --------------------------------------------------------------------------- verify


def run_query(source: dict) -> tuple[int, Any]:
    return call("POST", f"/api/projects/{PROJECT}/query/", {"query": source}, timeout=180)


def check_queries() -> bool:
    good = True
    for spec in INSIGHTS:
        status, res = run_query(spec["source"])
        n = len(res.get("results") or []) if isinstance(res, dict) else "-"
        has = isinstance(res, dict) and "results" in res
        print(f"query {status} results_key={has} rows={n}  {spec['name']}")
        if status != 200 or not has:
            good = False
            print("   ", json.dumps(res)[:800])
    return good


def verify() -> bool:
    good = property_types_ok(fix=False)
    good = test_filters_ok(fix=False) and good
    good = check_queries() and good
    dashes = live_dashboards()
    ins = live_insights()
    for dname in DASHBOARDS:
        d = dashes.get(dname)
        if not d:
            print("MISSING dashboard", dname)
            good = False
            continue
        status, full = call("GET", f"/api/projects/{PROJECT}/dashboards/{d['id']}/")
        ok(status, full, "get dashboard")
        tiles = [t for t in full.get("tiles", []) if not t.get("deleted")]
        tile_insights = {t["insight"]["id"] for t in tiles if t.get("insight")}
        texts = [t for t in tiles if t.get("text")]
        want = {ins[s["name"]]["id"] for s in INSIGHTS if s["dashboard"] == dname and s["name"] in ins}
        missing = want - tile_insights
        print(
            f"dashboard {d['id']} {dname}: {len(tiles)} tiles ({len(tile_insights)} insight, {len(texts)} text); "
            f"expected insights {len(want)}; missing {sorted(missing)}  {UI}/dashboard/{d['id']}"
        )
        for t in tiles:
            if t.get("insight"):
                print(
                    f"    tile {t['id']}: insight {t['insight']['id']} {t['insight']['short_id']} {t['insight']['name']}"
                )
            elif t.get("text"):
                print(f"    tile {t['id']}: text '{(t['text'].get('body') or '').splitlines()[0]}'")
        if missing or len(want) != sum(1 for s in INSIGHTS if s["dashboard"] == dname):
            good = False
    total = len(
        [
            i
            for i in paged(f"/api/projects/{PROJECT}/insights/?limit=200&saved=true&basic=true")
            if not i.get("deleted")
        ]
    )
    print(f"project saved insights (not deleted): {total}")
    return good


def main(argv: list[str]) -> int:
    if "--check" in argv:
        return 0 if check_queries() else 1
    if "--verify" in argv:
        return 0 if verify() else 1
    property_types_ok(fix=True)
    test_filters_ok(fix=True)
    dash_ids = upsert_dashboards()
    result = upsert_insights(dash_ids)
    upsert_text_tiles(dash_ids)
    print(
        json.dumps(
            {
                "dashboards": {n: {"id": i, "url": f"{UI}/dashboard/{i}"} for n, i in dash_ids.items()},
                "insights": result,
            },
            indent=1,
            ensure_ascii=False,
        )
    )
    return 0 if verify() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
