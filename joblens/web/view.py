"""Presentation helpers for the web pages: labels, ages, score parts, form parsing."""

from __future__ import annotations

import re
from datetime import UTC, datetime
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
    "adzuna": "Adzuna",
    "jooble": "Jooble",
    "jobicy": "Jobicy",
    "themuse": "The Muse",
    "usajobs": "USAJOBS",
    "remoteok": "RemoteOK",
    "arbeitnow": "Arbeitnow",
    "linkedin_guest": "LinkedIn",
    "gmail": "Your alerts",
    "extension": "Extension",
    "paste": "Pasted link",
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
FIT_CHOICES = [("0", "Any"), ("50", "50+"), ("60", "60+"), ("70", "70+"), ("80", "80+")]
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
BAND_CLASS = {"High": "strong", "Medium": "partial", "Low": "gap"}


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


def workplace_label(workplace: str | None) -> str:
    return {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site"}.get(workplace or "", "")
