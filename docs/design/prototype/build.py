"""Generate the static JobLens redesign prototype (plain HTML + joblens.css + proto.js).

Run: python3 docs/design/prototype/build.py
All people, companies and resumes below are fictional sample data.
"""

from __future__ import annotations

import math
from pathlib import Path

OUT = Path(__file__).parent
ARC = math.pi * 50  # length of the semicircle r=50

# ---------------------------------------------------------------- shared bits
SPRITE = """<svg width="0" height="0" class="vh" aria-hidden="true" focusable="false">
<symbol id="i-check" viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></symbol>
<symbol id="i-x" viewBox="0 0 24 24"><path d="M7 7l10 10M17 7 7 17"/></symbol>
<symbol id="i-upload" viewBox="0 0 24 24"><path d="M12 15V4M7.5 8.5 12 4l4.5 4.5M4.5 15v3.5a1.5 1.5 0 0 0 1.5 1.5h12a1.5 1.5 0 0 0 1.5-1.5V15"/></symbol>
<symbol id="i-clock" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></symbol>
<symbol id="i-users" viewBox="0 0 24 24"><circle cx="9" cy="8.5" r="3.2"/><path d="M3.5 19c.9-3 3-4.6 5.5-4.6s4.6 1.6 5.5 4.6"/><path d="M15.5 5.6a3.2 3.2 0 0 1 0 5.8M17.5 14.7c1.5.6 2.5 2 3 4.3"/></symbol>
<symbol id="i-bookmark" viewBox="0 0 24 24"><path d="M7 4.5h10v15l-5-3.6-5 3.6z"/></symbol>
<symbol id="i-external" viewBox="0 0 24 24"><path d="M13.5 4.5h6v6M19.5 4.5l-8 8M17 14v4.5a1 1 0 0 1-1 1H5.5a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1H10"/></symbol>
<symbol id="i-back" viewBox="0 0 24 24"><path d="M19 12H5M11 6l-6 6 6 6"/></symbol>
<symbol id="i-shield" viewBox="0 0 24 24"><path d="M12 3.5 5 6v5.5c0 4.2 2.9 7.6 7 9 4.1-1.4 7-4.8 7-9V6z"/></symbol>
<symbol id="i-trash" viewBox="0 0 24 24"><path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 12.5h9l1-12.5"/></symbol>
<symbol id="i-key" viewBox="0 0 24 24"><circle cx="8" cy="12" r="3.5"/><path d="M11.5 12h9M17 12v3M20 12v2"/></symbol>
<symbol id="i-filter" viewBox="0 0 24 24"><path d="M4 7h16M7 12h10M10 17h4"/></symbol>
<symbol id="i-pen" viewBox="0 0 24 24"><path d="M4 20h4L19.5 8.5a2.1 2.1 0 0 0-4-4L4 16z"/></symbol>
<symbol id="i-lens" viewBox="0 0 32 32"><path d="M14 3.5a10.5 10.5 0 0 0 0 21z" fill="#f05a4f" stroke="none"/><path d="M14 3.5a10.5 10.5 0 0 1 0 21z" fill="#46b873" stroke="none"/><circle cx="14" cy="14" r="10.5" fill="none" stroke="currentColor" stroke-width="2.6"/><path d="M22.5 22.5 28 28" stroke="currentColor" stroke-width="4" stroke-linecap="round"/></symbol>
</svg>"""


def icon(name: str, cls: str = "icon") -> str:
    return f'<svg class="{cls}" aria-hidden="true"><use href="#i-{name}"/></svg>'


def mark(cls: str = "brand-mark") -> str:
    return f'<svg class="{cls}" viewBox="0 0 32 32" aria-hidden="true"><use href="#i-lens"/></svg>'


VMARK = {
    "strong": '<span class="vmark"><svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></span>',
    "partial": '<span class="vmark"></span>',
    "gap": '<span class="vmark"><svg viewBox="0 0 24 24"><path d="M7 7l10 10M17 7 7 17"/></svg></span>',
}
VWORD = {"strong": "Strong", "partial": "Partial", "gap": "Gap"}


def gauge(value: int, kind: str, cap: int | None = None, big: bool = False) -> str:
    """Semicircular 0-100 gauge. kind: fit-high | fit-med | fit-low | match."""
    ticks = []
    for t in range(0, 101, 10):
        a = math.radians(180 - t * 1.8)
        r1, r2 = (58, 63) if not big else (58, 64)
        ticks.append(
            f'<line x1="{60 + r1 * math.cos(a):.2f}" y1="{60 - r1 * math.sin(a):.2f}" '
            f'x2="{60 + r2 * math.cos(a):.2f}" y2="{60 - r2 * math.sin(a):.2f}"/>'
        )
    cap_svg = ""
    if cap is not None:
        a = math.radians(180 - cap * 1.8)
        cap_svg = (
            f'<path class="capzone" d="M10,60 A50,50 0 0 1 110,60" stroke-dasharray="0 {ARC * cap / 100:.2f} '
            f'{ARC * (100 - cap) / 100:.2f} 999"/>'
            f'<line class="capline" x1="{60 + 40 * math.cos(a):.2f}" y1="{60 - 40 * math.sin(a):.2f}" '
            f'x2="{60 + 66 * math.cos(a):.2f}" y2="{60 - 66 * math.sin(a):.2f}"/>'
        )
        if big:
            cap_svg += f'<text class="caplab" x="{60 + 72 * math.cos(a):.1f}" y="{60 - 72 * math.sin(a):.1f}">cap {cap}</text>'
    labels = ""
    if big:
        labels = '<text class="ticklab" x="10" y="74">0</text><text class="ticklab" x="60" y="-8">50</text><text class="ticklab" x="110" y="74">100</text>'
    return (
        f'<svg class="{"" if big else "gauge"}" viewBox="0 -12 120 76" aria-hidden="true">'
        f'<path class="track" d="M10,60 A50,50 0 0 1 110,60"/>{cap_svg}'
        f'<path class="fill" d="M10,60 A50,50 0 0 1 110,60" stroke-dasharray="{ARC * value / 100:.2f} 999"/>'
        f'<g class="ticks">{"".join(ticks)}</g>{labels}</svg>'
    )


def head(title: str, desc: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{desc}">
<meta name="theme-color" content="#101820">
<link rel="icon" href="brand/favicon.svg" type="image/svg+xml">
<link rel="preload" href="fonts/optician-sans.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="fonts/atkinson-400.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="joblens.css">
<script src="proto.js" defer></script>
</head>"""


def topbar(current: str = "", app: bool = True, used: int = 1) -> str:
    links = [
        ("feed.html", "Feed"),
        ("check.html", "Check a JD"),
        ("#", "Saved"),
        ("#", "Tracker"),
        ("#", "Connect"),
    ]
    if not app:
        links = [("#how", "How the score works"), ("check.html", "Check a JD"), ("#privacy", "Privacy")]
    nav = "".join(f'<a href="{h}"{' aria-current="page"' if t == current else ""}>{t}</a>' for h, t in links)
    if app:
        dots = "".join('<i class="used"></i>' if i < used else "<i></i>" for i in range(3))
        right = (
            f'<span class="meter"><span class="meter-dots" aria-hidden="true">{dots}</span>'
            f'<span><b>{3 - used} of 3</b> <span class="label">free deep checks left today</span></span></span>'
            '<a class="btn btn-quiet btn-sm" href="#">Sign in</a>'
        )
    else:
        right = '<a class="btn btn-quiet btn-sm" href="#">Sign in</a>'
    subnav = ""
    if app:
        subnav = (
            '<nav class="subnav" aria-label="Main (compact)"><ul>'
            + "".join(
                f'<li><a href="{h}"{' aria-current="page"' if t == current else ""}>{t}</a></li>'
                for h, t in links
            )
            + "</ul></nav>"
        )
    return f"""<header class="topbar room">
  <div class="wrap topbar-inner">
    <a class="brand" href="index.html" aria-label="JobLens home">{mark()}<span class="brand-word">JobLens</span></a>
    <nav class="topnav" aria-label="Main">{nav}</nav>
    <div class="topbar-right">{right}</div>
  </div>
</header>{subnav}"""


FOOTER = (
    """<footer class="footer">
  <div class="wrap footer-inner">
    <a class="brand" href="index.html" aria-label="JobLens home">"""
    + mark()
    + """<span class="brand-word">JobLens</span></a>
    <ul>
      <li><a href="#">Privacy</a></li><li><a href="#">Terms</a></li><li><a href="#">Delete my data</a></li>
      <li><a href="#">Connect platforms</a></li><li><a href="#">Service status</a></li><li><a href="#">Source code</a></li>
    </ul>
    <p class="note">Guest data is deleted after 24 hours. Your resume file is never stored. No ads, no trackers, no resale.
    Prototype: every person, company and resume shown is fictional.</p>
  </div>
</footer>"""
)


def page(title: str, desc: str, body: str, cls: str = "") -> str:
    return (
        head(title, desc)
        + f'\n<body class="{cls}">\n<a class="skip" href="#main">Skip to content</a>\n{SPRITE}\n{body}\n{FOOTER}\n</body>\n</html>\n'
    )


# ---------------------------------------------------------------- landing
def landing() -> str:
    ev = [
        (
            "cr-5",
            "6/12",
            "strong",
            "Must: 5+ years of SQL analytics",
            "<q>Built the weekly SQL revenue model used by 4 regional teams.</q>",
        ),
        (
            "cr-6",
            "6/9",
            "partial",
            "Must: dbt",
            "<q>Migrated reporting jobs to a dbt-style layered warehouse.</q>",
        ),
        (
            "cr-7",
            "6/6",
            "gap",
            "Nice: logistics domain",
            '<span class="none">No line in the resume supports this.</span>',
        ),
    ]
    ev_rows = "".join(
        f'<li class="ev-row {c} v-{v}"><span class="acuity" aria-hidden="true">{a}</span>'
        f'<p class="ev-line">{VMARK[v]}<span><span class="vword">{VWORD[v]}</span> '
        f"<strong>{req}</strong> &larr; {txt}</span></p></li>"
        for c, a, v, req, txt in ev
    )
    hero = f"""<section class="hero room" aria-labelledby="hero-h">
  <div class="hero-stage">
    <div class="chart">
      <p class="chart-caption">Example result. Fictional resume, fictional job.</p>
      <h1 id="hero-h" class="vh">Every job board, one lens. Jobs ranked by the lines you wrote.</h1>
      <ol class="chart-rows" aria-hidden="false">
        <li class="chart-row cr-1"><span class="acuity" aria-hidden="true">6/60</span><span class="display" aria-hidden="true">Every job</span></li>
        <li class="chart-row cr-2"><span class="acuity" aria-hidden="true">6/36</span><span class="display" aria-hidden="true">board. One lens.</span></li>
        <li class="chart-row cr-3"><span class="acuity" aria-hidden="true">6/24</span><span class="display" aria-hidden="true">Ranked by lines you wrote</span></li>
        <li class="chart-row cr-4"><span class="acuity" aria-hidden="true">6/18</span>
          <p class="chart-job"><strong>81, high fit</strong> for <strong>Senior Data Analyst</strong> at Northwind Freight, Pune, posted 19 h ago</p></li>
        {ev_rows}
      </ol>
      <form class="chart-foot" action="#" method="post" enctype="multipart/form-data">
        <label class="upload"><span class="btn btn-primary btn-lg">{icon("upload")} Upload your resume</span>
          <input type="file" name="resume" accept=".pdf,.docx,.txt" aria-label="Upload your resume (PDF, DOCX or TXT, up to 5 MB)"></label>
        <a class="btn btn-secondary btn-lg" href="feed.html">Try with a sample resume</a>
        <p class="fineprint">No account needed. PDF, DOCX or TXT up to 5 MB. Guest data is deleted after 24 hours.
          3 free AI deep checks a day; <a href="#">sign in free</a> for unlimited.</p>
      </form>
    </div>
    <div class="lens" aria-hidden="true">
      <div>
        <span class="lens-verdict">{icon("check", "icon icon-sm")} Strong, must-have</span>
        <p class="lens-quote">&ldquo;Built the weekly SQL revenue model used by 4 regional teams.&rdquo;</p>
        <span class="lens-cite">Resume line 4, cited for &ldquo;5+ years of SQL analytics&rdquo;</span>
      </div>
    </div>
  </div>
</section>
<section class="ledger room" aria-labelledby="ledger-h">
  <div class="wrap">
    <h2 id="ledger-h" class="vh">The index right now</h2>
    <dl>
      <div><dt>open jobs, last 45 days</dt><dd>705,524</dd></div>
      <div><dt>posted this week</dt><dd>198,603</dd></div>
      <div><dt>live sources</dt><dd>13</dd></div>
      <div><dt>countries</dt><dd>234</dd></div>
      <p class="synced">Live from the JobLens index. Synced 12 min ago.</p>
    </dl>
  </div>
</section>"""

    refract = f"""<section class="section" id="how" aria-labelledby="ref-h">
  <div class="wrap">
    <div class="section-head">
      <h2 id="ref-h" class="h2">Which is clearer, 1 or 2?</h2>
      <p>A match score on its own is a guess you can't check. JobLens shows the resume line behind every point, and
        caps the score when a must-have is missing.</p>
    </div>
    <div class="refract">
      <figure>
        <figcaption><span class="display">1</span><span>A number and a keyword list</span></figcaption>
        <div class="blur-card" aria-describedby="one-desc">
          <p id="one-desc" class="vh">A generic match card: 87 percent and four keyword chips, with no reasons.</p>
          <div class="blurred" aria-hidden="true">
            <span class="big">87%</span><p>match</p>
            <div class="chips"><span class="chip">SQL</span><span class="chip">Python</span><span class="chip">Tableau</span><span class="chip">Stakeholders</span></div>
          </div>
          <p class="q">Which line earned the 87? Is anything required missing? You can't tell.</p>
        </div>
      </figure>
      <figure>
        <figcaption><span class="display">2</span><span>The JobLens fit, line by line</span></figcaption>
        <div class="blur-card">
          <div class="job fit-med" style="box-shadow:none;border:0;padding:0;grid-template-columns:92px 1fr">
            <div class="score fit-med">{gauge(69, "fit-med", cap=69)}<span class="score-num">69</span><span class="score-band">Medium fit</span></div>
            <div>
              <p class="evidence v-strong">{VMARK["strong"]}<span><span class="req">Must: SQL</span> &larr; <q>Built the weekly SQL revenue model used by 4 regional teams.</q></span></p>
              <p class="evidence v-partial">{VMARK["partial"]}<span><span class="req">Must: Python</span> &larr; <q>Automated two reports with pandas scripts.</q></span></p>
              <p class="evidence v-gap">{VMARK["gap"]}<span><span class="req">Must: Tableau</span> &larr; <span class="none" style="color:var(--gap-ink);font-style:italic">no line supports this</span></span></p>
            </div>
          </div>
          <p class="capnote" style="margin-top:16px"><strong>Capped at 69.</strong> One must-have has no line in the resume. Without the cap this would read 84.</p>
        </div>
      </figure>
    </div>
  </div>
</section>"""

    duo = """<section class="duo" aria-labelledby="duo-h">
  <h2 id="duo-h" class="vh">How each requirement is judged</h2>
  <div class="duo-red"><div class="inner">
    <p class="display">Gap</p>
    <p><strong>No line, no credit.</strong> A requirement your resume doesn't support earns nothing.</p>
    <p class="duo-cap">Miss one must-have and the score is capped at 69. Miss two and it's capped at 49.</p>
  </div></div>
  <div class="duo-green"><div class="inner">
    <p class="display">Strong</p>
    <p><strong>Quoted, word for word.</strong> Every credited requirement shows the exact line you wrote.</p>
    <p>Partial matches say what's missing, so you know what to explain in the interview.</p>
  </div></div>
</section>"""

    rows = [
        ("Title", 30, "How close the job title is to your target titles"),
        ("Skills", 25, "Your skills found in the job text"),
        ("Level", 15, "Seniority band and years asked for"),
        ("Location", 15, "Your cities, countries and remote preference"),
        ("Freshness", 7, "Halves every 21 days since posting"),
        ("Salary", 4, "Stated pay against your floor"),
        ("Competition", 4, "Applicant count, when a source shares it"),
    ]
    trs = "".join(
        f'<tr><th scope="row">{a}</th><td class="pts">{b}</td><td class="why">{c}</td></tr>'
        for a, b, c in rows
    )
    rx = f"""<section class="section" style="background:var(--paper);border-block:1px solid var(--rule)" aria-labelledby="rx-h">
  <div class="wrap rx">
    <div>
      <h2 id="rx-h" class="h2">From resume to shortlist in about a minute</h2>
      <ol class="steps">
        <li><div><h3>Upload</h3><p>PDF, DOCX or TXT. Read in memory; the file is never saved.</p></div><span class="t">under 2 s</span></li>
        <li><div><h3>Correct</h3><p>Fix titles, places and dealbreakers. The ranking follows your edits.</p></div><span class="t">your call</span></li>
        <li><div><h3>Rank</h3><p>Hard filters first, then seven signals, freshest roles lifted.</p></div><span class="t">a few seconds</span></li>
        <li><div><h3>Deep check</h3><p>Your top 10 read requirement by requirement, with the line behind each verdict.</p></div><span class="t">about a minute</span></li>
      </ol>
    </div>
    <div class="slip">
      <div class="slip-head"><span class="display">Rx</span><span class="hint">How the match score splits 100 points</span></div>
      <table><caption class="vh">Match score signals and their points</caption>
        <thead class="vh"><tr><th>Signal</th><th>Points</th><th>What it measures</th></tr></thead>
        <tbody>{trs}</tbody>
        <tfoot><tr><td>Total</td><td class="pts">100</td><td class="why">Unknown values count as half</td></tr></tfoot>
      </table>
    </div>
  </div>
</section>"""

    privacy = f"""<section class="section" id="privacy" aria-labelledby="pv-h">
  <div class="wrap">
    <div class="section-head"><h2 id="pv-h" class="h2">Your resume stays yours</h2>
      <p>No account to try it, no tracking pixels, no data sales. <a href="#">Read the privacy page</a>.</p></div>
    <ul class="promises">
      <li>{icon("shield")}<p><strong>The file is never stored.</strong> <span>We keep the extracted text only, for the deep check.</span></p></li>
      <li>{icon("clock")}<p><strong>Guest data lasts 24 hours.</strong> <span>Profile, saved jobs and tracker are then deleted.</span></p></li>
      <li>{icon("key")}<p><strong>The AI step is optional.</strong> <span>It sends text to a free AI provider; switch it off when you upload.</span></p></li>
      <li>{icon("trash")}<p><strong>One click deletes everything.</strong> <span><a href="#">Delete my data</a> works any time.</span></p></li>
    </ul>
  </div>
</section>
<section class="close room on-room" aria-labelledby="cl-h">
  <div class="wrap">
    <h2 id="cl-h" class="display">See which roles you can win</h2>
    <div class="close-actions">
      <a class="btn btn-primary btn-lg" href="#">{icon("upload")} Upload your resume</a>
      <a class="btn btn-quiet btn-lg" href="feed.html">Try with a sample resume</a>
    </div>
  </div>
</section>"""
    body = topbar(app=False) + f'\n<main id="main">\n{hero}\n{refract}\n{duo}\n{rx}\n{privacy}\n</main>'
    return page(
        "JobLens: every job board, one lens",
        "Upload your resume once. JobLens ranks open jobs from many boards by fit you can check line by line, freshest first.",
        body,
        "page-home",
    )


# ---------------------------------------------------------------- feed
JOBS = [
    dict(
        id="j1",
        title="Senior Product Manager, Payments",
        co="Saffron Ledger",
        loc="Bengaluru",
        wp="Hybrid",
        kind="fit-med",
        score=69,
        band="Medium fit",
        cap=69,
        fresh="19 h ago",
        isfresh=True,
        comp="About 20 applicants",
        pay="₹45L to ₹60L a year",
        src="Greenhouse, LinkedIn",
        ev=(
            "strong",
            "Must: shipped payments features",
            "Led the checkout redesign that cut drop-off from 31% to 22% across 3 markets.",
        ),
        must=("capped", "Capped at 69: PCI DSS compliance has no line in your resume"),
    ),
    dict(
        id="j2",
        title="Product Manager, Growth",
        co="Tidewater Health",
        loc="India",
        wp="Remote",
        kind="fit-high",
        score=86,
        band="High fit",
        cap=None,
        fresh="6 h ago",
        isfresh=True,
        comp="Applicants not shared",
        pay="Pay not stated",
        src="Ashby",
        ev=(
            "strong",
            "Must: experimentation",
            "Ran 60+ A/B tests on onboarding; lifted activation from 38% to 47%.",
        ),
        must=("ok", "All 4 must-haves backed by your resume"),
    ),
    dict(
        id="j3",
        title="Product Manager, Platform APIs",
        co="Orbitly",
        loc="Anywhere",
        wp="Remote",
        kind="fit-high",
        score=81,
        band="High fit",
        cap=None,
        fresh="2 days ago",
        isfresh=False,
        comp="Over 100 applicants",
        pay="USD 140k to 165k a year",
        src="Lever, Himalayas",
        ev=(
            "strong",
            "Must: writes clear specs",
            "Wrote 40+ PRDs; ran weekly planning with 2 engineering squads.",
        ),
        must=("ok", "All 3 must-haves backed by your resume"),
    ),
    dict(
        id="j4",
        title="Product Operations Lead",
        co="Kestrel Analytics",
        loc="Pune",
        wp="Hybrid",
        kind="match",
        score=74,
        band="Match",
        cap=None,
        fresh="3 days ago",
        isfresh=False,
        comp="About 40 applicants",
        pay="₹28L to ₹34L a year",
        src="Workable",
        ev=None,
        skills=["Jira", "SQL", "Roadmapping", "Looker"],
        must=(
            "pending",
            "Not deep-checked yet. The match score uses title, skills, level, place, freshness, pay and competition.",
        ),
    ),
    dict(
        id="j5",
        title="Group Product Manager",
        co="Lumen & Vale",
        loc="London",
        wp="On-site",
        kind="fit-low",
        score=49,
        band="Low fit",
        cap=49,
        fresh="9 days ago",
        isfresh=False,
        comp="Over 200 applicants",
        pay="£95k to £110k a year",
        src="SmartRecruiters",
        ev=("partial", "Must: manages 3+ product managers", "Onboarded 2 associate PMs."),
        must=("capped", "Capped at 49: 2 must-haves missing (people management, UK right to work)"),
    ),
]


def job_card(j: dict, visited: bool = False) -> str:
    kind = j["kind"]
    label = "fit" if kind != "match" else "match"
    sr = f"{label.capitalize()} score {j['score']} out of 100, {j['band'].lower()}" + (
        f", capped at {j['cap']}" if j["cap"] else ""
    )
    score = (
        f'<div class="score {kind}">{gauge(j["score"], kind, j["cap"])}'
        f'<span class="score-num" aria-hidden="true">{j["score"]}</span>'
        f'<span class="score-band" aria-hidden="true">{j["band"]}</span>'
        f'<span class="score-kind" aria-hidden="true">{"deep check" if kind != "match" else "first pass"}</span>'
        f'<span class="vh">{sr}.</span></div>'
    )
    fresh = (
        f'<span class="fresh">{icon("clock", "icon icon-sm")} {j["fresh"]}</span>'
        if j["isfresh"]
        else f'<span class="stale">{icon("clock", "icon icon-sm")} {j["fresh"]}</span>'
    )
    if j.get("ev"):
        v, req, q = j["ev"]
        ev = f'<p class="evidence v-{v}">{VMARK[v]}<span><span class="vh">{VWORD[v]}: </span><span class="req">{req}</span> &larr; <q>{q}</q></span></p>'
    else:
        ev = (
            '<p class="evidence"><span class="hint">In the posting:</span><span class="chips" style="margin:0">'
            + "".join(f'<span class="chip">{s}</span>' for s in j["skills"])
            + "</span></p>"
        )
    mk, mt = j["must"]
    mic = {"ok": icon("check", "icon icon-sm"), "capped": icon("x", "icon icon-sm"), "pending": ""}[mk]
    must = f'<p class="mustline {mk}">{mic}{mt}</p>'
    act2 = (
        '<a class="btn btn-secondary btn-sm span2" href="report.html">Deep check this job</a>'
        if kind == "match"
        else ""
    )
    return f"""<li class="job" id="{j["id"]}">
  {score}
  <div class="job-main">
    <h3 class="job-title"><a href="report.html">{j["title"]}</a></h3>
    <p class="job-co"><span class="co">{j["co"]}</span><span>{j["loc"]}</span><span class="tag">{j["wp"]}</span></p>
    <div class="meta">{fresh}<span>{icon("users", "icon icon-sm")} {j["comp"]}</span><span>{j["pay"]}</span><span class="src">via {j["src"]}</span></div>
    {ev}
    {must}
  </div>
  <div class="job-actions">
    {act2}
    <button class="btn btn-quiet btn-sm" type="button">{icon("bookmark", "icon icon-sm")} Save</button>
    <a class="btn btn-quiet btn-sm" href="#" rel="noopener">Apply {icon("external", "icon icon-sm")}<span class="vh"> (opens the original posting)</span></a>
  </div>
</li>"""


def feed() -> str:
    filters = f"""<details class="filters" id="filters" data-open-wide>
  <summary>{icon("filter", "icon icon-sm")} Filters <span class="count">3 active</span></summary>
  <fieldset class="fgroup"><legend>Posted within</legend><div class="seg">
    <label><input type="radio" name="age" checked><span>Any (45 days)</span></label>
    <label><input type="radio" name="age"><span>24 h</span></label>
    <label><input type="radio" name="age"><span>3 days</span></label>
    <label><input type="radio" name="age"><span>7 days</span></label></div></fieldset>
  <fieldset class="fgroup"><legend>Fit band</legend><div class="seg">
    <label><input type="radio" name="band" checked><span>Any</span></label>
    <label><input type="radio" name="band"><span>High</span></label>
    <label><input type="radio" name="band"><span>Medium+</span></label></div></fieldset>
  <fieldset class="fgroup"><legend>Workplace</legend>
    <label class="check"><input type="checkbox" checked> Remote</label>
    <label class="check"><input type="checkbox" checked> Hybrid</label>
    <label class="check"><input type="checkbox"> On-site</label></fieldset>
  <fieldset class="fgroup"><legend>Must-haves</legend>
    <label class="check"><input type="checkbox"> Hide capped jobs</label></fieldset>
</details>"""
    cards = "\n".join(job_card(j) for j in JOBS)
    body = (
        topbar("Feed", used=1)
        + f"""
<div class="banner-demo"><div class="wrap"><span>Demo with a fictional resume: Alex Rivera, product manager. It expires in 24 hours.</span><a href="index.html">Upload yours</a></div></div>
<main id="main" class="wrap">
  <div class="pagehead">
    <div><h1 class="h1">Your ranked jobs</h1>
    <p class="lede">Best fit first, from every source we index. Each fit cites the line in your resume behind it.</p></div>
    <div class="pagehead-actions"><a class="btn btn-quiet btn-sm" href="#">Edit profile<span class="hide-sm"> and preferences</span></a></div>
  </div>
  <div class="feed-grid">
    {filters}
    <section aria-labelledby="res-h">
      <h2 id="res-h" class="vh">Results</h2>
      <div class="results-head"><strong class="num">620</strong><span>jobs match, best fit first</span><span class="sort">Sorted by fit, then freshness</span></div>
      <div class="deepbar">
        {mark("lensmark")}
        <div><p><strong>Deep check done for your top 10.</strong> Each was read requirement by requirement against your resume.</p>
          <div class="counts"><span><b>4</b>high</span><span><b>4</b>medium</span><span><b>2</b>low</span><span><b>3</b>capped</span></div></div>
        <a class="btn btn-quiet btn-sm" href="#">How fit works</a>
      </div>
      <ol class="jobs">
{cards}
      </ol>
    </section>
  </div>
</main>"""
    )
    return page("Your ranked jobs · JobLens", "Ranked jobs for a fictional sample resume.", body, "page-feed")


# ---------------------------------------------------------------- JD Fit report
REQS = [
    ("r1", "must", "strong", "5+ years of product management", ["L2"], "7 years as a PM, stated with dates."),
    (
        "r2",
        "must",
        "strong",
        "Shipped payments or checkout features",
        ["L5"],
        "Checkout redesign with a measured result.",
    ),
    (
        "r3",
        "must",
        "strong",
        "Writes clear PRDs and works with engineering daily",
        ["L7"],
        "PRD volume and a weekly planning ritual.",
    ),
    (
        "r5",
        "must",
        "partial",
        "SQL for self-serve analysis",
        ["L9"],
        "Dashboards are there; SQL depth is not shown.",
    ),
    (
        "r4",
        "must",
        "gap",
        "PCI DSS or card-network compliance",
        [],
        "No line mentions compliance or card networks.",
    ),
    ("r6", "nice", "strong", "UPI or real-time payments", ["L6"], "UPI AutoPay launch."),
    ("r7", "nice", "partial", "Mentored junior PMs", ["L11"], "Onboarding is not the same as mentoring."),
    ("r8", "nice", "gap", "Fraud or risk tooling", [], "No line mentions fraud or risk."),
]
LINES = {
    "L2": ("Experience", "Product Manager, Tidepool Labs, 2019 to 2026 (7 years)."),
    "L5": ("Experience", "Led the checkout redesign that cut drop-off from 31% to 22% across 3 markets."),
    "L6": ("Experience", "Launched UPI AutoPay for subscriptions in India."),
    "L7": ("Experience", "Wrote 40+ PRDs; ran weekly planning with 2 engineering squads (14 engineers)."),
    "L9": ("Skills", "Built Looker dashboards for funnel metrics; basic SQL."),
    "L11": ("Experience", "Onboarded 2 associate PMs."),
    "L13": ("Other", "Volunteer: taught spreadsheet basics at a community centre."),
}


def report() -> str:
    def req_li(r):
        rid, pr, v, text, ev, why = r
        cite = ""
        if ev:
            sec, txt = LINES[ev[0]]
            cite = f'<p class="cite-inline"><strong>{ev[0]}</strong> {txt}</p>'
        else:
            cite = '<p class="cite-inline" style="color:var(--gap-ink)">No line in your resume supports this.</p>'
        evs = " ".join(ev) if ev else "no line"
        return (
            f'<li class="reqcard v-{v}" tabindex="0" data-id="{rid}" data-ev="{",".join(ev)}">{VMARK[v]}'
            f'<p class="rt">{text}</p><p class="rmeta"><span class="vword">{VWORD[v]}</span><span>{why}</span>'
            f"<span>Cites: {evs}</span></p>{cite}</li>"
        )

    musts = "".join(req_li(r) for r in REQS if r[1] == "must")
    nices = "".join(req_li(r) for r in REQS if r[1] == "nice")
    used = {e for r in REQS for e in r[4]}
    lines = "".join(
        f'<li class="rline{"" if k in used else " unused"}" data-id="{k}"><span class="sec">{s}</span><span class="lid">{k}</span>{t}</li>'
        for k, (s, t) in LINES.items()
    )
    tailored = [
        (
            "L5",
            "Led the checkout redesign that cut drop-off from 31% to 22% across 3 markets.",
            "Led a checkout redesign for card and UPI payments that cut drop-off from 31% to 22% across 3 markets.",
            None,
        ),
        (
            "L6",
            "Launched UPI AutoPay for subscriptions in India.",
            "Launched UPI AutoPay for recurring subscription payments in India, from spec to rollout.",
            None,
        ),
        (
            "L7",
            "Wrote 40+ PRDs; ran weekly planning with 2 engineering squads (14 engineers).",
            "Wrote 40+ PRDs and ran weekly planning with 2 engineering squads (14 engineers) shipping payment flows.",
            None,
        ),
        (
            "L9",
            "Built Looker dashboards for funnel metrics; basic SQL.",
            "Built Looker dashboards and SQL analyses that lifted checkout conversion by 12%.",
            "\u201c12%\u201d isn\u2019t in your line. Removed from the copy unless you add it to your resume.",
        ),
        (
            "L2",
            "Product Manager, Tidepool Labs, 2019 to 2026 (7 years).",
            "7 years as a product manager at Tidepool Labs, owning checkout and subscriptions.",
            None,
        ),
    ]
    tl = "".join(
        f'<li><p class="from"><b>{k}</b> {a}</p><div><p class="to" style="margin:0">{b}</p>'
        + (
            f'<span class="guard flag">{icon("x", "icon icon-sm")} {flag}</span>'
            if flag
            else f'<span class="guard ok">{icon("check", "icon icon-sm")} No new numbers or skills</span>'
        )
        + "</div></li>"
        for k, a, b, flag in tailored
    )
    body = (
        topbar("Feed", used=2)
        + f"""
<main id="main" class="wrap">
  <p class="crumbs"><a href="feed.html">{icon("back", "icon icon-sm")} Back to your ranked jobs</a></p>
  <header class="rhead">
    <div>
      <h1 class="h1">Senior Product Manager, Payments</h1>
      <p class="job-co"><span class="co">Saffron Ledger</span><span>Bengaluru</span><span class="tag">Hybrid</span></p>
      <div class="meta"><span class="fresh">{icon("clock", "icon icon-sm")} Posted 19 h ago</span><span>{icon("users", "icon icon-sm")} About 20 applicants</span><span>₹45L to ₹60L a year</span><span class="src">Seen on Greenhouse, LinkedIn</span></div>
    </div>
    <div class="rhead-actions">
      <a class="btn btn-primary" href="#">Apply on the original site {icon("external", "icon icon-sm")}</a>
      <button class="btn btn-secondary" type="button">{icon("bookmark", "icon icon-sm")} Save</button>
    </div>
  </header>
  <div class="report-grid">
    <div>
      <section class="panel" aria-labelledby="sum-h">
        <div class="summary">
          <div class="biggauge fit-med" role="img" aria-label="Fit score 69 out of 100, medium fit, capped at 69 because one must-have is missing">
            {gauge(69, "fit-med", cap=69, big=True)}
            <p class="bignum" aria-hidden="true">69</p><p class="bigband" aria-hidden="true">Medium fit, capped</p>
          </div>
          <div class="sum-text">
            <h2 id="sum-h" class="h2">JD Fit report</h2>
            <p>8 requirements found in the posting, 5 of them must-haves. Each verdict below cites the resume line it rests on.</p>
            <div class="tally">
              <div class="v-strong">{VMARK["strong"]}<b>4</b> strong</div>
              <div class="v-partial">{VMARK["partial"]}<b>2</b> partial</div>
              <div class="v-gap">{VMARK["gap"]}<b>2</b> gaps</div>
            </div>
            <p class="capnote"><strong>Capped at 69.</strong> One must-have, PCI DSS or card-network compliance, has no line in your resume. Without the cap this would read 78. A missing must-have usually ends an application early, so the score says so.</p>
          </div>
        </div>
      </section>

      <section class="panel" aria-labelledby="map-h">
        <div class="panel-head">
          <div><h2 id="map-h" class="h2">Requirement to evidence</h2>
          <p>Point at a requirement to trace the line behind it. Credit without a cited line is removed automatically.</p></div>
          <div class="mapfilters" role="group" aria-label="Show">
            <button type="button" aria-pressed="true" data-f="all">All</button>
            <button type="button" aria-pressed="false" data-f="must">Must-haves</button>
            <button type="button" aria-pressed="false" data-f="gap">Gaps</button>
          </div>
        </div>
        <div class="wiremap" id="wiremap">
          <svg class="wires" aria-hidden="true"></svg>
          <div class="col-reqs">
            <p class="col-label">What the job asks</p>
            <p class="group-label">Must-haves (5)</p><ol class="reqs">{musts}</ol>
            <p class="group-label">Nice to have (3)</p><ol class="reqs">{nices}</ol>
          </div>
          <div class="gutter" aria-hidden="true"></div>
          <div class="col-lines">
            <p class="col-label">What your resume says</p>
            <ol class="rlines" style="margin-top:38px">{lines}</ol>
          </div>
        </div>
      </section>

      <section class="panel" aria-labelledby="tl-h">
        <div class="panel-head"><div><h2 id="tl-h" class="h2">Tailored bullets</h2>
          <p>Your five most relevant lines, rewritten in the posting's words. The guard checks every number and skill against your resume.</p></div>
          <span class="guardsum">{icon("check", "icon icon-sm")} 4 of 5 pass the guard</span></div>
        <ol class="tailor">{tl}</ol>
      </section>

      <section class="panel" aria-labelledby="gp-h">
        <div class="panel-head"><div><h2 id="gp-h" class="h2">Gap talking points</h2>
          <p>Honest ways to address each gap if it comes up. Built only from lines in your resume.</p></div></div>
        <div class="talk">
          <article class="v-gap"><h3>{VMARK["gap"]} Must: PCI DSS or card-network compliance</h3>
            <p class="say">&ldquo;I haven't owned PCI DSS compliance. My closest work is the checkout redesign and UPI AutoPay. In my first month I'd want to learn your card-network obligations from your compliance lead.&rdquo;</p>
            <p class="dont">Don't claim audit or certification experience. Nothing in your resume supports it.</p></article>
          <article class="v-gap"><h3>{VMARK["gap"]} Nice: fraud or risk tooling</h3>
            <p class="say">&ldquo;I haven't built fraud tooling. I've worked on funnel metrics, so I'd start with how risk rules affect conversion.&rdquo;</p>
            <p class="dont">Nice-to-haves rarely end an application. Mention it only if asked.</p></article>
        </div>
      </section>
    </div>

    <aside class="side" aria-label="Job actions">
      <div class="panel"><h2>Track this job</h2>
        <div class="stack"><label for="stage" class="hint">Tracker stage</label>
          <select id="stage"><option>Saved</option><option>Applied</option><option>Interview</option><option>Offer</option><option>Rejected</option></select>
          <p class="hint" style="margin:0">Guest data is kept for 24 hours. Sign in to keep it.</p></div></div>
      <div class="panel"><h2>Match score breakdown</h2>
        <dl class="num"><dt>Title</dt><dd>27 / 30</dd><dt>Skills</dt><dd>19 / 25</dd><dt>Level</dt><dd>15 / 15</dd><dt>Location</dt><dd>15 / 15</dd><dt>Freshness</dt><dd>7 / 7</dd><dt>Salary</dt><dd>4 / 4</dd><dt>Competition</dt><dd>3 / 4</dd></dl>
        <p class="hint" style="margin:10px 0 0">The first-pass match is 90. The fit above is the deep check, and it wins.</p></div>
      <div class="panel meterbox"><h2 style="margin:0">Free deep checks today</h2>
        <div class="meterbar" aria-hidden="true"><i class="used"></i><i class="used"></i><i></i></div>
        <p style="margin:0">1 of 3 left. Resets at midnight UTC. <a href="#">Sign in free</a> for unlimited.</p></div>
    </aside>
  </div>
</main>"""
    )
    return page(
        "JD Fit report: Senior Product Manager, Payments · JobLens",
        "A fictional JD Fit report: requirement-to-evidence map, cap gauge, tailored bullets and gap talking points.",
        body,
        "page-report",
    )


# ---------------------------------------------------------------- states
def states() -> str:
    body = (
        topbar("Feed", used=3)
        + f"""
<main id="main" class="wrap">
  <div class="pagehead"><div><h1 class="h1">States</h1><p class="lede">Limit, empty, fallback and not-found states, in the product's voice.</p></div></div>
  <div class="states-grid">
    <section class="state limit wide" aria-labelledby="lim-h">
      {mark("lensmark")}
      <div><p class="state-label">Limit reached (guest, 3 of 3 used)</p>
        <h2 id="lim-h" class="h2">You've used today's 3 free AI checks</h2>
        <p>Your ranked feed, match scores, saved jobs and tracker all keep working. Sign in with Google or GitHub (free) for unlimited deep checks, or come back after midnight UTC, about 6 hours from now.</p>
        <div class="state-actions"><a class="btn btn-primary" href="#">Sign in with Google</a><a class="btn btn-secondary" href="#">Sign in with GitHub</a><a class="btn btn-quiet" href="feed.html">Back to my jobs</a></div>
        <p class="hint" style="margin-top:12px">Signing in keeps this profile, your saved jobs and tracker. We never ask for a job-board password.</p></div>
    </section>
    <section class="state" aria-labelledby="em-h">
      <p class="state-label">Empty feed after filters</p>
      <h2 id="em-h" class="h2">No jobs match these filters</h2>
      <p>620 jobs match your profile, but none were posted in the last 24 hours with a high fit. The newest high-fit role is 2 days old.</p>
      <div class="state-actions"><a class="btn btn-primary" href="#">Show the last 3 days</a><a class="btn btn-quiet" href="#">Clear filters</a></div>
    </section>
    <section class="state" aria-labelledby="sv-h">
      <p class="state-label">Empty saved jobs</p>
      <h2 id="sv-h" class="h2">Nothing saved yet</h2>
      <p>Save a job from your feed and it lands here and in your tracker as "Saved". Your strongest unsaved match right now is Product Manager, Growth at Tidewater Health (86, high fit).</p>
      <div class="state-actions"><a class="btn btn-primary" href="feed.html">Open my ranked jobs</a></div>
    </section>
    <section class="state" aria-labelledby="fb-h">
      <p class="state-label">AI fallback on one card</p>
      <h2 id="fb-h" class="h2">Fit from the match score</h2>
      <p>The free AI step was busy, so this job's band comes from the match score and there are no resume citations yet. We'll retry on your next visit, and it won't use one of your free checks.</p>
      <div class="state-actions"><a class="btn btn-secondary" href="#">Retry now</a></div>
    </section>
    <section class="state" aria-labelledby="nf-h" style="text-align:center">
      <p class="state-label">Not found</p>
      <div class="chartmini" aria-hidden="true"><span class="a">404</span><span class="b">This page</span><span class="c">isn't on the chart</span></div>
      <h2 id="nf-h" class="vh">Page not found</h2>
      <p style="margin:16px auto 0">The link may be old, or the job may have closed and left the index.</p>
      <div class="state-actions" style="justify-content:center"><a class="btn btn-primary" href="feed.html">My ranked jobs</a><a class="btn btn-quiet" href="index.html">Home</a></div>
    </section>
  </div>
</main>"""
    )
    return page(
        "States · JobLens", "Prototype of JobLens empty, limit and error states.", body, "page-states"
    )


# ---------------------------------------------------------------- check any JD
def check() -> str:
    body = (
        topbar("Check a JD", used=1)
        + """
<main id="main" class="wrap" style="max-width:880px">
  <div class="pagehead"><div><h1 class="h1">Check any job description</h1>
    <p class="lede">Paste a posting from anywhere. You'll get the same report: every requirement, the resume line behind it, and an honest score.</p></div></div>
  <form class="panel" action="report.html" method="get" style="display:grid;gap:16px;margin-bottom:64px">
    <div style="display:grid;gap:6px"><label for="jd" style="font-weight:700">Job description</label>
      <textarea id="jd" rows="10" style="width:100%;border:1px solid var(--rule-2);border-radius:var(--r-sm);padding:12px;background:var(--paper)" placeholder="Paste the full posting, including requirements"></textarea>
      <p class="hint" style="margin:0">Or paste a link to a Greenhouse, Lever, Ashby, Workable or Workday posting.</p></div>
    <div style="display:grid;gap:6px"><span style="font-weight:700">Resume</span>
      <p style="margin:0">Using <strong>Alex Rivera (sample)</strong>. <a href="#">Upload a different resume</a></p></div>
    <div style="display:flex;flex-wrap:wrap;gap:12px;align-items:center"><button class="btn btn-primary btn-lg" type="submit">Check my fit</button>
      <span class="hint">Uses 1 of your 2 remaining free deep checks today.</span></div>
  </form>
</main>"""
    )
    return page(
        "Check any job description · JobLens",
        "Paste any job description and get an evidence-backed fit report.",
        body,
        "page-check",
    )


PROTO_JS = r"""// Prototype behaviour: wire map drawing, trace highlight and filters. No inline handlers (CSP-safe).
(function () {
  if (matchMedia('(min-width: 861px)').matches) {
    document.querySelectorAll('details[data-open-wide]').forEach(function (d) { d.open = true; });
  }
})();
(function () {
  var map = document.getElementById('wiremap');
  if (!map) return;
  var svg = map.querySelector('.wires');
  function draw() {
    if (getComputedStyle(svg).display === 'none') return;
    var mb = map.getBoundingClientRect(), out = '';
    svg.setAttribute('viewBox', '0 0 ' + mb.width + ' ' + mb.height);
    map.querySelectorAll('.reqcard').forEach(function (q) {
      if (q.hidden) return;
      var a = q.getBoundingClientRect(), cls = q.classList.contains('v-strong') ? 'strong' : 'partial';
      (q.dataset.ev || '').split(',').filter(Boolean).forEach(function (id) {
        var l = map.querySelector('.rline[data-id="' + id + '"]'); if (!l) return;
        var b = l.getBoundingClientRect();
        var x1 = a.right - mb.left + 4, y1 = a.top + a.height / 2 - mb.top;
        var x2 = b.left - mb.left - 1, y2 = b.top + 23 - mb.top, dx = (x2 - x1) * 0.55;
        out += '<path class="' + cls + '" data-r="' + q.dataset.id + '" data-l="' + id + '" d="M' + x1 + ',' + y1 +
          ' C' + (x1 + dx) + ',' + y1 + ' ' + (x2 - dx) + ',' + y2 + ' ' + x2 + ',' + y2 + '"/>';
      });
    });
    svg.innerHTML = out;
  }
  function focus(rid, lids) {
    map.classList.toggle('focus', !!rid);
    map.querySelectorAll('.reqcard').forEach(function (q) { q.classList.toggle('on', q.dataset.id === rid); });
    map.querySelectorAll('.rline').forEach(function (l) { l.classList.toggle('on', lids.indexOf(l.dataset.id) > -1); });
    svg.querySelectorAll('path').forEach(function (p) { p.classList.toggle('on', p.dataset.r === rid); });
  }
  map.querySelectorAll('.reqcard').forEach(function (q) {
    var ids = (q.dataset.ev || '').split(',').filter(Boolean);
    var on = function () { focus(q.dataset.id, ids); }, off = function () { focus(null, []); };
    q.addEventListener('mouseenter', on); q.addEventListener('focus', on);
    q.addEventListener('mouseleave', off); q.addEventListener('blur', off);
  });
  document.querySelectorAll('.mapfilters button').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('.mapfilters button').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
      var f = b.dataset.f;
      map.querySelectorAll('.reqcard').forEach(function (q) {
        var must = q.closest('ol') === map.querySelectorAll('.reqs')[0];
        q.hidden = (f === 'must' && !must) || (f === 'gap' && !q.classList.contains('v-gap'));
      });
      draw();
    });
  });
  var t; addEventListener('resize', function () { clearTimeout(t); t = setTimeout(draw, 80); });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(draw); else draw();
  draw();
})();
"""

FAVICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#101820"/><path d="M14 4.5a9.5 9.5 0 0 0 0 19z" fill="#f05a4f"/><path d="M14 4.5a9.5 9.5 0 0 1 0 19z" fill="#46b873"/><circle cx="14" cy="14" r="9.5" fill="none" stroke="#f4f6f7" stroke-width="2.4"/><path d="M21.9 21.9l4.6 4.6" stroke="#f4f6f7" stroke-width="3.6" stroke-linecap="round"/></svg>
"""

MARK_LIGHT = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><path d="M14 3.5a10.5 10.5 0 0 0 0 21z" fill="#f05a4f"/><path d="M14 3.5a10.5 10.5 0 0 1 0 21z" fill="#46b873"/><circle cx="14" cy="14" r="10.5" fill="none" stroke="#0f1419" stroke-width="2.6"/><path d="M22.5 22.5 28 28" stroke="#0f1419" stroke-width="4" stroke-linecap="round"/></svg>
"""

BRAND_CSS = """<link rel="stylesheet" href="../joblens.css"><style>html,body{margin:0;background:var(--room);overflow:hidden}
.b{width:100vw;height:100vh;display:grid;place-items:center;color:var(--room-ink)}</style>"""
LENS = '<svg viewBox="0 0 32 32" aria-hidden="true" style="color:var(--room-ink)"><use href="#i-lens"/></svg>'


def brand_pages() -> dict[str, str]:
    def wrap(inner: str) -> str:
        return f'<!doctype html><html lang="en"><head><meta charset="utf-8">{BRAND_CSS}</head><body>{SPRITE}{inner}</body></html>'

    logo = wrap(
        f'<div class="b"><div style="display:grid;justify-items:center;gap:22px"><div style="width:200px;height:200px">{LENS}</div>'
        '<span class="display" style="font-size:44px">JobLens</span></div></div>'
    )
    thumb = wrap(
        f'<div class="b"><div style="width:150px;height:150px;transform:translate(6px,6px)">{LENS}</div></div>'
    )
    og = wrap(f"""<div class="b" style="place-items:stretch;padding:44px 56px;box-sizing:border-box">
  <div style="display:grid;grid-template-columns:1fr 330px;gap:40px;align-items:center">
    <div class="chart" style="margin:0;padding:34px 40px">
      <p class="display" style="font-size:76px;text-align:center;margin:0">Every job</p>
      <p class="display" style="font-size:46px;text-align:center;margin:8px 0 0">board. One lens.</p>
      <p class="display" style="font-size:22px;text-align:center;margin:16px 0 18px">Ranked by lines you wrote</p>
      <div style="border-top:1px solid var(--rule);padding-top:14px;display:grid;gap:8px;font-size:19px">
        <p class="ev-line v-strong" style="margin:0">{VMARK["strong"]}<span><strong>Must: SQL</strong> &larr; <q>Built the weekly SQL revenue model.</q></span></p>
        <p class="ev-line v-gap" style="margin:0">{VMARK["gap"]}<span><strong>Must: Tableau</strong> &larr; <span style="color:var(--gap-ink)">no line, so the score is capped</span></span></p>
      </div>
    </div>
    <div style="display:grid;gap:20px;justify-items:start">
      <div style="width:120px;height:120px">{LENS}</div>
      <span class="display" style="font-size:40px">JobLens</span>
      <p style="margin:0;font-size:22px;color:var(--room-ink-2);line-height:1.4">Free. Jobs from every board and career page, ranked by evidence in your resume.</p>
    </div>
  </div></div>""")
    banner = wrap(f"""<div class="b" style="grid-template-columns:auto 1fr;justify-items:start;gap:28px;padding:0 64px;box-sizing:border-box">
  <div style="width:96px;height:96px">{LENS}</div>
  <div><p class="display" style="font-size:40px;margin:0">Every job board. One lens.</p>
  <p style="margin:6px 0 0;font-size:20px;color:var(--room-ink-2)">Jobs ranked by the lines in your resume. getjoblens.vercel.app</p></div></div>""")
    return {"logo-400": logo, "ph-thumb-240": thumb, "og-1200x630": og, "linkedin-banner-1128x191": banner}


if __name__ == "__main__":
    (OUT / "brand").mkdir(exist_ok=True)
    (OUT / "brand" / "favicon.svg").write_text(FAVICON)
    (OUT / "brand" / "mark.svg").write_text(MARK_LIGHT)
    (OUT / "proto.js").write_text(PROTO_JS)
    for name, fn in [
        ("index", landing),
        ("feed", feed),
        ("report", report),
        ("states", states),
        ("check", check),
    ]:
        (OUT / f"{name}.html").write_text(fn())
    for name, html in brand_pages().items():
        (OUT / "brand" / f"{name}.html").write_text(html)
    print("wrote", sorted(p.name for p in OUT.glob("*.html")))
