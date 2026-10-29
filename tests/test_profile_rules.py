"""Rules parser: golden resumes and the hardened date rules (year-only, Since, Present variants, overlaps)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from joblens.profile.extract import extract_text
from joblens.profile.rules import merged_years, parse_text

EVAL = Path(__file__).resolve().parent.parent / "evals" / "profile"
AS_OF = (2026, 10)


def _f1(pred: set[str], gold: set[str]) -> float:
    tp = len(pred & gold)
    if not tp:
        return 0.0
    p, r = tp / len(pred), tp / len(gold)
    return 2 * p * r / (p + r)


@pytest.mark.parametrize(
    "rid, ext",
    [("r01_software_engineer", "pdf"), ("r02_product_manager", "docx"), ("r10_supply_chain_lead_uae", "pdf")],
)
def test_golden_resumes(rid, ext):
    gold = json.loads((EVAL / "gold" / f"{rid}.json").read_text(encoding="utf-8"))
    text = extract_text((EVAL / "resumes" / f"{rid}.{ext}").read_bytes()).text
    p = parse_text(text, AS_OF)
    assert p.titles[0].lower() == gold["titles"][0].lower()
    assert abs(p.total_years - gold["total_years_experience"]) <= 1.0
    assert p.seniority == gold["seniority"]
    assert p.email == gold["email"]
    lower = lambda xs: {x.lower() for x in xs}  # noqa: E731
    assert _f1(lower(p.skills), lower(gold["skills"])) >= 0.8


def _years(block: str) -> float:
    return parse_text(
        "FICTIONAL\nEXPERIENCE\n" + block + "\nEDUCATION\nBSc, Example University, 2010", AS_OF
    ).total_years


def test_year_only_range_is_inclusive():
    assert _years("Analyst, Example Co, 2016 – 2018") == 3.0
    assert _years("Analyst, Example Co, 2018 - 2018") == 1.0


def test_since_and_open_ended_words():
    assert _years("Lead Engineer, Example GmbH\nSince April 2022") == pytest.approx(55 / 12, abs=0.05)
    for word in ("Present", "Current", "Till date", "to date", "Now", "Ongoing", "heute", "actualidad"):
        assert _years(f"Engineer, Example Co, Jan 2026 – {word}") == pytest.approx(10 / 12, abs=0.05), word
    assert _years("Ingenieurin, Beispiel GmbH\nseit 04/2021") == pytest.approx(67 / 12, abs=0.05)


def test_from_to_is_a_closed_range_not_open_ended():
    assert _years("Engineer, Example Co, from 2019 to 2020") == 2.0


def test_overlapping_ranges_merge():
    block = "Engineer, Example Co, Jan 2020 – Dec 2021\nConsultant, Side Gig LLC, Jun 2021 – Mar 2022"
    assert _years(block) == pytest.approx(27 / 12, abs=0.05)
    assert merged_years([(0, 11), (6, 20), (30, 35)]) == pytest.approx((21 + 6) / 12, abs=0.05)


def test_future_end_is_clipped_and_education_is_ignored():
    text = "EXPERIENCE\nEngineer, Example Co, Jan 2026 – Dec 2030\nEDUCATION\nBSc, Example University, 2010 – 2014"
    assert parse_text(text, AS_OF).total_years == pytest.approx(10 / 12, abs=0.05)


def test_career_break_is_not_experience():
    block = "2019/01 → 2019/12    Engineer, Example Co\n2020/01 → 2020/12    Career break — caregiving"
    assert _years(block) == 1.0


def test_month_formats():
    assert _years("Engineer, Example, Mar'18 - Jun'21") == pytest.approx(40 / 12, abs=0.05)
    assert _years("Engineer, Example, 2020-10 – 2022-08") == pytest.approx(23 / 12, abs=0.05)
    assert _years("Engineer, Example, 09/2019 – 08/2020") == 1.0
    assert _years("Ingeniera, Ejemplo S.A., enero de 2020 – diciembre de 2020") == 1.0
