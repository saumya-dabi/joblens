"""Stage 2 score: pure component functions and the combined 0-100 score. All data is fictional."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from joblens.match import score as S
from joblens.profile.models import Preferences, Profile

NOW = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_weights_sum_to_one():
    assert sum(S.WEIGHTS.values()) == pytest.approx(1.0)


def test_title_tokens_drop_seniority_and_plurals():
    assert S.title_tokens("Senior Backend Engineers (m/w/d)") == {"backend", "engineer"}
    assert S.title_tokens("Sr. Data Analyst II") == {"data", "analyst"}


def test_title_fit_blends_dense_and_overlap():
    targets = [S.title_tokens("Backend Engineer")]
    full, toks = S.title_fit(0.95, "Senior Backend Engineer", targets)
    assert full == pytest.approx(1.0) and toks == ["backend", "engineer"]
    half, toks = S.title_fit(None, "Frontend Engineer", targets)
    assert half == pytest.approx(0.5) and toks == ["engineer"]
    low, _ = S.title_fit(0.5, "Registered Nurse", targets)
    assert low == 0.0
    assert S.title_fit(float("nan"), "Backend Engineer", targets)[0] == 1.0


def test_skill_matcher_word_boundaries_aliases_and_short_skills():
    m = S.SkillMatcher.build(["Python", "SQL", "C++", "Go", "R", "Kubernetes", "PostgreSQL"])
    text = "We use python3? No: Python, MySQL and k8s. Postgres too. Go services. R&D team. Mastering c++."
    found = m.find(text)
    assert "Python" in found and "Kubernetes" in found and "PostgreSQL" in found and "C++" in found
    assert "Go" in found
    assert "SQL" not in found  # only inside MySQL
    assert "R" not in found  # only in R&D
    assert S.skills_fit(found, 7) == pytest.approx(len(found) / 7)
    assert S.skills_fit(["a"] * 12, 30) == 1.0  # saturates at 8
    assert S.skills_fit([], 0) == S.NEUTRAL


def test_required_years():
    assert S.required_years("Requires 5+ years of experience with Python") == 5
    assert S.required_years("3-5 years of professional experience; 7 years of leadership experience") == 3
    assert S.required_years("Founded 120 years ago") is None
    assert S.required_years("no requirement") is None


def test_seniority_fit():
    assert S.seniority_fit("senior", ["senior"], 5, 8)[0] == pytest.approx(1.0)
    adj = S.seniority_fit("lead", ["senior"], None, 8)[0]
    assert adj == pytest.approx(0.6 * 0.6 + 0.4 * S.NEUTRAL)
    far = S.seniority_fit("intern", ["lead"], 10, 2)[0]
    assert far < 0.1
    unknown = S.seniority_fit(None, ["senior"], None, 8)[0]
    assert unknown == pytest.approx(S.NEUTRAL)


def test_location_fit():
    cities, countries, regions = {"austin"}, {"US"}, {"texas"}
    assert S.location_fit({"city": "Austin", "country_code": "US"}, cities, countries, True)[0] == 1.0
    assert S.location_fit({"workplace": "remote", "country_code": "US"}, cities, countries, True)[0] == 0.9
    assert S.location_fit({"workplace": "remote", "country_code": "US"}, cities, countries, False)[0] == 0.5
    houston = {"city": "Houston", "region": "Texas", "country_code": "US"}
    assert S.location_fit(houston, cities, countries, True, regions=regions)[0] == 0.75
    assert S.location_fit({"city": "Denver", "country_code": "US"}, cities, countries, True)[0] == 0.5
    assert S.location_fit({"city": "Denver", "country_code": "US"}, set(), countries, True)[0] == 0.8
    assert S.location_fit({"city": "Paris", "country_code": "FR"}, cities, countries, True)[0] == 0.2
    assert S.location_fit({"city": "Paris"}, set(), set(), True)[0] == S.NEUTRAL
    # city aliases and multi-city location strings
    nyc = {"city": "New York City", "country_code": "US"}
    assert S.location_fit(nyc, {"new york"}, countries, False)[0] == 1.0
    multi = {"city": "Alpharetta", "location_raw": "Alpharetta, GA; Austin, TX", "country_code": "US"}
    assert S.location_fit(multi, cities, countries, True)[0] == 1.0


def test_place_prefs_parses_cities_and_states():
    cities, regions = S.place_prefs(["Waukesha, WI, USA", "Massachusetts, USA", "Bengaluru, India", "Remote"])
    assert cities == {"waukesha", "bengaluru"}
    assert regions == {"wisconsin", "massachusetts"}
    cities, regions = S.place_prefs(["New York City, NY", "Toronto, ON, Canada"])
    assert cities == {"new york", "toronto"} and regions == {"new york", "ontario"}
    assert S.norm_region("WA", "AU") == "western australia" and S.norm_region("WA", "US") == "washington"


def test_title_words_keep_trailing_role_noun():
    assert S.title_words("Sales Associate, Jewelry") == ["sales", "associate", "jewelry"]
    assert S.title_words("Associate Product Manager") == ["product", "manager"]
    assert S.title_words("Team Lead - Platform") == ["team", "lead", "platform"]
    assert S.title_words("Lead Engineer") == ["engineer"]
    assert S.title_tokens("Sales Associate II") == {"sale", "associate"}


def test_title_fit_weights_targets_by_recency():
    targets = [S.title_tokens("Financial Controller"), S.title_tokens("Senior Accountant")]
    w = (1.0, 0.9)
    ctrl, _ = S.title_fit(0.9, "Financial Controller", targets, target_sims=[0.9, 0.7], weights=w)
    acct, _ = S.title_fit(0.95, "Senior Accountant", targets, target_sims=[0.7, 0.95], weights=w)
    assert ctrl > acct  # the current role beats an equally good match on an older role
    assert acct == pytest.approx(0.9)
    same, _ = S.title_fit(0.95, "Senior Accountant", targets, target_sims=[0.7, 0.95])
    assert same == pytest.approx(1.0)


def test_salary_fit_and_annualisation():
    job = {"salary_min": 60, "salary_max": 80, "salary_currency": "USD", "salary_period": "hour"}
    assert S.annual_salary(job) == 80 * 2080
    assert S.salary_fit(job, 150_000, "USD") == 1.0
    assert S.salary_fit(job, 200_000, "USD") == pytest.approx(1 - 2 * (200_000 - 166_400) / 200_000)
    assert S.salary_fit(job, 150_000, "EUR") == S.NEUTRAL  # not comparable
    assert S.salary_fit({}, 150_000, "USD") == S.NEUTRAL
    assert S.salary_fit(job, None, None) == 0.6


def test_freshness_half_life_and_competition():
    assert S.freshness(iso(0), NOW)[0] == pytest.approx(1.0)
    hl = S.FRESH_HALF_LIFE_DAYS
    assert S.freshness(iso(hl), NOW)[0] == pytest.approx(0.5)
    assert S.freshness(iso(2 * hl), NOW)[0] == pytest.approx(0.25)
    assert S.freshness(None, NOW)[0] == S.NEUTRAL
    assert S.competition(None) == S.NEUTRAL
    assert S.competition(0) == 1.0
    assert S.competition(50) == pytest.approx(0.5)


def _ctx():
    profile = Profile(
        titles=["Backend Engineer"],
        total_years=7,
        seniority="senior",
        skills=["Python", "PostgreSQL", "Kafka", "AWS"],
        locations=["Austin, TX, USA"],
    )  # fictional
    prefs = Preferences(
        target_titles=["Backend Engineer"], countries=["US"], salary_floor=150000, salary_currency="USD"
    )
    return S.build_context(profile, prefs, NOW)


def test_score_job_breakdown_and_evidence():
    ctx = _ctx()
    good = {
        "title": "Senior Backend Engineer",
        "description_text": "FICTIONAL. 5+ years of experience. Python, PostgreSQL, Kafka on AWS.",
        "seniority": "senior",
        "city": "Austin",
        "country_code": "US",
        "salary_max": 180000,
        "salary_currency": "USD",
        "salary_period": "year",
        "posted_at": iso(1),
    }
    bad = {"title": "Registered Nurse", "description_text": "FICTIONAL ward nursing.", "seniority": "junior",
           "city": "Lyon", "country_code": "FR", "posted_at": iso(40)}  # fmt: skip
    s1, c1, e1 = S.score_job(good, ctx, title_sim=0.97)
    s2, c2, _ = S.score_job(bad, ctx, title_sim=0.45)
    assert 0 <= s2 < s1 <= 100
    assert set(c1) == set(S.WEIGHTS)
    assert s1 == pytest.approx(round(100 * sum(S.WEIGHTS[k] * c1[k] for k in S.WEIGHTS), 2), abs=0.01)
    assert e1["matched_skills"] == ["Python", "PostgreSQL", "Kafka", "AWS"]
    assert e1["matched_title_tokens"] == ["backend", "engineer"]
    assert e1["seniority"]["required_years"] == 5
    assert c1["salary"] == 1.0 and c2["salary"] == S.NEUTRAL
    assert c2["skills"] == 0.0


def test_score_is_deterministic():
    ctx = _ctx()
    job = {"title": "Backend Engineer", "description_text": "Python", "posted_at": iso(3)}
    assert S.score_job(job, ctx, title_sim=0.9) == S.score_job(job, ctx, title_sim=0.9)


def test_context_infers_seniority_from_years():
    ctx = S.build_context(Profile(titles=["Analyst"], total_years=4), Preferences(), NOW)
    assert ctx.seniority_targets == ["mid"]
    ctx = S.build_context(Profile(titles=["Analyst"]), Preferences(seniority=["lead"]), NOW)
    assert ctx.seniority_targets == ["lead"]
