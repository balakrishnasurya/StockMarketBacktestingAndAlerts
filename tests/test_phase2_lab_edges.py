"""Boundary fixtures for the Phase 2 Lab; these are questions, not verdicts."""

from __future__ import annotations

import copy

from services import phase2_lab as lab
from tools.seed_phase2_lab_edges import boundary_cases, seed


def test_boundary_fixtures_match_the_current_engine():
    cases = boundary_cases()
    assert len(cases) == 10
    assert len({case["title"] for case in cases}) == len(cases)
    for raw in cases:
        case = lab.validate_case(raw, case_id="edge-preview", revision=1, origin="custom")
        result = lab._execute(case)
        assert result["suggestion_matches"], raw["title"]

    delayed = [case for case in cases if "one candle late" in case["title"]]
    assert len(delayed) == 2
    for raw in delayed:
        result = lab._execute(lab.validate_case(raw, case_id="edge-preview", revision=1, origin="custom"))
        assert result["signals"][0]["time"] == "09:35"


def test_reviewed_zero_buffer_cases_keep_the_original_closes():
    """Cases 19/22 requested breakouts at 103/97, rather than equality at 100."""
    cases = boundary_cases()
    for index, side, close in ((2, "CE", 103.0), (5, "PE", 97.0)):
        raw = cases[index]
        assert raw["bars"][1]["close"] == close
        assert raw["bars"][1][f"expected_{side.lower()}"] == "breakout"
        assert "zero" in raw["question"].lower()


def test_seed_appends_unreviewed_cases_without_renumbering_existing_cases(tmp_path, monkeypatch):
    monkeypatch.setattr(lab, "STORE_FILE", tmp_path / "phase2_lab.json")
    prior = copy.deepcopy(lab.catalog()["cases"][0])
    prior.pop("id")
    prior["title"] = "Existing custom case"
    existing = lab.save_case(prior)["case"]
    first_new_number = existing["case_number"] + 1

    added = seed()
    assert len(added) == 10
    assert [case["number"] for case in added] == list(range(first_new_number, first_new_number + 10))
    catalog = lab.catalog()["cases"]
    assert next(case for case in catalog if case["id"] == existing["id"])["case_number"] == existing["case_number"]
    for item in added:
        case = next(case for case in catalog if case["id"] == item["id"])
        assert case["last_review"] is None
        assert case["run_count"] == 1
    assert seed() == []
    assert len(lab.catalog()["cases"]) == len(catalog)
