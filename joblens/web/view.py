"""Presentation helpers for the web pages: labels, ages, score parts, form parsing."""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

SOURCE_LABELS = {
    "ashby": "Ashby",
    "greenhouse": "Greenhouse",
    "workable": "Workable",
    "recruitee": "Recruitee",
    "workday": "Workday",
    "lever": "Lever",
    "smartrecruiters": "SmartRecruiters",
    "himalayas": "Himalayas",
    "jobicy": "Jobicy",
    "themuse": "The Muse",
    "usajobs": "USAJOBS",
    "remoteok": "RemoteOK",
    "arbeitnow": "Arbeitnow",
    "linkedin_guest": "LinkedIn",
    "gmail": "Your alerts",
    "extension": "Extension",
    "paste": "Pasted link",
    "user_gmail": "Your alerts",
    "user_email": "Your alerts",  # the alerts inbox (forwarding address): same wording as Gmail alerts
    "user_extension": "Extension",
    "user_paste": "Pasted link",
    "yours": "Your jobs",  # the Source filter's "only the jobs I brought in" option (match.feed.YOURS_SOURCE)
}
PLATFORM_LABELS = {
    "linkedin": "LinkedIn",
    "naukri": "Naukri",
    "indeed": "Indeed",
    "glassdoor": "Glassdoor",
    "wellfound": "Wellfound",
    "instahyre": "Instahyre",
    "foundit": "foundit",
    "web": "web",
}
# Why a fit check fell back to the Stage 2 (match) score, by FitResult.note (jdfit.rerank, rerank_jobs).
FALLBACK_REASONS = {
    "llm unavailable": "AI quota exhausted or the AI provider is down",
    "time budget": "AI ran out of time",
    "llm disabled": "AI step is switched off",
    "llm opted out": "you turned the AI step off",
    "no resume text": "no resume text to check against",
    "empty resume": "no resume text to check against",
    "no description": "this posting has no description to read",
    "job gone": "this job closed meanwhile",
    "cache missing": "the AI result expired",
    "guest limit reached": "Daily 3 fit checks used; estimate shown",
    "daily budget reached": "Site daily budget reached; estimate shown",
    "all models in cooldown": "AI providers cooling down; estimate shown",
}

# Stage 2 components in display order: (key, label, weight in points, what it means).
COMPONENTS = [
    ("title", "Title", 30, "How close the job title is to your target titles"),
    ("skills", "Skills", 25, "Your skills found in the job text"),
    ("seniority", "Level", 15, "Seniority band and years asked for"),
    ("location", "Location", 15, "Your cities, countries and remote preference"),
    ("freshness", "Freshness", 7, "Halves every 21 days since posting"),
    ("salary", "Salary", 4, "Stated pay against your floor"),
    ("competition", "Competition", 4, "Applicant count, when a source shares it"),
]

SENIORITY_LABELS = {
    "intern": "Intern",
    "junior": "Junior",
    "mid": "Mid-level",
    "senior": "Senior",
    "lead": "Lead / Staff",
    "executive": "Executive",
}
JOB_TYPE_LABELS = {
    "full_time": "Full-time",
    "part_time": "Part-time",
    "contract": "Contract",
    "internship": "Internship",
    "temporary": "Temporary",
}
STATUS_LABELS = {
    "saved": "Saved",
    "applied": "Applied",
    "interview": "Interview",
    "offer": "Offer",
    "rejected": "Rejected",
}
AGE_CHOICES = [("", "Any (45 days)"), ("1", "24 hours"), ("3", "3 days"), ("7", "7 days"), ("14", "14 days"),
               ("30", "30 days")]  # fmt: skip
# DR-037: the Match filter reads the estimate levels (estimate_level), not 0-100 numbers. min_fit stays the Stage 2
# floor, so "60" keeps medium and high estimates and "75" keeps high only.
FIT_CHOICES = [("0", "Any"), ("60", "Medium or high"), ("75", "High only")]
CURRENCIES = [
    "USD",
    "EUR",
    "GBP",
    "INR",
    "CAD",
    "AUD",
    "SGD",
    "CHF",
    "SEK",
    "PLN",
    "AED",
    "JPY",
    "BRL",
    "MXN",
]


def source_label(source_id: str | None) -> str:
    if not source_id:
        return ""
    return SOURCE_LABELS.get(source_id, source_id.replace("_", " ").title())


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def age_days(value: str | None, now: datetime | None = None) -> float | None:
    dt = parse_ts(value)
    if dt is None:
        return None
    return max(0.0, ((now or datetime.now(UTC)) - dt).total_seconds() / 86400)


def age_label(value: str | None, now: datetime | None = None) -> str:
    days = age_days(value, now)
    if days is None:
        return "date unknown"
    hours = days * 24
    if hours < 1:
        return "just now"
    if hours < 24:
        return f"{int(hours)} h ago"
    if days < 2:
        return "1 day ago"
    if days < 60:
        return f"{int(days)} days ago"
    return f"{int(days // 30)} months ago"


STAGE_SINCE = {
    "saved": "Saved",
    "applied": "Applied",
    "interview": "Moved to Interview",
    "offer": "Moved to Offer",
    "rejected": "Marked Rejected",
}


def stage_since_label(status: str | None, value: str | None) -> str:
    """DR-046: when the job reached its stage, e.g. "Applied 6 days ago"."""
    return f"{STAGE_SINCE.get(status or 'saved', 'Saved')} {age_label(value)}"


def step_date_label(value: str | None, today: date | None = None) -> str:
    """A next-step date (YYYY-MM-DD, DR-046) as people say it: "today", "tomorrow", "Mon 14 Dec, in 5 days",
    "Fri 4 Dec, 5 days ago". Neutral words: a passed date is a fact, not a failure. "" when unknown."""
    try:
        d = date.fromisoformat((value or "")[:10])
    except ValueError:
        return ""
    n = (d - (today or datetime.now(UTC).date())).days
    if n == 0:
        return "today"
    if n == 1:
        return "tomorrow"
    if n == -1:
        return "yesterday"
    day = f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"
    return f"{day}, in {n} days" if n > 0 else f"{day}, {-n} days ago"


def date_label(value: str | None) -> str:
    """A stored timestamp as a date people read: "1 November 2026" (UTC); "" when unknown."""
    dt = parse_ts(value)
    if dt is None:
        return ""
    dt = dt.astimezone(UTC)
    return f"{dt.day} {dt.strftime('%B')} {dt.year}"


def first_name(display_name: str | None, email: str | None = None) -> str:
    """The name to greet a signed-in user by: the display name's first word, else the email's local part, else ""."""
    name = (display_name or "").strip().split()
    if name:
        return name[0][:40]
    local = (email or "").split("@", 1)[0].strip()
    return local[:40]


def initial(display_name: str | None, email: str | None = None) -> str:
    """The account button's letter: the first letter of the name or email, upper-cased; "" when there is none."""
    for value in (display_name, email):
        for ch in (value or "").strip():
            if ch.isalnum():
                return ch.upper()
    return ""


def is_fresh(value: str | None) -> bool:
    days = age_days(value)
    return days is not None and days <= 2


def score_parts(components: dict[str, float] | None) -> list[dict[str, Any]]:
    """Each component as earned points out of its weight, for the compact bar and the breakdown table."""
    comps = components or {}
    out = []
    for key, label, weight, help_text in COMPONENTS:
        value = comps.get(key)
        v = 0.5 if value is None else max(0.0, min(1.0, float(value)))
        out.append(
            {
                "key": key,
                "label": label,
                "max": weight,
                "points": round(weight * v, 1),
                "value": v,
                "pct": round(v * 100),
                "help": help_text,
            }
        )
    return out


def lines(value: str | None, *, split_commas: bool = False) -> list[str]:
    """A textarea / chip field: one item per line (and per comma for code fields)."""
    if not value:
        return []
    parts = re.split(r"[\n\r,;]+" if split_commas else r"[\n\r]+", value)
    out: list[str] = []
    for p in parts:
        s = re.sub(r"\s+", " ", p).strip()
        if s and s.lower() not in {x.lower() for x in out}:
            out.append(s)
    return out


def money(amount: float | None, currency: str | None) -> str:
    if amount is None:
        return ""
    text = f"{amount / 1000:,.0f}k" if amount >= 1000 else f"{amount:,.0f}"
    return f"{currency or ''} {text}".strip()


def salary_label(job: dict[str, Any]) -> str:
    lo, hi = job.get("salary_min"), job.get("salary_max")
    cur, period = job.get("salary_currency"), job.get("salary_period")
    if lo is None and hi is None:
        return ""
    if lo is not None and hi is not None and lo != hi:
        text = f"{money(lo, cur)} to {money(hi, None)}"
    else:
        text = money(hi if hi is not None else lo, cur)
    per = {"year": "a year", "month": "a month", "hour": "an hour"}.get(period or "", "")
    return f"{text} {per}".strip()


LOCATION_MAX = 90  # characters a location prints before the rest is counted (S4, 2026-11-05)


def location_label(raw: str | None, limit: int = LOCATION_MAX) -> str:
    """A job's location as people read it: unchanged up to `limit` characters; a longer list of places keeps the first
    ones that fit and counts the rest ("Afghanistan, Albania, Algeria + 84 more places"). Places are split on ";"
    when the list uses it (each place keeps its own "City, ST, Country" commas), else on ",". A first place that is
    too long on its own is cut on a word, with an ellipsis, before the count. Never returns a bare ellipsis.
    About 2,500 open jobs list every country an employer hires in (up to ~2,500 characters), which pushed the job
    page's Apply button a thousand pixels down on phones (S4, 2026-11-05)."""
    text = " ".join((raw or "").split())
    if len(text) <= limit:
        return text
    sep = "; " if ";" in text else ", "
    places = [p.strip() for p in text.split(sep.strip()) if p.strip()] or [text]

    def tail(n: int) -> str:
        return f" + {n} more place{'s' if n != 1 else ''}" if n else ""

    shown: list[str] = []
    for place in places:
        if len(sep.join([*shown, place]) + tail(len(places) - len(shown) - 1)) > limit:
            break
        shown.append(place)
    if shown:
        return sep.join(shown) + tail(len(places) - len(shown))
    # the first place alone does not fit beside the count: cut it on a word
    rest = tail(len(places) - 1)
    room = max(limit - len(rest) - 1, 12)
    first = places[0]
    cut = first[:room].rsplit(" ", 1)[0] if " " in first[:room] else first[:room]
    cut = cut.rstrip(" ,;") or first[:room]
    return cut + "…" + rest


def workplace_label(workplace: str | None) -> str:
    return {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site"}.get(workplace or "", "")


def fallback_reason(note: str | None) -> str:
    """The card line for a deep-check fallback: why, then what is shown instead."""
    why = FALLBACK_REASONS.get((note or "").strip().lower(), "no AI read")
    return f"{why[:1].upper()}{why[1:]}, showing the estimate"


_REVOKED_RX = re.compile(r"^credit revoked \((no overlap|no valid id)\):\s*", re.I)
_REVOKED_WHY = {
    "no overlap": "No credit: the resume line the AI cited doesn't mention this requirement.",
    "no valid id": "No credit: the AI didn't cite a real line of your resume.",
}


def fit_reason(reason: str | None) -> str:
    """A deep-check requirement's reason in plain words. jdfit's validator prefixes revoked credit with
    `credit revoked (<why>): ` and marks requirements the model skipped `not assessed`; visitors saw that jargon."""
    text = (reason or "").strip()
    if not text:
        return ""
    if text.lower() == "not assessed":
        return "The AI didn't assess this requirement, so it counts as a gap."
    m = _REVOKED_RX.match(text)
    if m:
        why = _REVOKED_WHY[m.group(1).lower()]
        rest = text[m.end() :].strip()
        return f"{why} The AI's note: {rest}" if rest else why
    return text


def platform_label(platform: str | None) -> str:
    if not platform:
        return ""
    return PLATFORM_LABELS.get(platform.lower(), platform.replace("_", " ").title())


def yours_label(yours: dict[str, Any] | None) -> str:
    """The badge on a job the user brought in (P6)."""
    if not yours:
        return ""
    via = yours.get("via")
    if via in ("gmail", "email"):  # the alerts inbox reads exactly like a Gmail alert
        p = platform_label(yours.get("platform"))
        return f"From your {p} alert" if p and p != "web" else "From your job alert"
    if via == "extension":
        return "Synced by extension"
    if via == "paste":
        return "Pasted link"
    return "Added by you"


def item_salary_label(salary: dict[str, Any] | None) -> str:
    """salary_label for a feed item's {min, max, currency, period}."""
    if not salary:
        return ""
    return salary_label(
        {
            "salary_min": salary.get("min"),
            "salary_max": salary.get("max"),
            "salary_currency": salary.get("currency"),
            "salary_period": salary.get("period"),
        }
    )


def shown_score(item: dict[str, Any]) -> int:
    """The one number a feed card shows (DR-022): the fit check's score when the job has a fit, else the estimate,
    clamped and rounded exactly as the score() macro in _macros.html does."""
    fit = item.get("fit")
    n = fit.get("score") if fit else item.get("score")
    return round(max(0.0, min(100.0, float(n or 0))))


def is_checked(item: dict[str, Any]) -> bool:
    """True when the fit check scored this job against the resume (a fit that isn't the estimate fallback)."""
    fit = item.get("fit")
    return bool(fit) and fit.get("source") != "fallback"


def split_checked(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """DR-037: page 1 in two groups that never share one sort. Checked jobs first, best checked score first; then the
    rest in Stage 2 order. An estimate and a checked score are different scales (on 2026-12-08 a top-10 estimate
    averaged 79 and the same jobs checked at 42), so one sort across both put cited jobs below unchecked ones. Both
    sorts are stable."""
    checked = sorted((it for it in items if is_checked(it)), key=lambda it: -shown_score(it))
    rest = [it for it in items if not is_checked(it)]
    return checked, rest


def order_by_shown_score(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Page 1 as one list in DR-037 order: the checked group, then the rest (split_checked)."""
    checked, rest = split_checked(items)
    return checked + rest


# DR-037: an estimate is shown as a level word (High, Medium, Low), never as a number next to a checked score. Cut
# points on the Stage 2 score.
LEVEL_HIGH = 75
LEVEL_MEDIUM = 60
LEVEL_LABELS = {"high": "High", "medium": "Medium", "low": "Low"}


def estimate_level(score: float | int | None) -> str:
    """The estimate's level: "high" (75+), "medium" (60-74) or "low" (under 60), from the Stage 2 score."""
    v = float(score or 0)
    if v >= LEVEL_HIGH:
        return "high"
    if v >= LEVEL_MEDIUM:
        return "medium"
    return "low"


def reset_countdown(now: datetime | None = None) -> str:
    """Time until the free fit checks reset at 00:00 UTC, as DESIGN.md writes it: "5 h 12 min", "1 min"."""
    now = now or datetime.now(UTC)
    now = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    mins = max(1, math.ceil((midnight - now).total_seconds() / 60))
    h, m = divmod(mins, 60)
    return f"{h} h {m} min" if h else f"{m} min"
