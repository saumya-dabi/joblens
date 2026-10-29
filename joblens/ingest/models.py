"""Data shapes shared by every connector."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class RawJob:
    """One posting as a connector sees it. Only source_id, external_id, title and company_name are required.

    Connectors fill whatever structured fields the source exposes; `joblens.ingest.normalize` derives the rest
    (country, workplace, seniority, salary from text, clean description).
    """

    source_id: str
    external_id: str
    title: str
    company_name: str
    location_raw: str | None = None
    description_html: str | None = None  # HTML or text; normalize() strips tags
    apply_url: str | None = None
    source_url: str | None = None  # the posting page on the source
    posted_at: str | None = None  # ISO 8601 (UTC) if known
    employment_type_raw: str | None = None
    workplace_raw: str | None = None  # e.g. "remote", "hybrid", "on-site", or a boolean-ish flag
    city: str | None = None
    region: str | None = None
    country: str | None = None  # name or ISO code, as given by the source
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_period: str | None = None  # year | month | week | day | hour
    salary_raw: str | None = None
    seniority_raw: str | None = None
    department: str | None = None
    applicant_count: int | None = None
    company_ats: str | None = None  # greenhouse | lever | ...
    company_ats_slug: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Job:
    """Normalized posting, ready for the store."""

    source_id: str
    external_id: str
    title: str
    company_name: str
    location_raw: str | None
    city: str | None
    region: str | None
    country_code: str | None
    workplace: str  # onsite | hybrid | remote | unknown
    employment_type: str  # full_time | part_time | contract | internship | temporary | unknown
    seniority: str  # intern | junior | mid | senior | lead | executive | unknown
    salary_min: float | None
    salary_max: float | None
    salary_currency: str | None
    salary_period: str | None
    description_text: str
    apply_url: str | None
    source_url: str | None
    canonical_url: str | None
    posted_at: str | None
    applicant_count: int | None
    company_ats: str | None = None
    company_ats_slug: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class FetchResult:
    """What one fetch of one target returned. `complete` means the target's full current listing was seen, so
    postings missing from it can be marked gone (closed) for this source."""

    jobs: list[RawJob]
    complete: bool = True
    http_requests: int = 0
    error: str | None = None
