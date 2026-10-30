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


def test_main_title_tokens_stop_at_the_qualifier():
    assert S.main_title_tokens("Product Manager - AI") == {"product", "manager"}
    assert S.main_title_tokens("Graphic Designer (Permanent work from home)") == {"graphic", "designer"}
    assert S.main_title_tokens("Sales Associate, Jewelry") == {"sale", "associate"}
    assert S.main_title_tokens("Product Design Manager") == {"product", "design", "manager"}


def test_title_fit_same_main_title_is_full_match_despite_low_cosine():
    targets = [S.title_tokens("Graphic Designer")]
    # the qualifier dilutes the cosine (0.83), but the main title is exactly the target title
    fit, toks = S.title_fit(0.83, "Graphic Designer (Permanent work from home)", targets)
    assert fit == pytest.approx(1.0) and toks == ["designer", "graphic"]
    # a different role that shares the target's words does not get the shortcut
    other, _ = S.title_fit(0.83, "Graphic Design Lead Designer", [S.title_tokens("Graphic Designer")])
    assert other < 1.0
    marketing, _ = S.title_fit(0.80, "Product Marketing Manager", [S.title_tokens("Product Manager")])
    assert marketing < 1.0
    # recency weight still applies
    older, _ = S.title_fit(0.83, "Graphic Designer - Print", targets, weights=(0.9,))
    assert older == pytest.approx(0.9)


def test_skill_matcher_partial_credit_for_paraphrased_phrases():
    m = S.SkillMatcher.build(
        ["Customer feedback analysis", "User onboarding optimization", "Data-driven prioritization", "SQL",
         "System Monitoring", "Log Analysis"]
    )  # fmt: skip
    text = (
        "FICTIONAL. Proven experience optimizing onboardings for every user.\n"
        "Data-driven: uses usage signals and customer feedback to prioritize what matters.\n"
        "You will read logs and monitoring systems. SQL a plus."
    )
    found = m.find(text)
    assert found == ["SQL"]
    part = m.find_partial(text, found)
    assert part["User onboarding optimization"] == pytest.approx(1.0)
    assert part["Data-driven prioritization"] == pytest.approx(1.0)
    assert part["Customer feedback analysis"] == pytest.approx(2 / 3)  # "analysis" is not there
    assert part["System Monitoring"] == pytest.approx(1.0)
    assert "Log Analysis" not in part  # only one of its two words
    assert "SQL" not in part  # single words and verbatim matches never get partial credit


def test_skill_matcher_partial_needs_words_close_together():
    m = S.SkillMatcher.build(["Customer feedback analysis"])
    far = "FICTIONAL. Customer first. " + "x " * 200 + "We value feedback."
    assert m.find_partial(far) == {}
    near = "FICTIONAL. We analyse customer feedback weekly."
    assert m.find_partial(near) == {"Customer feedback analysis": pytest.approx(1.0)}
    # filler words don't count as content words; a skill of one content word has no partial match
    assert S.phrase_stems("Strong knowledge of SQL") == ["sql"]
    assert S.SkillMatcher.build(["Strong knowledge of SQL"]).find_partial("FICTIONAL. SQL") == {}


def test_partial_skills_count_at_phrase_weight():
    assert S.skills_fit(["SQL"], 4, partial=1.0) == pytest.approx(2 / 4)
    assert S.skills_fit(["SQL"], 4, partial=9.0) == 1.0
    profile = Profile(titles=["Product Manager"], skills=["Customer feedback analysis", "Agile"])  # fictional
    ctx = S.build_context(profile, Preferences(), NOW)
    job = {
        "title": "Product Manager",
        "description_text": "FICTIONAL. Agile team; analyze customer feedback.",
    }
    _, comps, ev = S.score_job(job, ctx)
    assert ev["matched_skills"] == ["Agile"] and ev["related_skills"] == ["Customer feedback analysis"]
    assert comps["skills"] == pytest.approx((1 + S.PHRASE_WEIGHT) / 2)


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


# --- run 6 (S2): description similarity, title floor from skills, country-only postings -----------------------


def test_semantic_fit_and_skills_component():
    assert S.semantic_fit(None) is None and S.semantic_fit(float("nan")) is None
    assert S.semantic_fit(S.BODY_LO - 0.1) == 0.0 and S.semantic_fit(S.BODY_HI + 0.1) == 1.0
    mid = (S.BODY_LO + S.BODY_HI) / 2
    assert S.semantic_fit(mid) == pytest.approx(0.5)
    assert S.skills_component(0.5, None) == 0.5  # no body vector yet: literal skills only
    assert S.skills_component(0.5, 0.5) == pytest.approx(0.5)  # a typical description changes nothing
    assert S.skills_component(0.5, 1.0) == pytest.approx(0.5 + S.SEMANTIC_SHARE * 0.5)
    assert S.skills_component(0.5, 0.0) == pytest.approx(0.5 - S.SEMANTIC_SHARE * 0.5)
    assert S.skills_component(1.0, 1.0) == 1.0 and S.skills_component(0.0, 0.0) == 0.0  # clipped


def test_body_similarity_moves_the_score_around_a_typical_description():
    ctx = _ctx()
    job = {
        "title": "Backend Engineer",
        "description_text": "FICTIONAL. Python and Kafka.",
        "posted_at": iso(2),
    }
    mid = (S.BODY_LO + S.BODY_HI) / 2
    hi, c_hi, e_hi = S.score_job(job, ctx, title_sim=0.9, body_sim=S.BODY_HI)
    none, c_none, e_none = S.score_job(job, ctx, title_sim=0.9)
    typical, _, _ = S.score_job(job, ctx, title_sim=0.9, body_sim=mid)
    lo, _, _ = S.score_job(job, ctx, title_sim=0.9, body_sim=S.BODY_LO)
    assert hi > none > lo and none == pytest.approx(typical)
    assert e_hi["body_sim"] == pytest.approx(S.BODY_HI) and e_none["body_sim"] is None
    assert c_hi["skills"] > c_none["skills"]


def test_title_floor_from_skills_for_a_differently_worded_title():
    profile = Profile(
        titles=["Talent Acquisition Specialist"],
        total_years=6,
        seniority="senior",
        skills=[
            "Full-cycle recruiting",
            "Sourcing",
            "Greenhouse",
            "Pipeline management",
            "Interviewing",
            "Offer negotiation",
            "Employer branding",
            "Recruiting metrics",
        ],
    )  # fmt: skip  (fictional)
    ctx = S.build_context(profile, Preferences(countries=["US"]), NOW)
    desc = (
        "FICTIONAL. Own full-cycle recruiting for GTM roles: sourcing, interviewing and offer negotiation in "
        "Greenhouse; report recruiting metrics, keep pipeline management tight, support employer branding."
    )
    other_words = {"title": "Business Recruiter", "description_text": desc, "posted_at": iso(2)}
    _, c, e = S.score_job(other_words, ctx, title_sim=0.60)  # the title embedding sees little in common
    assert e["title_via_skills"] is True and c["skills"] == 1.0
    assert c["title"] == pytest.approx(S.TITLE_FROM_SKILLS * c["skills"], abs=1e-3)
    same_words = {"title": "Talent Acquisition Specialist", "description_text": desc, "posted_at": iso(2)}
    _, c2, e2 = S.score_job(same_words, ctx, title_sim=0.99)
    assert e2["title_via_skills"] is False and c2["title"] > c["title"]
    off_family = {
        "title": "Registered Nurse",
        "description_text": "FICTIONAL ward nursing.",
        "posted_at": iso(2),
    }
    _, c3, e3 = S.score_job(off_family, ctx, title_sim=0.55)
    assert e3["title_via_skills"] is False and c3["title"] == 0.0  # no skills found: no floor
    no_skills = S.build_context(Profile(titles=["Talent Acquisition Specialist"]), Preferences(), NOW)
    assert S.score_job(off_family, no_skills, title_sim=0.55)[2]["title_via_skills"] is False


def test_location_of_a_country_only_posting():
    cities, regions = S.place_prefs(["Bengaluru, India"])
    countries = {"IN"}

    def fit(job, c=cities):
        return S.location_fit({"workplace": "onsite", "country_code": "IN", **job}, c, countries, False)[0]

    assert fit({"city": "Bengaluru"}) == 1.0
    assert fit({"location_raw": "India"}) == S.COUNTRY_ONLY  # city not stated: may be the user's city
    assert fit({"city": "Mumbai", "location_raw": "Mumbai, India"}) == 0.5  # a known other city
    assert fit({"region": "Maharashtra", "location_raw": "Maharashtra, India"}) == 0.5
    assert fit({"location_raw": "India"}, c=set()) == 0.8  # the user named only countries
    assert 0.5 < S.COUNTRY_ONLY < 0.75  # below the same-state tier
