"""DR-011 merge rules and the Profile/Preferences models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from joblens.profile.merge import merge
from joblens.profile.models import Preferences, Profile, default_preferences

TEXT = (
    "FICTIONAL. Jane Example, jane@example.com, github.com/jane-example. Senior Engineer, Example Co, "
    "Jan 2016 - Present. Python, Kubernetes, PostgreSQL. Built REST APIs and A/B tests; used k8s daily."
)


def rules_profile(**kw) -> Profile:
    base = dict(
        titles=["Senior Engineer"],
        total_years=10.8,
        seniority="senior",
        skills=["Python", "PostgreSQL"],
        industries=["Software"],
        locations=["Seattle, WA, USA"],
        links=["github.com/jane-example"],
        email="jane@example.com",
    )
    return Profile(**(base | kw))


def llm_profile(**kw) -> Profile:
    base = dict(
        titles=["Senior Software Engineer"],
        total_years=10.0,
        seniority="lead",
        skills=["Python", "Kubernetes", "A/B Testing", "Rust"],
        industries=["Cloud software"],
        locations=["Seattle, Washington, USA"],
        links=["made-up.example.org"],
        email="other@example.com",
        summary="Backend engineer.",
    )
    return Profile(**(base | kw))


def test_no_llm_means_rules_profile():
    r = rules_profile()
    assert merge(r, None, TEXT) == r


def test_titles_and_seniority_from_llm():
    m = merge(rules_profile(), llm_profile(), TEXT)
    assert m.titles == ["Senior Software Engineer"]
    assert m.seniority == "lead"
    assert m.industries == ["Cloud software"] and m.summary == "Backend engineer."


def test_empty_llm_titles_fall_back_to_rules():
    m = merge(rules_profile(), llm_profile(titles=[], seniority=None), TEXT)
    assert m.titles == ["Senior Engineer"] and m.seniority == "senior"


@pytest.mark.parametrize(
    "rules_y, llm_y, expected",
    [(10.8, 10.0, 10.8), (10.8, 9.3, 10.8), (10.8, 9.2, 9.2), (0.0, 4.0, 4.0), (5.0, 0.0, 5.0)],
)
def test_years_from_rules_unless_llm_differs_by_more_than_1_5(rules_y, llm_y, expected):
    assert (
        merge(rules_profile(total_years=rules_y), llm_profile(total_years=llm_y), TEXT).total_years
        == expected
    )


def test_skills_union_with_fabrication_guard():
    m = merge(rules_profile(), llm_profile(), TEXT)
    keys = [s.lower() for s in m.skills]
    assert "kubernetes" in keys  # LLM skill present in the text
    assert "a/b testing" in keys  # present through the alias "A/B tests"
    assert "postgresql" in keys  # rules-only skill kept
    assert "rust" not in keys  # LLM skill absent from the resume: dropped
    assert keys.count("python") == 1  # de-duplicated


def test_email_and_links_from_regexes():
    m = merge(rules_profile(), llm_profile(), TEXT)
    assert m.email == "jane@example.com"
    assert m.links == ["github.com/jane-example"]


def test_profile_is_lenient_on_llm_output():
    p = Profile.model_validate(
        {
            "titles": ["  Engineer ", "engineer", None, ""],
            "total_years_experience": "7.25",
            "seniority": "Senior-ish",
            "skills": "Python",
            "education": ["BSc Physics", {"degree": "", "institution": ""}],
            "email": "not-an-email",
            "unknown": 1,
        }
    )
    assert p.titles == ["Engineer"]
    assert p.total_years == 7.2
    assert p.seniority is None
    assert p.skills == ["Python"]
    assert [e.degree for e in p.education] == ["BSc Physics"]
    assert p.email is None


def test_default_preferences_from_profile():
    p = rules_profile(titles=["Lead PM", "Senior PM", "PM"], locations=["Austin, TX, USA", "Berlin, Germany"])
    prefs = default_preferences(p)
    assert prefs.target_titles == ["Lead PM", "Senior PM"]
    assert prefs.locations == ["Austin, TX, USA", "Berlin, Germany"]
    assert prefs.countries == ["US", "DE"]
    assert prefs.seniority == ["senior"]
    assert prefs.salary_currency == "USD" and prefs.salary_floor is None
    assert prefs.job_types == ["full_time"] and prefs.remote_ok is True


def test_preferences_validation():
    ok = Preferences(countries=["in", "Germany"], salary_floor=1_500_000, salary_currency="inr")
    assert ok.countries == ["IN", "DE"] and ok.salary_currency == "INR"
    for bad in (
        {"salary_floor": 100000},  # currency required
        {"countries": ["Atlantis"]},
        {"seniority": ["wizard"]},
        {"job_types": ["gig"]},
        {"salary_currency": "dollars", "salary_floor": 1},
        {"unknown_field": True},
        {"salary_floor": -5, "salary_currency": "USD"},
    ):
        with pytest.raises(ValidationError):
            Preferences(**bad)
