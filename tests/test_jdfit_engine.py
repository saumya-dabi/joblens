"""JD Fit engine: lines, evidence validation (rules A and B), must-have cap, bands, fabrication guard. No network."""

from __future__ import annotations

import pytest

from joblens.match.jdfit.engine import (
    CAP_MULTI_GAP,
    CAP_ONE_GAP,
    Requirement,
    band_for,
    fabrication_check,
    parse_requirements,
    score_requirements,
    shares_meaningful_token,
    validate_matches,
)
from joblens.match.jdfit.lines import resume_lines, resume_sha256

RESUME = """ALEX EXAMPLE (fictional test persona)
alex@example.com | +1 555 0100

EXPERIENCE
Product Manager - Fictional Payments Co, Remote | Jan 2021 - Present
- Shipped a RAG support assistant to 2,000 customers, cutting tickets by 30%.
- Led a cross-functional pod of 9 engineers and designers.
- Ran SQL funnel analysis and A/B tests on onboarding,
  lifting activation from 20% to 31%.

EDUCATION
- B.Sc., Mathematics, Example University (2016-2019).
"""


def lines():
    return resume_lines(RESUME)


def req(text, must=True, verdict="gap"):
    return Requirement(id="R1", text=text, must=must, category="other", verdict=verdict)


# ---------------------------------------------------------------------------------------------- lines


def test_resume_lines_ids_sections_and_wraps():
    ls = lines()
    assert [ln.id for ln in ls] == ["L1", "L2", "L3", "L4"]
    assert ls[0].section.startswith("Product Manager - Fictional Payments Co")
    assert ls[2].text.endswith("lifting activation from 20% to 31%.")  # wrapped bullet joined
    assert ls[3].section == "EDUCATION"
    assert not any("@" in ln.text for ln in ls)  # contact line dropped
    assert resume_sha256(RESUME) == resume_sha256(RESUME.replace("\n", "\n  "))  # whitespace-insensitive


# ---------------------------------------------------------------------------------------------- validation


def test_overlap_rule_examples():
    assert shares_meaningful_token("3+ years of product management", "Product Manager - Co | 2021 Present")
    assert shares_meaningful_token("Shipped an LLM feature to production", "Shipped a RAG support assistant")
    assert shares_meaningful_token("Strong SQL and product analytics", "Ran funnel analysis on onboarding")
    assert shares_meaningful_token("Leading cross-functional teams", "Led a pod of 9 engineers")
    assert shares_meaningful_token("2-5 years as PM or technical PM", "Product Manager - Co | 2021 - Present")
    assert shares_meaningful_token("Hands-on prototyping", "Tools: Figma, Jira")
    assert not shares_meaningful_token(
        "5+ years building iOS apps in Swift", "B.Sc., Mathematics, Example University"
    )
    assert not shares_meaningful_token(
        "Strong experience, proven ability", "Ran funnel analysis"
    )  # generic only


def test_credit_revoked_without_valid_line_id():
    reqs = [req("Shipped an LLM feature"), req("SQL analytics")]
    matches = [
        {"req_id": "R1", "strength": "strong", "evidence_ids": ["L99"], "reason": "made up"},
        {"req_id": "R2", "strength": "partial", "evidence_ids": [], "reason": "no cite"},
    ]
    out, revoked = validate_matches(reqs, matches, lines(), original_ids=["R1", "R2"])
    assert revoked == 2
    assert [r.verdict for r in out] == ["gap", "gap"]
    assert all(r.revoked == "no_valid_id" and r.evidence_line_id is None for r in out)
    assert out[0].reason.startswith("credit revoked (no valid id)")


def test_credit_revoked_when_cited_line_is_unrelated():
    reqs = [req("5+ years building iOS apps in Swift")]
    matches = [{"req_id": "R1", "strength": "strong", "evidence_ids": ["L4"], "reason": "degree"}]
    out, revoked = validate_matches(reqs, matches, lines(), original_ids=["R1"])
    assert revoked == 1 and out[0].verdict == "gap" and out[0].revoked == "no_overlap"


def test_valid_credit_keeps_first_overlapping_line_and_text():
    reqs = [req("Shipped an LLM/RAG feature to production"), req("Leading cross-functional pods", must=False)]
    matches = [
        {"req_id": "R1", "strength": "strong", "evidence_ids": ["L4", "L1"], "reason": "rag"},  # L4 unrelated
        {"req_id": "R2", "strength": "partial", "evidence_ids": ["[L2]"], "reason": "pod"},
        {"req_id": "R9", "strength": "strong", "evidence_ids": ["L1"], "reason": "unknown req ignored"},
    ]
    out, revoked = validate_matches(reqs, matches, lines(), original_ids=["R1", "R2"])
    assert revoked == 0
    assert (out[0].verdict, out[0].evidence_line_id) == ("strong", "L1")
    assert out[0].evidence_text.startswith("Shipped a RAG support assistant")
    assert (out[1].verdict, out[1].evidence_line_id) == ("partial", "L2")


def test_unassessed_requirement_is_a_gap():
    out, _ = validate_matches([req("Kubernetes")], [], lines(), original_ids=["R1"])
    assert out[0].verdict == "gap" and out[0].reason == "not assessed"


def test_parse_requirements_dedupes_caps_and_renumbers():
    data = {
        "requirements": [{"id": "X", "text": "SQL", "priority": "must", "category": "ai_technical"}]
        + [{"id": "Y", "text": "sql", "priority": "nice"}]
        + [{"text": f"skill {i}", "priority": "nice", "category": "weird"} for i in range(20)]
        + ["junk", {"text": ""}]
    }
    reqs = parse_requirements(data)
    assert len(reqs) == 14
    assert [r.id for r in reqs[:3]] == ["R1", "R2", "R3"]
    assert reqs[0].must and reqs[0].category == "technical"
    assert reqs[1].text == "skill 0" and reqs[1].category == "other" and not reqs[1].must


# ---------------------------------------------------------------------------------------------- score and cap


def mk(*spec):
    return [req(f"r{i}", must=m, verdict=v) for i, (m, v) in enumerate(spec)]


def test_score_weights_must_double():
    score, band, capped, gaps = score_requirements(
        mk((True, "strong"), (False, "partial"), (False, "strong"))
    )
    assert score == round(100 * (2 + 0.5 + 1) / 4) and band == "High" and not capped and gaps == []


def test_one_must_gap_caps_at_69():
    reqs = mk(*[(True, "strong")] * 5, (True, "gap"), *[(False, "strong")] * 6)
    score, band, capped, gaps = score_requirements(reqs)
    assert round(100 * 16 / 18) > CAP_ONE_GAP
    assert (score, band, capped, gaps) == (69, "Medium", True, ["r5"])


def test_two_must_gaps_cap_at_49():
    reqs = mk(*[(True, "strong")] * 8, (True, "gap"), (True, "gap"))
    score, band, capped, gaps = score_requirements(reqs)
    assert (score, band, capped) == (CAP_MULTI_GAP, "Low", True) and len(gaps) == 2


def test_cap_not_flagged_when_raw_score_already_below():
    score, band, capped, _ = score_requirements(mk((True, "gap"), (True, "partial")))
    assert (score, capped) == (25, False)


def test_nice_gaps_do_not_cap_and_empty_list_scores_zero():
    assert score_requirements(mk((True, "strong"), (False, "gap"), (False, "gap")))[2] is False
    assert score_requirements([])[0] == 0


@pytest.mark.parametrize(
    ("s", "b"), [(100, "High"), (70, "High"), (69, "Medium"), (50, "Medium"), (49, "Low")]
)
def test_bands(s, b):
    assert band_for(s) == b


# ---------------------------------------------------------------------------------------------- fabrication guard


def test_fabrication_check_flags_new_numbers_only():
    src = "Cut tickets by 30% for 2,000 customers in 2024."
    assert fabrication_check("Reduced support tickets 30% across 2000 customers", src) == []
    assert fabrication_check("Reduced tickets 45% for 2,000 customers, saving $1.5M", src) == ["1.5", "45"]
    assert fabrication_check("Owned the roadmap", "") == []
