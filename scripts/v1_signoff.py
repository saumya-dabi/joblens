"""V1 sign-off harness: the guest E2E (upload -> ranked feed -> 3 free deep checks -> limit banner) and a 4-viewport
sweep (1440x900, 768x1024, 390x844, 375x667) of the public pages, over raw CDP on the Playwright Chromium.

Usage:
    .venv/bin/python scripts/v1_signoff.py BASE_URL OUTDIR [--no-llm] [--parts e2e,sweep] [--allow-remote-e2e]
        [--allow-demo | --no-demo]

  --no-llm            the target stubs the AI step (scripts/v1_signoff_server.py): short timeouts, and every deep check
                      must finish as "done" with cited fits. Without it the checks run for real (long timeouts).
  --parts             e2e, sweep or both (default). The sweep is GET-only and never signs in, uploads or runs a
                      deep check. On a loopback target it also sweeps the demo feed: GET /demo creates a guest demo
                      profile, which the sweep deletes at the end with DELETE /api/me on that guest session.
  --allow-demo        sweep the demo feed on a non-loopback target too (skipped there by default, so a production
                      sweep writes nothing); the guest profile is still deleted at the end.
  --no-demo           never visit /demo.
  --allow-remote-e2e  the E2E uploads a fictional resume and spends 3 guest deep checks, so it refuses a non-loopback
                      BASE_URL (production) unless this flag is given.

Writes OUTDIR/report.json, OUTDIR/report.md (PASS/FAIL per check) and the screenshots under OUTDIR/shots/.
Exit code 0 when every check passes, 1 otherwise. The judging functions (judge_*, is_blank_png, summarize, render_md)
are pure and unit-tested in tests/test_v1_signoff.py; everything that drives the browser lives below them.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
RESUME = ROOT / "evals" / "match" / "resumes" / "001_software_engineering.txt"
FICTIONAL_MARK = "FICTIONAL PERSONA"

# (label, width, height, touch/mobile)
VIEWPORTS: tuple[tuple[str, int, int, bool], ...] = (
    ("1440x900", 1440, 900, False),
    ("768x1024", 768, 1024, True),
    ("390x844", 390, 844, True),
    ("375x667", 375, 667, True),
)
TOUCH_TARGET_MIN_PX = 44  # V1 sign-off: touch targets >= 44 px on touch viewports (WCAG 2.5.5)
DESKTOP_TARGET_MIN_PX = 24  # pointer viewports: WCAG 2.2 AA 2.5.8 minimum
FONT_MIN_PX = 12  # smallest legible rendered text
BLANK_PNG_BYTES = 60 * 1024  # a full-page shot under 60 KB is a blank/broken render
SUBPIXEL_TOL = 0.5  # layout sizes are fractional; 43.6 px renders as 44
GUEST_DAILY_LIMIT = 3
INLINE_LINK_MIN_PROSE = (
    10  # a link is "inside a sentence" when its block holds more than this many non-link chars
)
LIMIT_COPY = re.compile(r"used today's 3 free deep checks", re.I)
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


# ------------------------------------------------------------------------------------------------ pure judges


def judge_overflow(scroll_width: int | float, client_width: int | float) -> bool:
    """True (pass) when the page has no horizontal overflow: scrollWidth <= clientWidth."""
    return scroll_width <= client_width


def target_min_px(touch: bool) -> int:
    return TOUCH_TARGET_MIN_PX if touch else DESKTOP_TARGET_MIN_PX


def judge_target(smallest_px: float | None, touch: bool) -> bool:
    """True when the smallest interactive target (min of its width and height) meets the viewport's minimum. A page
    with no interactive target passes."""
    if smallest_px is None:
        return True
    return smallest_px + SUBPIXEL_TOL >= target_min_px(touch)


def judge_font(smallest_px: float | None) -> bool:
    """True when the smallest rendered text is at least FONT_MIN_PX. A page with no text passes."""
    if smallest_px is None:
        return True
    return smallest_px + 0.05 >= FONT_MIN_PX


def is_blank_png(data: bytes | None = None, size: int | None = None) -> bool:
    """The blank-shot rule: no PNG, not a PNG, or under BLANK_PNG_BYTES. Pass the bytes, or only their size."""
    if data is not None:
        return not data.startswith(PNG_MAGIC) or len(data) < BLANK_PNG_BYTES
    return size is None or size < BLANK_PNG_BYTES


def judge_status(status: int | None, expected: int) -> bool:
    return status == expected


def judge_meter(remaining: list[int | None]) -> bool:
    """The deep-check meter read before the first check and after each one must count down 3, 2, 1, 0."""
    return remaining == list(range(GUEST_DAILY_LIMIT, -1, -1))


def judge_feed_order(scores: list[float]) -> bool:
    """The feed shows its cards in non-increasing score order (the score the card shows), with at least one card."""
    return bool(scores) and all(a >= b for a, b in zip(scores, scores[1:], strict=False))


def judge_deep_status(status: str | None, no_llm: bool) -> bool:
    """A counted deep check: "done" with the stub; "done" or "partial" for real (a fallback/error isn't counted)."""
    return status == "done" if no_llm else status in ("done", "partial")


def is_inline_text_link(display: str, block_text_len: int | None, link_text_len: int) -> bool:
    """WCAG 2.5.8 inline exception, mirrored by METRICS_JS: an inline/inline-block link whose nearest block ancestor
    holds more than INLINE_LINK_MIN_PROSE non-link characters (whitespace stripped) sits inside a sentence and is exempt
    from the target-size check. A nav row or list of links (no prose) and inline-flex pills (controls) are not."""
    if display not in ("inline", "inline-block") or block_text_len is None:
        return False
    return block_text_len - link_text_len > INLINE_LINK_MIN_PROSE


def sweep_with_demo(base: str, allow_demo: bool = False, no_demo: bool = False) -> bool:
    """Whether the sweep visits GET /demo (which writes a guest demo profile): on loopback targets by default, on a
    remote target only with --allow-demo; never with --no-demo."""
    if no_demo:
        return False
    return _is_loopback(base) or allow_demo


def demo_cleanup_check(cleanup: str | None) -> list[dict[str, Any]]:
    """The sweep's demo guest profile must be deleted at the end (DELETE /api/me answered OK). None: /demo not
    visited, nothing to check."""
    if cleanup is None:
        return []
    return [
        {
            "id": "sweep/demo_cleanup",
            "status": verdict(cleanup == "deleted"),
            "detail": f"DELETE /api/me for the demo guest session: {cleanup}",
        }
    ]


def verdict(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


def sweep_checks(row: dict[str, Any]) -> list[dict[str, Any]]:
    """The PASS/FAIL checks for one (page, viewport) row of the sweep."""
    vp, page = row["viewport"], row["page"]
    if row.get("error"):
        return [{"id": f"sweep/{page}/{vp}/load", "status": "FAIL", "detail": row["error"]}]
    touch = bool(row.get("touch"))
    tmin = target_min_px(touch)
    t = row.get("smallest_target") or {}
    f = row.get("smallest_font") or {}
    out = [
        {
            "id": f"sweep/{page}/{vp}/status",
            "status": verdict(judge_status(row.get("http_status"), row.get("expected_status", 200))),
            "detail": f"HTTP {row.get('http_status')} (want {row.get('expected_status', 200)})",
        },
        {
            "id": f"sweep/{page}/{vp}/overflow",
            "status": verdict(judge_overflow(row["scroll_width"], row["client_width"])),
            "detail": f"scrollWidth {row['scroll_width']} vs clientWidth {row['client_width']}"
            + (f"; widest: {', '.join(row.get('overflow_els') or [])}" if row.get("overflow_els") else ""),
        },
        {
            "id": f"sweep/{page}/{vp}/targets",
            "status": verdict(judge_target(t.get("px"), touch)),
            "detail": (
                f"smallest {t.get('px')} px ({t.get('desc')}); want >= {tmin}; {row.get('small_target_count', 0)}"
                f" under {tmin}"
                + (f": {'; '.join(row.get('small_targets') or [])}" if row.get("small_targets") else "")
            )
            if t
            else "no interactive targets",
        },
        {
            "id": f"sweep/{page}/{vp}/font",
            "status": verdict(judge_font(f.get("px"))),
            "detail": f"smallest {f.get('px')} px ({f.get('desc')}); want >= {FONT_MIN_PX}"
            if f
            else "no text",
        },
        {
            "id": f"sweep/{page}/{vp}/not_blank",
            "status": verdict(not is_blank_png(size=row.get("shot_bytes"))),
            "detail": f"full-page PNG {row.get('shot_bytes')} B (blank under {BLANK_PNG_BYTES} B)",
        },
    ]
    return out


def summarize(checks: list[dict[str, Any]]) -> dict[str, Any]:
    fails = [c for c in checks if c["status"] != "PASS"]
    return {
        "total": len(checks),
        "passed": len(checks) - len(fails),
        "failed": len(fails),
        "verdict": verdict(not fails and bool(checks)),
    }


def _md_cell(s: Any) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def render_md(report: dict[str, Any]) -> str:
    """report.md: summary, the E2E steps, a page x viewport grid and every FAIL with its evidence."""
    s = report["summary"]
    lines = [
        f"# V1 sign-off: {report['base_url']}",
        "",
        f"- Run: {report['started']} -> {report['finished']} ({report['mode']})",
        f"- Result: **{s['verdict']}**, {s['passed']}/{s['total']} checks pass, {s['failed']} fail",
        f"- Thresholds: overflow scrollWidth <= clientWidth; targets >= {TOUCH_TARGET_MIN_PX} px on touch viewports,"
        f" >= {DESKTOP_TARGET_MIN_PX} px at 1440 (inline text links exempt); text >= {FONT_MIN_PX} px;"
        f" full-page PNG >= {BLANK_PNG_BYTES // 1024} KB",
        "- Not covered here: the authenticated flow (needs a human OAuth sign-in).",
        "",
    ]
    e2e = report.get("e2e")
    if e2e:
        lines += [
            "## Guest E2E",
            "",
            "| Step | Status | Seconds | Console errors | Detail |",
            "|---|---|---|---|---|",
        ]
        for st in e2e["steps"]:
            lines.append(
                f"| {st['step']} | {st['status']} | {st['seconds']} | {len(st.get('console_errors') or [])} |"
                f" {_md_cell(st.get('detail', ''))} |"
            )
        lines.append("")
    sweep = report.get("sweep")
    if sweep:
        vps = [v[0] for v in VIEWPORTS]
        lines += [
            "## Viewport sweep",
            "",
            "| Page | " + " | ".join(vps) + " |",
            "|---" * (len(vps) + 1) + "|",
        ]
        by = {(r["page"], r["viewport"]): r for r in sweep["rows"]}
        for page in sweep["pages"]:
            cells = []
            for vp in vps:
                r = by.get((page, vp))
                if r is None:
                    cells.append("-")
                    continue
                bad = [c["id"].rsplit("/", 1)[1] for c in sweep_checks(r) if c["status"] != "PASS"]
                cells.append("PASS" if not bad else "FAIL: " + ", ".join(bad))
            lines.append(f"| {_md_cell(page)} | " + " | ".join(cells) + " |")
        lines.append("")
    fails = [c for c in report["checks"] if c["status"] != "PASS"]
    lines += [f"## FAILs ({len(fails)})", ""]
    lines += [f"- `{c['id']}`: {_md_cell(c['detail'])}" for c in fails] or ["- none"]
    lines.append("")
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------ browser side

METRICS_JS = r"""
(() => {
  const de = document.documentElement, vw = de.clientWidth;
  const shown = (el) => {
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || cs.display === 'none') return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1) return false;            // visually-hidden (1x1 clip)
    if (r.bottom + scrollY <= 0 || r.right + scrollX <= 0) return false;  // parked off-screen (skip link)
    return true;
  };
  const label = (el) => (el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
    (typeof el.className === 'string' && el.className.trim() ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.') : '') +
    ' "' + ((el.innerText || el.value || el.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 30)) + '"');
  // horizontal overflow: who sticks out past the viewport without a clipping ancestor
  const over = [];
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.right <= vw + 1) continue;
    let p = el.parentElement, clipped = false;
    while (p && p !== document.body) {
      if (/(auto|scroll|hidden|clip)/.test(getComputedStyle(p).overflowX)) { clipped = true; break; }
      p = p.parentElement;
    }
    if (!clipped) over.push([Math.round(r.right), label(el)]);
  }
  over.sort((a, b) => b[0] - a[0]);
  // interactive targets: the smallest of width/height; checkbox/radio/file inputs count their label's box
  const sel = 'a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=link], [tabindex]:not([tabindex="-1"])';
  const targets = [];
  for (const el of document.querySelectorAll(sel)) {
    let box = el;
    if (el.tagName === 'INPUT' && /^(checkbox|radio|file)$/.test(el.type)) {
      const lab = el.closest('label') || (el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]'));
      if (lab && shown(lab)) box = lab;
    }
    if (!shown(box)) continue;
    const cs = getComputedStyle(el);
    if (el.tagName === 'A' && (cs.display === 'inline' || cs.display === 'inline-block')) {
      // WCAG 2.5.8 inline exception: a link inside a sentence, i.e. its nearest block ancestor also holds text that
      // is not link text (a nav row or a list of links is not a sentence; inline-flex pills are controls)
      let blk = el.parentElement;
      while (blk && blk !== document.body && /^inline/.test(getComputedStyle(blk).display)) blk = blk.parentElement;
      if (blk) {
        const all = (blk.textContent || '').replace(/\s+/g, '').length;
        const links = [...blk.querySelectorAll('a')].reduce((n, a) => n + (a.textContent || '').replace(/\s+/g, '').length, 0);
        if (all - links > 10) continue;  // mirrors is_inline_text_link (INLINE_LINK_MIN_PROSE)
      }
    }
    const r = box.getBoundingClientRect();
    targets.push([Math.round(Math.min(r.width, r.height) * 10) / 10, label(el) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height)]);
  }
  targets.sort((a, b) => a[0] - b[0]);
  // rendered text: the computed font size of every visible non-empty text node's parent
  const fonts = [];
  const tw = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  for (let n = tw.nextNode(); n; n = tw.nextNode()) {
    const t = n.textContent.trim();
    if (!t) continue;
    const el = n.parentElement;
    if (!el || seen.has(el) || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|TITLE)$/.test(el.tagName) || !shown(el)) continue;
    seen.add(el);
    fonts.push([parseFloat(getComputedStyle(el).fontSize), label(el).slice(0, 60)]);
  }
  fonts.sort((a, b) => a[0] - b[0]);
  const nav = performance.getEntriesByType('navigation')[0] || {};
  return {
    path: location.pathname + location.search, title: document.title,
    http_status: nav.responseStatus || null,
    scroll_width: de.scrollWidth, client_width: de.clientWidth, doc_height: de.scrollHeight,
    overflow_els: over.slice(0, 5).map(o => o[1] + ' right=' + o[0]),
    targets: targets.slice(0, 40), target_count: targets.length,
    fonts: fonts.slice(0, 12), text_count: fonts.length,
  };
})()
"""


def _is_loopback(base: str) -> bool:
    host = (urlsplit(base).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")


def _import_cdp():
    sys.path.insert(0, str(ROOT / "scripts"))
    import scorecard_cdp  # noqa: PLC0415 - the shared CDP driver (scorecard row S7)

    return scorecard_cdp


def set_viewport(page, w: int, h: int, touch: bool) -> None:
    page.call(
        "Emulation.setDeviceMetricsOverride",
        width=w,
        height=h,
        deviceScaleFactor=2 if touch else 1,
        mobile=touch,
    )
    page.call("Emulation.setTouchEmulationEnabled", enabled=touch)


def full_shot(page, path: Path) -> int:
    m = page.call("Page.getLayoutMetrics")
    cs = m.get("cssContentSize") or m["contentSize"]
    h = max(1, min(int(cs["height"]), 6000))
    w = max(1, int(cs["width"]))
    r = page.call(
        "Page.captureScreenshot", format="png", captureBeyondViewport=True,
        clip={"x": 0, "y": 0, "width": w, "height": h, "scale": 1},
    )  # fmt: skip
    data = base64.b64decode(r["data"])
    path.write_bytes(data)
    return len(data)


def measure(page, touch: bool) -> dict[str, Any]:
    with contextlib.suppress(Exception):
        page.eval("document.fonts.ready.then(() => 1)")
    page.pump(0.4)
    m = page.eval(METRICS_JS)
    tmin = target_min_px(touch)
    small = [t for t in m["targets"] if t[0] + SUBPIXEL_TOL < tmin]
    m["smallest_target"] = {"px": m["targets"][0][0], "desc": m["targets"][0][1]} if m["targets"] else None
    m["small_target_count"] = len(small) if len(m["targets"]) < 40 else f">={len(small)}"
    m["small_targets"] = [f"{d} ({px} px)" for px, d in small[:6]]
    m["smallest_font"] = {"px": m["fonts"][0][0], "desc": m["fonts"][0][1]} if m["fonts"] else None
    m["small_fonts"] = [f"{d} ({px} px)" for px, d in m["fonts"] if px + 0.05 < FONT_MIN_PX][:6]
    del m["targets"], m["fonts"]
    return m


def _slug(page: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", page.lower()).strip("_")[:50] or "home"


# ------------------------------------------------------------------------------------------------ (a) guest E2E


def run_e2e(base: str, outdir: Path, no_llm: bool) -> dict[str, Any]:
    cdp = _import_cdp()
    if FICTIONAL_MARK not in RESUME.read_text(encoding="utf-8")[:200]:
        raise RuntimeError(f"{RESUME} is not labelled {FICTIONAL_MARK!r}; refusing to upload it")
    check_timeout = 45 if no_llm else 300
    steps: list[dict[str, Any]] = []
    out: dict[str, Any] = {"steps": steps, "meter": [], "deep_statuses": []}
    br = cdp.Browser()
    page = None
    try:
        page = cdp.Page(br.port)
        set_viewport(page, 1440, 900, False)

        def step(name: str, fn) -> Any:
            before = len(page.errors())
            t0 = time.perf_counter()
            rec: dict[str, Any] = {"step": name}
            try:
                detail = fn()
                rec.update(status="PASS", detail=detail if isinstance(detail, str) else json.dumps(detail))
            except Exception as exc:  # recorded as the step's FAIL; later steps are skipped
                rec.update(status="FAIL", detail=f"{type(exc).__name__}: {exc}"[:400])
            rec["seconds"] = round(time.perf_counter() - t0, 2)
            page.pump(0.2)
            rec["console_errors"] = page.errors()[before:]
            steps.append(rec)
            if rec["status"] != "PASS":
                raise _Stop()
            return rec

        def landing():
            page.nav(base + "/")
            return f"h1: {page.eval('(document.querySelector("h1") || {}).innerText || null')}"

        def upload():
            page.nav(base + "/start")
            page.wait("document.querySelector('#resume-file')", 20)
            page.set_file("#resume-file", str(RESUME))
            page.click("#upload-submit")
            page.wait("/^\\/p\\/\\d+$/.test(location.pathname)", 90)
            out["profile_id"] = int(page.eval("location.pathname.split('/')[2]"))
            return f"profile {out['profile_id']} from {RESUME.name}"

        def feed():
            page.nav(f"{base}/p/{out['profile_id']}/feed")
            page.wait("document.querySelector('.job-card .job-title a')", 120)
            page.wait("document.querySelector('#deep-check')", 20)
            scores = page.eval(
                "[...document.querySelectorAll('.job-card .onescore-num')].map(e => parseFloat(e.textContent))"
            )
            out["feed_scores"] = scores
            out["meter"].append(_meter(page))
            if out["meter"][-1] != GUEST_DAILY_LIMIT:
                raise AssertionError(
                    f"precondition: the meter shows {out['meter'][-1]} of {GUEST_DAILY_LIMIT} deep checks left, so this"
                    " session/IP already spent some today (restart the scratch server, or wait for 00:00 UTC)"
                )
            if not judge_feed_order(scores):
                raise AssertionError(f"cards not in score order: {scores[:12]}")
            return f"{len(scores)} cards, scores {scores[:10]}, meter {out['meter'][-1]} left"

        def deep(i: int):
            def run():
                page.eval("window.__v1bar = document.querySelector('#deep-check'), 1")
                page.wait("document.querySelector('form.deep-action button[type=submit]')", 10)
                page.click("form.deep-action button[type=submit]")
                page.wait("document.querySelector('#deep-check') !== window.__v1bar", 30)
                page.wait(
                    "(() => { const d = document.querySelector('#deep-check');"
                    " return d && !/deep-(queued|running)/.test(d.className); })()",
                    check_timeout,
                )
                cls = page.eval("document.querySelector('#deep-check').className")
                st = next(
                    (s for s in ("done", "partial", "fallback", "error", "none") if f"deep-{s}" in cls), None
                )
                out["deep_statuses"].append(st)
                out["meter"].append(_meter(page))
                if not judge_deep_status(st, no_llm):
                    raise AssertionError(f"deep check {i} ended {st!r} (class {cls!r})")
                checked = page.eval("document.querySelectorAll('.onescore-state.is-checked').length")
                return f"status {st}, {checked} cards checked, meter {out['meter'][-1]} left"

            return run

        def limit():
            page.nav(f"{base}/p/{out['profile_id']}/feed")
            page.wait("document.querySelector('#deep-check')", 30)
            text = page.eval("document.querySelector('#deep-check').innerText")
            has_form = page.eval("!!document.querySelector('form.deep-action')")
            out["meter"].append(_meter(page))
            if not LIMIT_COPY.search(text or ""):
                raise AssertionError(f"no limit copy in the deep-check bar: {text[:200]!r}")
            if has_form:
                raise AssertionError("the deep-check button is still offered after the limit")
            if not judge_meter(out["meter"][:4]):
                raise AssertionError(f"meter did not count 3,2,1,0: {out['meter']}")
            data = base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"])
            (outdir / "e2e-limit.png").write_bytes(data)
            return f"limit copy shown, no deep-check button, meter {out['meter']}"

        try:
            step("landing", landing)
            step("upload", upload)
            step("feed", feed)
            for i in range(1, GUEST_DAILY_LIMIT + 1):
                step(f"deep_check_{i}", deep(i))
            step("limit_banner", limit)
        except _Stop:
            pass
    finally:
        if page is not None:
            if out.get("profile_id"):
                try:
                    out["cleanup"] = page.eval(
                        "fetch('/api/me', {method: 'DELETE'}).then(r => r.ok ? 'deleted' : 'HTTP ' + r.status)"
                    )
                except Exception as exc:
                    out["cleanup"] = f"failed: {exc}"[:200]
            page.close()
        br.close()
    return out


class _Stop(Exception):
    pass


def _meter(page) -> int | None:
    txt = page.eval(
        "((document.querySelector('#deep-check .meter .visually-hidden') || {}).textContent || '')"
    )
    m = re.search(r"(\d+) of \d+ free deep checks left", txt or "")
    return int(m.group(1)) if m else None


def e2e_checks(e2e: dict[str, Any], no_llm: bool) -> list[dict[str, Any]]:
    out = [{"id": f"e2e/{s['step']}", "status": s["status"], "detail": s["detail"]} for s in e2e["steps"]]
    expected = ["landing", "upload", "feed"] + [f"deep_check_{i}" for i in range(1, 4)] + ["limit_banner"]
    done = {s["step"] for s in e2e["steps"]}
    out += [{"id": f"e2e/{n}", "status": "FAIL", "detail": "not reached"} for n in expected if n not in done]
    errs = [e for s in e2e["steps"] for e in s.get("console_errors") or []]
    out.append(
        {
            "id": "e2e/console_errors",
            "status": verdict(not errs),
            "detail": f"{len(errs)} console errors" + (f": {errs[:3]}" if errs else ""),
        }
    )
    return out


# ------------------------------------------------------------------------------------------------ (b) sweep


def discover(page, base: str, with_demo: bool) -> list[tuple[str, str, int]]:
    """(page label, path, expected HTTP status) for the sweep. A job page comes from /jobs/sample's links; with the
    demo persona (GET /demo), its feed is swept too."""
    page.nav(base + "/jobs/sample")
    job = page.eval(
        "(() => { const h = [...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href'))"
        ".map(h => h.split('#')[0]).find(h => /^\\/jobs\\/\\d+$/.test(h)); return h || null; })()"
    )
    pages = [("/", "/", 200), ("/jobs/sample", "/jobs/sample", 200)]
    if job:
        pages.append(("job page", job, 200))
    pages += [(p, p, 200) for p in ("/check", "/connect", "/privacy", "/terms")]
    # DR-026 R4: /saved and /tracker answer 401 "Sign in to save jobs" without a session; the demo visit below starts one
    pages += [(p, p, 200 if with_demo else 401) for p in ("/saved", "/tracker")]
    pages.append(("404", "/v1-signoff-no-such-page", 404))
    if with_demo:
        page.nav(base + "/demo")  # writes a guest demo profile: run_sweep deletes it at the end
        with contextlib.suppress(Exception):
            page.wait("/^\\/p\\/\\d+\\/feed/.test(location.pathname)", 30)
        path = page.eval("location.pathname")
        if re.match(r"^/p/\d+/feed", path or ""):
            pages.insert(3 if job else 2, ("demo feed", path, 200))
    return pages


def run_sweep(base: str, outdir: Path, with_demo: bool = True) -> dict[str, Any]:
    cdp = _import_cdp()
    shots = outdir / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    out: dict[str, Any] = {"rows": rows}
    br = cdp.Browser()
    page = None
    pages: list[tuple[str, str, int]] = []
    try:
        page = cdp.Page(br.port)
        set_viewport(page, 1440, 900, False)
        pages = discover(page, base, with_demo)
        for vp, w, h, touch in VIEWPORTS:
            set_viewport(page, w, h, touch)
            for label, path, expected in pages:
                row: dict[str, Any] = {"page": label, "path": path, "viewport": vp, "touch": touch}
                row["expected_status"] = expected
                page.events.clear()
                t0 = time.perf_counter()
                try:
                    page.nav(base + path)
                    row.update(measure(page, touch))
                    shot = shots / f"{vp}-{_slug(label)}.png"
                    row["shot"] = str(shot.relative_to(outdir))
                    row["shot_bytes"] = full_shot(page, shot)
                except Exception as exc:
                    row["error"] = f"{type(exc).__name__}: {exc}"[:300]
                row["seconds"] = round(time.perf_counter() - t0, 2)
                errs = page.errors()
                if expected == 404:  # the document's own 404 is the point of that page
                    errs = [e for e in errs if "404" not in e["text"]]
                row["console_errors"] = errs[:5]
                rows.append(row)
                bad = [c["id"].rsplit("/", 1)[1] for c in sweep_checks(row) if c["status"] != "PASS"]
                print(f"{vp:9} {label[:28]:28} {'PASS' if not bad else 'FAIL ' + ','.join(bad)}", flush=True)
    finally:
        if (
            page is not None and with_demo
        ):  # GET /demo left a guest demo profile behind: delete that session's data
            try:
                page.nav(base + "/")
                out["demo_cleanup"] = page.eval(
                    "fetch('/api/me', {method: 'DELETE'}).then(r => r.ok ? 'deleted' : 'HTTP ' + r.status)"
                )
            except Exception as exc:
                out["demo_cleanup"] = f"failed: {exc}"[:200]
        br.close()
    out["pages"] = [p[0] for p in pages]
    return out


# ------------------------------------------------------------------------------------------------ main


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="V1 sign-off: guest E2E + 4-viewport sweep")
    ap.add_argument("base_url")
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--no-llm", action="store_true", help="the target stubs the AI step (scratch server)")
    ap.add_argument("--parts", default="e2e,sweep")
    ap.add_argument("--allow-remote-e2e", action="store_true")
    ap.add_argument("--no-demo", action="store_true", help="sweep without the demo persona's feed")
    ap.add_argument(
        "--allow-demo",
        action="store_true",
        help="sweep the demo feed on a non-loopback target (deleted after)",
    )
    args = ap.parse_args(argv)
    base = args.base_url.rstrip("/")
    parts = {p.strip() for p in args.parts.split(",") if p.strip()}
    if not parts <= {"e2e", "sweep"} or not parts:
        ap.error("--parts takes e2e, sweep or both")
    if "e2e" in parts and not _is_loopback(base) and not args.allow_remote_e2e:
        ap.error(
            "the E2E uploads a resume and spends guest deep checks: pass --allow-remote-e2e for a remote host"
        )
    outdir: Path = args.outdir
    outdir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "base_url": base,
        "started": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": ", ".join(sorted(parts))
        + (" (AI stubbed)" if args.no_llm else " (AI real)" if "e2e" in parts else ""),
    }
    checks: list[dict[str, Any]] = []
    if "e2e" in parts:
        report["e2e"] = run_e2e(base, outdir, args.no_llm)
        checks += e2e_checks(report["e2e"], args.no_llm)
    if "sweep" in parts:
        with_demo = sweep_with_demo(base, allow_demo=args.allow_demo, no_demo=args.no_demo)
        report["sweep"] = run_sweep(base, outdir, with_demo=with_demo)
        for row in report["sweep"]["rows"]:
            checks += sweep_checks(row)
        checks += demo_cleanup_check(report["sweep"].get("demo_cleanup"))
    report["finished"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    report["checks"] = checks
    report["summary"] = summarize(checks)
    (outdir / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    (outdir / "report.md").write_text(render_md(report), encoding="utf-8")
    s = report["summary"]
    print(f"{s['verdict']}: {s['passed']}/{s['total']} checks pass -> {outdir / 'report.md'}", flush=True)
    return 0 if s["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
