"""Profile and Preferences models (P3). Both are what the API returns and what profiles.*_json stores."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

Seniority = Literal["intern", "junior", "mid", "senior", "lead", "executive"]
SENIORITIES: tuple[str, ...] = ("intern", "junior", "mid", "senior", "lead", "executive")
JobType = Literal["full_time", "part_time", "contract", "internship", "temporary"]

MAX_LIST = 80
MAX_ITEM = 160


def _clean_str_list(v: Any, max_items: int = MAX_LIST, max_len: int = MAX_ITEM) -> list[str]:
    """Trim, drop empties and case-insensitive duplicates, cap the count and each item's length."""
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    out: list[str] = []
    seen: set[str] = set()
    for item in v:
        if item is None:
            continue
        s = re.sub(r"\s+", " ", str(item)).strip()[:max_len].strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
        if len(out) >= max_items:
            break
    return out


class Education(BaseModel):
    model_config = ConfigDict(extra="ignore")

    degree: str = ""
    institution: str = ""

    @field_validator("degree", "institution", mode="before")
    @classmethod
    def _s(cls, v: Any) -> str:
        return re.sub(r"\s+", " ", str(v or "")).strip()[:MAX_ITEM]


class Profile(BaseModel):
    """A candidate profile. Lenient on input (LLM output goes through it), strict on shape."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    titles: list[str] = Field(default_factory=list, description="job titles, most recent first")
    total_years: float = Field(
        default=0.0, validation_alias=AliasChoices("total_years", "total_years_experience")
    )
    seniority: Seniority | None = None
    skills: list[str] = Field(default_factory=list)
    industries: list[str] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)
    email: str | None = None
    summary: str = ""

    @field_validator("titles", "skills", "industries", "locations", "links", mode="before")
    @classmethod
    def _lists(cls, v: Any) -> list[str]:
        return _clean_str_list(v)

    @field_validator("total_years", mode="before")
    @classmethod
    def _years(cls, v: Any) -> float:
        try:
            y = float(v or 0)
        except (TypeError, ValueError):
            return 0.0
        return round(min(max(y, 0.0), 60.0), 1)

    @field_validator("seniority", mode="before")
    @classmethod
    def _seniority(cls, v: Any) -> str | None:
        s = str(v or "").strip().lower()
        return s if s in SENIORITIES else None

    @field_validator("education", mode="before")
    @classmethod
    def _edu(cls, v: Any) -> list[Any]:
        if not isinstance(v, list):
            return []
        out = []
        for e in v[:20]:
            if isinstance(e, str):
                e = {"degree": e}
            if isinstance(e, dict) and (e.get("degree") or e.get("institution")):
                out.append(e)
        return out

    @field_validator("email", mode="before")
    @classmethod
    def _email(cls, v: Any) -> str | None:
        s = str(v or "").strip()
        return s if re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,}", s) else None

    @field_validator("summary", mode="before")
    @classmethod
    def _summary(cls, v: Any) -> str:
        return re.sub(r"\s+", " ", str(v or "")).strip()[:600]


# Country name -> ISO 3166-1 alpha-2, for deriving preference countries and currency from profile locations.
COUNTRY_CODES = {
    "usa": "US", "us": "US", "united states": "US", "united states of america": "US",
    "india": "IN", "germany": "DE", "deutschland": "DE", "netherlands": "NL", "the netherlands": "NL",
    "canada": "CA", "united kingdom": "GB", "uk": "GB", "england": "GB", "france": "FR", "spain": "ES",
    "españa": "ES", "italy": "IT", "ireland": "IE", "singapore": "SG", "australia": "AU", "poland": "PL",
    "sweden": "SE", "switzerland": "CH", "austria": "AT", "österreich": "AT", "belgium": "BE",
    "portugal": "PT", "uae": "AE", "united arab emirates": "AE", "mexico": "MX", "méxico": "MX",
    "brazil": "BR", "japan": "JP", "new zealand": "NZ", "south africa": "ZA", "denmark": "DK",
    "norway": "NO", "finland": "FI", "czech republic": "CZ", "czechia": "CZ", "israel": "IL",
}  # fmt: skip
CURRENCY_BY_COUNTRY = {
    "US": "USD", "IN": "INR", "DE": "EUR", "NL": "EUR", "FR": "EUR", "ES": "EUR", "IT": "EUR", "IE": "EUR",
    "AT": "EUR", "BE": "EUR", "PT": "EUR", "FI": "EUR", "CA": "CAD", "GB": "GBP", "SG": "SGD", "AU": "AUD",
    "PL": "PLN", "SE": "SEK", "CH": "CHF", "AE": "AED", "MX": "MXN", "BR": "BRL", "JP": "JPY", "NZ": "NZD",
    "ZA": "ZAR", "DK": "DKK", "NO": "NOK", "CZ": "CZK", "IL": "ILS",
}  # fmt: skip
_US_STATE = re.compile(r",\s*[A-Z]{2}$")


def country_of(location: str) -> str | None:
    parts = [p.strip() for p in location.split(",") if p.strip()]
    if not parts:
        return None
    code = COUNTRY_CODES.get(parts[-1].lower())
    if code:
        return code
    if _US_STATE.search(location) and len(parts) == 2:
        return "US"
    return COUNTRY_CODES.get(location.strip().lower())


class Preferences(BaseModel):
    """What the user wants. Strict: the API rejects unknown keys and malformed values with 422."""

    model_config = ConfigDict(extra="forbid")

    target_titles: list[str] = Field(default_factory=list, max_length=10)
    locations: list[str] = Field(default_factory=list, max_length=10)
    remote_ok: bool = True
    countries: list[str] = Field(default_factory=list, max_length=30, description="ISO 3166-1 alpha-2")
    seniority: list[Seniority] = Field(default_factory=list, max_length=6)
    salary_floor: int | None = Field(default=None, ge=0, le=100_000_000, description="per year")
    salary_currency: str | None = Field(default=None, description="ISO 4217, e.g. USD")
    job_types: list[JobType] = Field(default_factory=lambda: ["full_time"], max_length=5)
    industries: list[str] = Field(default_factory=list, max_length=15)
    dealbreakers: list[str] = Field(
        default_factory=list, max_length=30, description="keywords that exclude a job when present"
    )
    work_authorization: list[str] = Field(
        default_factory=list, max_length=30, description="ISO alpha-2 countries the user may work in"
    )

    @field_validator("target_titles", "locations", "industries", mode="before")
    @classmethod
    def _lists(cls, v: Any) -> list[str]:
        if v is not None and not isinstance(v, list):
            raise ValueError("must be a list of strings")
        return _clean_str_list(v, max_items=100, max_len=120)

    @field_validator("dealbreakers", mode="before")
    @classmethod
    def _dealbreakers(cls, v: Any) -> list[str]:
        if v is not None and not isinstance(v, list):
            raise ValueError("must be a list of keywords")
        return _clean_str_list(v, max_items=100, max_len=60)

    @field_validator("countries", "work_authorization", mode="before")
    @classmethod
    def _countries(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("must be a list of ISO 3166-1 alpha-2 codes")
        out: list[str] = []
        for c in v:
            s = str(c).strip()
            code = s.upper() if re.fullmatch(r"[A-Za-z]{2}", s) else COUNTRY_CODES.get(s.lower())
            if not code:
                raise ValueError(f"unknown country {s[:40]!r}; use an ISO 3166-1 alpha-2 code")
            if code not in out:
                out.append(code)
        return out

    @field_validator("seniority", "job_types", mode="before")
    @classmethod
    def _dedupe_enum(cls, v: Any) -> Any:
        if isinstance(v, list):
            return list(dict.fromkeys(str(x).strip().lower() for x in v))
        return v

    @field_validator("salary_currency", mode="before")
    @classmethod
    def _currency(cls, v: Any) -> str | None:
        if v in (None, ""):
            return None
        s = str(v).strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", s):
            raise ValueError("salary_currency must be a 3-letter ISO 4217 code")
        return s

    @model_validator(mode="after")
    def _floor_needs_currency(self) -> Preferences:
        if self.salary_floor is not None and not self.salary_currency:
            raise ValueError("salary_currency is required when salary_floor is set")
        return self


def default_preferences(profile: Profile) -> Preferences:
    """Sensible starting preferences derived from a profile; the user edits them before matching."""
    countries: list[str] = []
    for loc in profile.locations:
        code = country_of(loc)
        if code and code not in countries:
            countries.append(code)
    return Preferences(
        target_titles=profile.titles[:2],
        locations=profile.locations[:3],
        remote_ok=True,
        countries=countries[:5],
        seniority=[profile.seniority] if profile.seniority else [],
        salary_floor=None,
        salary_currency=CURRENCY_BY_COUNTRY.get(countries[0]) if countries else None,
        job_types=["full_time"],
        industries=profile.industries[:5],
        dealbreakers=[],
        work_authorization=[],
    )
