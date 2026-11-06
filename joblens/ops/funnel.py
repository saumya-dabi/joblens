"""Funnel report over the API's own journald lines (activation measure; collects nothing new).

    journalctl -u joblens-api -o cat --since 2026-11-01 | python -m joblens.ops.funnel [--since YYYY-MM-DD]
        [--exclude-ip IP ...] [--json]

Reads stdin line by line. The API logs one JSON line per request (`msg` "request", with `method`, `path`, `status`,
`client_ip`, `ts`) plus app lines. Per UTC day (the date in `ts`) it prints the number of DISTINCT client IPs that
reached each step, then three counts from app lines (they carry no IP): profiles whose first deep check auto-started,
profiles whose deep check finished with at least one AI answer, and JD fit reports finished. One line per ISO week
follows: "Activated (approx.)" = distinct profiles with an AI deep check + fit reports finished that week.

Never counted: client IPs starting `127.`, every `--exclude-ip`, static assets and probes (see `_skip_path`).
Lines that are not JSON objects or lack the fields are skipped; bad input never raises. Stdlib only.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from typing import TextIO

# Step columns, in report order: IP-based steps first, then the app-line counts.
IP_STEPS = [
    "landing",
    "check_page",
    "sample_feed",
    "demo",
    "upload_page",
    "resume_uploaded",
    "feed_viewed",
    "jd_check_submitted",
    "signin_started",
    "signin_completed",
    "save",
]
APP_COUNTS = ["deep_auto", "deep_ai", "fit_reports"]
COLUMNS = IP_STEPS + APP_COUNTS

LEGEND = (
    "landing GET /; check_page GET /check; sample_feed GET /jobs/sample; demo GET /demo; upload_page GET /start; "
    "resume_uploaded POST /start 303 or POST /api/profile 201; feed_viewed GET /p/<id>/feed 200; "
    "jd_check_submitted POST /check 303; signin_started GET /auth/login/<p>; "
    "signin_completed GET /auth/callback/<p> 302/303; save POST /saved/<id> 200/303 (distinct client IPs). "
    "deep_auto: profiles whose deep check auto-started; deep_ai: profiles whose deep check finished with AI; "
    "fit_reports: JD fit reports finished (counts)."
)

_FEED = re.compile(r"^/p/[^/]+/feed$")
_LOGIN = re.compile(r"^/auth/login/[^/]+$")
_CALLBACK = re.compile(r"^/auth/callback/[^/]+$")
_SAVED = re.compile(r"^/saved/[^/]+$")
_SKIP_EXACT = {"/healthz", "/robots.txt", "/sitemap.xml", "/favicon.ico", "/manifest.webmanifest"}
_SKIP_PREFIX = ("/static", "/_o/", "/og")


def _skip_path(path: str) -> bool:
    return path in _SKIP_EXACT or path.startswith(_SKIP_PREFIX)


def _step(method: str, path: str, status: int) -> str | None:
    """The funnel step one request belongs to, or None."""
    if method == "GET":
        if path == "/":
            return "landing"
        if path == "/check":
            return "check_page"
        if path == "/jobs/sample":
            return "sample_feed"
        if path == "/demo":
            return "demo"
        if path == "/start":
            return "upload_page"
        if status == 200 and _FEED.match(path):
            return "feed_viewed"
        if _LOGIN.match(path):
            return "signin_started"
        if status in (302, 303) and _CALLBACK.match(path):
            return "signin_completed"
    elif method == "POST":
        if (path == "/start" and status == 303) or (path == "/api/profile" and status == 201):
            return "resume_uploaded"
        if path == "/check" and status == 303:
            return "jd_check_submitted"
        if status in (200, 303) and _SAVED.match(path):
            return "save"
    return None


def _day(ts: object) -> date | None:
    if not isinstance(ts, str) or len(ts) < 10:
        return None
    try:
        return date.fromisoformat(ts[:10])
    except ValueError:
        return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value


def build(lines: Iterable[str], exclude_ips: Iterable[str] = (), since: str | date | None = None) -> dict:
    """Aggregate journald lines into {"columns", "days": [...], "weeks": [...]} (JSON-safe)."""
    excluded = set(exclude_ips)
    since_day = date.fromisoformat(since) if isinstance(since, str) else since
    ips: dict[date, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    deep_auto: dict[date, set] = defaultdict(set)
    deep_ai: dict[date, set] = defaultdict(set)
    fits: dict[date, int] = defaultdict(int)
    week_ai: dict[str, set] = defaultdict(set)
    week_fits: dict[str, int] = defaultdict(int)
    seen_days: set[date] = set()

    for raw in lines:
        try:
            rec = json.loads(raw)
        except (ValueError, TypeError, RecursionError):
            continue
        if not isinstance(rec, dict):
            continue
        day = _day(rec.get("ts"))
        if day is None or (since_day is not None and day < since_day):
            continue
        iso = day.isocalendar()
        week = f"{iso.year}-W{iso.week:02d}"
        msg = rec.get("msg")
        if msg == "request":
            method, path, status, ip = (
                rec.get("method"),
                rec.get("path"),
                rec.get("status"),
                rec.get("client_ip"),
            )
            if not (isinstance(method, str) and isinstance(path, str) and isinstance(ip, str) and ip):
                continue
            if isinstance(status, bool) or not isinstance(status, int):
                continue
            if ip.startswith("127.") or ip in excluded or _skip_path(path):
                continue
            step = _step(method.upper(), path, status)
            if step is not None:
                ips[day][step].add(ip)
                seen_days.add(day)
        elif msg == "deep check auto-started":
            pid = rec.get("profile_id")
            if isinstance(pid, str | int) and not isinstance(pid, bool):
                deep_auto[day].add(str(pid))
                seen_days.add(day)
        elif msg == "rerank job finished":
            pid, llm = rec.get("profile_id"), _number(rec.get("llm"))
            if isinstance(pid, str | int) and not isinstance(pid, bool) and llm is not None and llm > 0:
                deep_ai[day].add(str(pid))
                week_ai[week].add(str(pid))
                seen_days.add(day)
        elif msg == "fit report finished":
            fits[day] += 1
            week_fits[week] += 1
            seen_days.add(day)

    days = []
    for day in sorted(seen_days):
        row: dict = {"day": day.isoformat()}
        for step in IP_STEPS:
            row[step] = len(ips[day][step]) if day in ips else 0
        row["deep_auto"] = len(deep_auto.get(day, ()))
        row["deep_ai"] = len(deep_ai.get(day, ()))
        row["fit_reports"] = fits.get(day, 0)
        days.append(row)
    weeks = []
    for week in sorted({f"{d.isocalendar().year}-W{d.isocalendar().week:02d}" for d in seen_days}):
        n_ai, n_fit = len(week_ai.get(week, ())), week_fits.get(week, 0)
        weeks.append(
            {
                "week": week,
                "ai_deep_check_profiles": n_ai,
                "fit_reports": n_fit,
                "activated_approx": n_ai + n_fit,
            }
        )
    return {"columns": list(COLUMNS), "days": days, "weeks": weeks}


def render_text(data: dict) -> str:
    header = ["day", *COLUMNS]
    rows = [[d["day"], *(str(d[c]) for c in COLUMNS)] for d in data["days"]]
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header))]
    out = [
        " ".join(
            cell.rjust(w) if i else cell.ljust(w) for i, (cell, w) in enumerate(zip(r, widths, strict=True))
        )
        for r in [header, *rows]
    ]
    if not rows:
        out.append("(no matching lines)")
    out.append("")
    for w in data["weeks"]:
        out.append(
            f"{w['week']} Activated (approx.): {w['activated_approx']} "
            f"({w['ai_deep_check_profiles']} profiles with an AI deep check + {w['fit_reports']} fit reports finished)"
        )
    out.append("")
    out.append(LEGEND)
    return "\n".join(out) + "\n"


def _since(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not a YYYY-MM-DD date: {value!r}") from exc


def main(argv: list[str] | None = None, stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m joblens.ops.funnel",
        description="Funnel report from `journalctl -u joblens-api -o cat` lines on stdin.",
    )
    parser.add_argument("--since", type=_since, help="first UTC day to include (YYYY-MM-DD, inclusive)")
    parser.add_argument(
        "--exclude-ip", nargs="+", action="extend", default=[], metavar="IP", help="IPs to drop"
    )
    parser.add_argument("--json", action="store_true", help="print the same data as JSON")
    args = parser.parse_args(argv)
    if stdin is None:
        stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    out: TextIO = stdout if stdout is not None else sys.stdout
    data = build(stdin, exclude_ips=args.exclude_ip, since=args.since)
    if args.json:
        out.write(json.dumps(data, indent=2) + "\n")
    else:
        out.write(render_text(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
