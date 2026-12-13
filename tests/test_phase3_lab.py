"""Phase 3 Lab: frozen cases, gate reruns, reviews and run history.

Acceptance for the Lab:

* the recorded 2026-12-11 CE case reproduces the captured Phase-3 summary,
* the synthetic fixture flips the production gate between the recorded anchor
  (25,800 → BLOCK) and the index entry anchor (25,850 → PASS),
* observations are selected by a frozen cutoff and cannot leak across
  sessions/expiries,
* every run freezes its case snapshot, settings, strategy fingerprint and
  input-data hash, and a later rerun never rewrites an earlier run.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from nifty_three_phase import (
    CE,
    OI_MODE_LADDER,
    OIRow,
    PE,
    Nifty3PConfig,
    _nearest_strike,
    evaluate_oi_gate,
)
from services import phase3_lab as lab
from services.common import StateReadError


# ── Fixtures ───────────────────────────────────────────────────────────


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "phase3_lab.json"
    monkeypatch.setattr(lab, "STORE_FILE", path)
    return path


def _row(strike, put=None, call=None, *, missing_put=False, missing_call=False):
    return {
        "strike": float(strike),
        "put_raw": None if put is None else int(round(put * 100_000)),
        "call_raw": None if call is None else int(round(call * 100_000)),
        "put_lakh": put,
        "call_lakh": call,
        "missing": {"put": missing_put or put is None, "call": missing_call or call is None},
        "source": "test",
    }


def _gate(rows, level=25776.1, settings=None, side="CE"):
    return lab.evaluate_gate(side, level, settings or dict(lab.GATE_SETTINGS), rows)


def _case_ids() -> list[str]:
    return [item["id"] for item in lab.catalog()["cases"]]


# ── Milestone 1: captured case + captured evidence ─────────────────────


def test_catalog_seeds_the_three_lab_cases(store):
    catalog = lab.catalog()
    assert catalog["ok"] is True
    assert _case_ids() == [lab.CASE_REAL_ID, lab.CASE_SYNTH_ID, lab.CASE_NOT_REACHED_ID]
    assert store.is_file(), "the seeded case log must be persisted"
    stored = json.loads(store.read_text(encoding="utf-8"))
    assert stored["version"] == lab.SCHEMA_VERSION
    assert set(stored) == {"version", "cases", "runs", "reviews"}
    for case in catalog["cases"]:
        assert case["content_hash"]
        assert case["anchors"]["level"] == pytest.approx(25776.1)
    assert catalog["engine"]["restart_required"] is False


def test_real_case_reproduces_the_recorded_gate_summary(store):
    detail = lab.case_detail(lab.CASE_REAL_ID)
    recorded = detail["case"]["recorded"]
    assert detail["case"]["setup_id"] == "CUR-2026-12-11-CE-1230-06-25776"
    assert recorded["gate"] == "PASS"
    assert recorded["ref_strike"] == pytest.approx(25800.0)
    assert recorded["diff"] == pytest.approx(45.73, abs=1e-9)
    assert recorded["threshold"] == pytest.approx(12.0)
    assert recorded["pcr"] == pytest.approx(1.198)
    assert recorded["observed_at"] == "13:00"
    assert recorded["source"] == "live"

    run = lab.run_case(lab.CASE_REAL_ID, lab.ANCHOR_BROKEN)
    detail_run = run["detail"]
    assert run["run"]["status"] == "PASS"
    assert detail_run["gate"]["passed"] is True
    assert detail_run["reference_strike"] == pytest.approx(25800.0)
    assert round(detail_run["gate"]["diff"], 2) == pytest.approx(45.73)
    assert detail_run["gate"]["threshold"] == pytest.approx(12.0)
    comparison = detail_run["recorded_comparison"]
    assert comparison is not None
    assert comparison["matches_recorded"] is True
    for check in comparison["checks"]:
        assert check["matches"] is True, check
    # Provenance: the trace has no full ladder, so the gate row is reconstructed
    # and the recorded PCR (from the full live chain) is not overwritten.
    assert detail_run["evidence"]["ladder_source"] == "recorded_summary_reconstruction"
    assert detail_run["gate"]["pcr"] != pytest.approx(1.198)
    assert "full live chain" in comparison["pcr_note"]


def test_real_case_keeps_each_captured_observation_time(store):
    case = lab.case_detail(lab.CASE_REAL_ID)["case"]
    observations = case["observations"]
    assert [item["role"] for item in observations] == [
        "breakout_gate",
        "armed_gate",
        "entry_gate",
    ]
    assert [item["observed_at"] for item in observations] == ["12:35", "12:55", "13:00"]
    assert [item["late"] for item in observations] == [False, False, False]
    assert [item["recorded"]["gate"] for item in observations] == ["BLOCK", "PASS", "PASS"]
    assert [item["recorded"]["diff"] for item in observations] == [-41.14, 30.8, 45.73]
    # Reconstructed raw legs reproduce both the displayed lakh value and the
    # recorded directional difference.
    entry_row = observations[-1]["rows"][0]
    assert observations[-1]["reconstruction_exact"] is True
    assert round(entry_row["put_lakh"], 2) == pytest.approx(129.30)
    assert round(entry_row["call_lakh"], 2) == pytest.approx(83.58)
    assert round(entry_row["put_lakh"] - entry_row["call_lakh"], 2) == pytest.approx(45.73)
    assert observations[-1]["recorded"]["pcr"] == pytest.approx(1.198)


def test_current_rule_reports_missing_25850(store):
    run = lab.run_case(lab.CASE_REAL_ID, lab.ANCHOR_ENTRY)
    detail = run["detail"]
    assert run["run"]["status"] == "BLOCK"
    assert detail["target_strike"] == pytest.approx(25850.0)
    assert detail["reference_strike"] is None
    assert detail["used_row"] is False
    assert detail["gate"]["near_ok"] is False
    assert "25850" in detail["gate"]["reason"]
    assert "not found in OI ladder" in detail["gate"]["reason"]
    assert any("no row in the captured ladder" in note for note in detail["notes"])
    # The recorded result is untouched by the comparison run.
    assert lab.case_detail(lab.CASE_REAL_ID)["case"]["recorded"]["gate"] == "PASS"
    # 25,850 has no captured evidence and the prompt rows must say so.
    case = lab.case_detail(lab.CASE_REAL_ID)["case"]
    candidates = {
        item["strike"]: item
        for item in lab.candidate_rows(case, (case.get("recorded") or {}).get("ref_strike"))
    }
    candidate = candidates[25850.0]
    assert candidate["observed"] is False
    assert candidate["put_lakh"] is None
    assert candidate["reasons"] and "unknown" in candidate["reasons"][0]


def test_synthetic_case_flips_gate_with_the_anchor_only(store):
    baseline = lab.run_case(lab.CASE_SYNTH_ID, lab.ANCHOR_BROKEN)
    entry = lab.run_case(lab.CASE_SYNTH_ID, lab.ANCHOR_ENTRY)
    assert baseline["run"]["status"] == "BLOCK"
    assert baseline["detail"]["reference_strike"] == pytest.approx(25800.0)
    assert baseline["detail"]["gate"]["diff"] == pytest.approx(11.0)
    assert baseline["detail"]["gate"]["threshold"] == pytest.approx(12.0)
    assert entry["run"]["status"] == "PASS"
    assert entry["detail"]["reference_strike"] == pytest.approx(25850.0)
    assert entry["detail"]["gate"]["diff"] == pytest.approx(16.0)
    assert entry["detail"]["gate"]["threshold"] == pytest.approx(12.0)
    assert baseline["detail"]["input_hash"] != entry["detail"]["input_hash"]
    assert baseline["detail"]["case_hash"] == entry["detail"]["case_hash"]
    assert baseline["detail"]["gate"]["passed"] is False
    assert entry["detail"]["gate"]["passed"] is True


def test_reviewed_rule_uses_the_entry_nearest_strike(store):
    """real-2026-12-11-ce-25776 r1 (38dec2698f5045fa).

    The reviewed rule resolves the Phase-3 strike from the Phase-2 entry:
    25,864.55 -> 25,850. That strike never had a captured OI row, so the
    current rule blocks, while the captured broken-level replay still passes
    at 25,800. The synthetic practice ladder flips to PASS at 25,850.
    """
    current = lab.run_case(lab.CASE_REAL_ID)  # default anchor = current rule
    assert current["run"]["anchor"]["key"] == lab.ANCHOR_ENTRY
    assert current["run"]["anchor"]["role"] == "current rule"
    assert current["run"]["status"] == "BLOCK"
    detail = current["detail"]
    assert detail["target_strike"] == pytest.approx(25850.0)
    assert detail["reference_strike"] is None
    assert detail["used_row"] is False
    assert "25850" in detail["gate"]["reason"]
    assert "not found in OI ladder" in detail["gate"]["reason"]

    captured = lab.run_case(lab.CASE_REAL_ID, lab.ANCHOR_BROKEN)
    assert captured["run"]["anchor"]["role"] == "captured evidence (historical replay)"
    assert captured["run"]["status"] == "PASS"
    assert captured["detail"]["target_strike"] == pytest.approx(25800.0)
    assert captured["detail"]["reference_strike"] == pytest.approx(25800.0)
    assert captured["detail"]["recorded_comparison"]["matches_recorded"] is True

    comparison = lab.compare_runs(captured["run"]["id"], current["run"]["id"])
    assert comparison["anchor_changed"] is True
    assert comparison["result"]["changed"] is True
    assert comparison["result"]["baseline_gate"] == "PASS"
    assert comparison["result"]["comparison_gate"] == "BLOCK"

    synthetic = lab.run_case(lab.CASE_SYNTH_ID)  # current rule on the practice ladder
    assert synthetic["run"]["status"] == "PASS"
    assert synthetic["detail"]["reference_strike"] == pytest.approx(25850.0)
    assert synthetic["detail"]["gate"]["diff"] == pytest.approx(16.0)


def test_reviewed_synthetic_25800_vs_25850_uses_the_entry_strike(store):
    """synthetic-ce-25800-vs-25850 r1 (6457e256f5174157).

    The review asked the Phase-3 gate to check the strike nearest the Phase-2
    entry (25,864.55 -> 25,850) instead of the captured broken-level strike
    (25,776.10 -> 25,800). The default current-rule run must therefore PASS at
    25,850 (+16.00L >= 12.00L); the frozen broken-level replay stays BLOCK at
    25,800 (+11.00L < 12.00L) as historical evidence.
    """
    current = lab.run_case(lab.CASE_SYNTH_ID)  # default anchor = current rule
    assert current["run"]["anchor"]["key"] == lab.ANCHOR_ENTRY
    assert current["run"]["anchor"]["role"] == "current rule"
    assert current["run"]["status"] == "PASS"
    detail = current["detail"]
    assert detail["target_strike"] == pytest.approx(25850.0)
    assert detail["reference_strike"] == pytest.approx(25850.0)
    assert detail["used_row"] is True
    assert detail["gate"]["diff"] == pytest.approx(16.0)
    assert detail["gate"]["threshold"] == pytest.approx(12.0)
    assert detail["gate"]["threshold_ok"] is True
    assert detail["gate"]["reason"] == "passed"

    captured = lab.run_case(lab.CASE_SYNTH_ID, lab.ANCHOR_BROKEN)
    assert captured["run"]["anchor"]["role"] == "captured evidence (historical replay)"
    assert captured["run"]["status"] == "BLOCK"
    assert captured["detail"]["target_strike"] == pytest.approx(25800.0)
    assert captured["detail"]["reference_strike"] == pytest.approx(25800.0)
    assert captured["detail"]["gate"]["diff"] == pytest.approx(11.0)
    assert captured["detail"]["gate"]["threshold_ok"] is False
    assert (
        captured["detail"]["gate"]["reason"]
        == "CE OI diff 11.00L < threshold 12.00L"
    )
    assert captured["detail"]["recorded_comparison"]["matches_recorded"] is True
    # The recorded gate is frozen evidence, not rewritten by the current rule.
    recorded = captured["detail"]["case_snapshot"]["recorded"]
    assert recorded["ref_strike"] == pytest.approx(25800.0)
    assert recorded["diff"] == pytest.approx(11.0)
    assert recorded["observed_at"] == "13:00"

    # Candidate rows show which strike each anchor resolves to; both strikes
    # have their own 13:00 IST observation, so neither is an invented row.
    synth_case = lab.case_detail(lab.CASE_SYNTH_ID)["case"]
    candidates = {
        row["strike"]: row for row in lab.candidate_rows(synth_case, 25800.0)
    }
    assert candidates[25800.0]["roles"] == ["actual_reference", "level_target"]
    assert candidates[25800.0]["observed"] is True
    assert candidates[25850.0]["roles"] == ["entry_atm"]
    assert candidates[25850.0]["observed"] is True
    assert candidates[25850.0]["diff_lakh"] == pytest.approx(16.0)

    comparison = lab.compare_runs(captured["run"]["id"], current["run"]["id"])
    assert comparison["anchor_changed"] is True
    assert comparison["result"]["changed"] is True
    assert comparison["result"]["baseline_gate"] == "BLOCK"
    assert comparison["result"]["comparison_gate"] == "PASS"


def test_synthetic_ladder_rows_are_retained_verbatim(store):
    case = lab.case_detail(lab.CASE_SYNTH_ID)["case"]
    rows = {row["strike"]: row for row in case["observations"][0]["rows"]}
    assert rows[25800.0]["put_lakh"] == pytest.approx(27.0)
    assert rows[25800.0]["call_lakh"] == pytest.approx(16.0)
    assert rows[25850.0]["put_lakh"] == pytest.approx(36.0)
    assert rows[25850.0]["call_lakh"] == pytest.approx(20.0)
    assert rows[25800.0]["put_raw"] == 2_700_000
    assert rows[25850.0]["call_raw"] == 2_000_000
    assert all(row["missing"] == {"put": False, "call": False} for row in rows.values())


def test_not_reached_case_shows_phase_3_never_ran(store):
    summary = next(
        item for item in lab.catalog()["cases"] if item["id"] == lab.CASE_NOT_REACHED_ID
    )
    assert summary["phase3"]["reached"] is False
    assert summary["phase3"]["status"] == "NOT_REACHED"
    assert summary["phase3"]["reason"] == "Phase 2 did not trigger"
    assert summary["anchors"]["entry"] is None
    run = lab.run_case(lab.CASE_NOT_REACHED_ID, lab.ANCHOR_BROKEN)
    assert run["run"]["reached"] is False
    assert run["run"]["status"] == "NOT_REACHED"
    assert run["detail"]["gate"] is None
    assert any("Phase 3 not reached" in note for note in run["run"]["notes"])
    # The breakout-time snapshot is retained as context only; no Phase-3 gate
    # was evaluated for this setup.
    case = lab.case_detail(lab.CASE_NOT_REACHED_ID)["case"]
    breakout = next(item for item in case["observations"] if item["role"] == "breakout_gate")
    assert breakout["recorded"]["gate"] == "BLOCK"


def test_not_reached_outcome_run_can_carry_a_verdict(store):
    """The reviewer can judge the outcome: Phase 3 was correctly never reached."""
    run = lab.run_case(lab.CASE_NOT_REACHED_ID, lab.ANCHOR_BROKEN)
    saved = lab.save_review(
        {
            "run_id": run["run"]["id"],
            "verdict": "correct",
            "notes": "Phase 2 never triggered, so Phase 3 was correctly skipped.",
        }
    )
    assert saved["review"]["verdict"] == "correct"
    assert saved["review"]["gate"] is None
    assert lab.get_run(run["run"]["id"])["review"]["verdict"] == "correct"
    case_detail = lab.case_detail(lab.CASE_NOT_REACHED_ID)
    assert case_detail["summary"]["run_count"] == 1
    assert case_detail["review"]["verdict"] == "correct"
    prompt = lab.build_prompt(run["run"]["id"])
    assert prompt["verdict"] == "correct"
    assert "Phase 3 not reached" in prompt["prompt"]


def test_not_reached_reviewed_run_records_the_outcome_without_a_gate(store, monkeypatch):
    """not-reached-2026-12-11-ce-25776 r1 (8c8f925fb71548db).

    The 12:25 breakout above 25,776.10 never produced a Phase-2 entry, so the
    reviewed current-rule run must record NOT_REACHED and must not evaluate the
    Phase-3 gate. The captured 12:30 breakout snapshot (strike 25,800, gate
    BLOCK) stays context only: it never supplies a target, reference row, PASS
    or BLOCK for this run.
    """
    case = lab.case_detail(lab.CASE_NOT_REACHED_ID)["case"]
    assert case["phase3"] == {
        "reached": False,
        "status": "NOT_REACHED",
        "reason": "Phase 2 did not trigger",
    }
    assert case["anchors"]["level"] == pytest.approx(25776.1)
    assert case["anchors"]["entry"] is None
    assert case["trigger"] is None
    observation = next(
        item for item in case["observations"] if item["role"] == "breakout_gate"
    )
    assert observation["observed_at"] == "12:30"
    assert observation["recorded"]["strike"] == pytest.approx(25800.0)
    assert observation["recorded"]["gate"] == "BLOCK"

    gate_calls: list[tuple] = []
    production_gate = lab.evaluate_gate

    def spy(*args, **kwargs):
        gate_calls.append(args)
        return production_gate(*args, **kwargs)

    monkeypatch.setattr(lab, "evaluate_gate", spy)

    run = lab.run_case(lab.CASE_NOT_REACHED_ID)  # reviewed anchor = current rule
    detail = run["detail"]
    assert gate_calls == [], "Phase 3 must not be evaluated before Phase 2 triggers"
    assert run["run"]["status"] == "NOT_REACHED"
    assert detail["status"] == "NOT_REACHED"
    assert detail["reached"] is False
    assert detail["gate"] is None
    assert detail["target_strike"] is None  # no Phase-2 entry to resolve
    assert detail["reference_strike"] is None
    assert detail["used_row"] is False
    assert detail["available"] is False
    assert detail["reason"] == "This anchor has no price in the captured case."
    assert run["run"]["notes"] == ["Phase 3 not reached: Phase 2 did not trigger."]

    # Even the captured broken-level anchor only resolves its 25,800 target:
    # the run still records NOT_REACHED with no gate (Phase 2 was never on).
    broken = lab.run_case(lab.CASE_NOT_REACHED_ID, lab.ANCHOR_BROKEN)
    assert gate_calls == [], "the captured replay must not evaluate a Phase-3 gate"
    assert broken["run"]["status"] == "NOT_REACHED"
    assert broken["detail"]["gate"] is None
    assert broken["detail"]["target_strike"] == pytest.approx(25800.0)
    assert broken["detail"]["reference_strike"] is None
    assert broken["detail"]["used_row"] is False
    assert broken["detail"]["available"] is False


def test_case_revisions_are_frozen_and_edits_create_new_revisions(store):
    original = lab.case_detail(lab.CASE_SYNTH_ID)["case"]
    assert original["revision"] == 1
    run_v1 = lab.run_case(lab.CASE_SYNTH_ID, lab.ANCHOR_BROKEN)
    old_hash = run_v1["detail"]["case_hash"]

    edited = lab.save_case(
        {
            "case_id": lab.CASE_SYNTH_ID,
            "revision": 1,
            "settings": {"oi_threshold": 10.0},
            "ladder": [
                {"strike": 25800, "put_lakh": 27, "call_lakh": 16},
                {"strike": 25850, "put_lakh": 36, "call_lakh": 20},
            ],
        }
    )
    assert edited["revision"] == 2
    assert edited["case"]["revision"] == 2
    new_case = lab.case_detail(lab.CASE_SYNTH_ID)["case"]
    assert new_case["revision"] == 2
    assert new_case["settings"]["oi_threshold"] == pytest.approx(10.0)
    assert lab.case_content_hash(new_case) != old_hash
    # 25,800 was BLOCK at 12 lakh, PASS at 10 lakh.
    run_v2 = lab.run_case(lab.CASE_SYNTH_ID, lab.ANCHOR_BROKEN)
    assert run_v2["detail"]["case_revision"] == 2
    assert run_v2["run"]["status"] == "PASS"
    # The old run keeps its revision, snapshot and hash.
    stored = lab.get_run(run_v1["run"]["id"])
    assert stored["detail"]["case_revision"] == 1
    assert stored["detail"]["case_hash"] == old_hash
    assert stored["detail"]["case_snapshot"]["settings"]["oi_threshold"] == pytest.approx(12.0)
    assert stored["detail"]["case_snapshot"]["revision"] == 1

    with pytest.raises(lab.LabError, match="frozen"):
        lab.save_case({"case_id": lab.CASE_REAL_ID, "revision": 1, "settings": {"oi_threshold": 5}})
    with pytest.raises(lab.LabError, match="changed in another tab"):
        lab.save_case({"case_id": lab.CASE_SYNTH_ID, "revision": 1, "settings": {"oi_threshold": 11}})


def test_case_edit_validation(store):
    with pytest.raises(lab.LabError, match="at least one"):
        lab.save_case({"case_id": lab.CASE_SYNTH_ID, "revision": 1, "ladder": []})
    with pytest.raises(lab.LabError, match="Duplicate"):
        lab.save_case(
            {
                "case_id": lab.CASE_SYNTH_ID,
                "revision": 1,
                "ladder": [
                    {"strike": 25800, "put_lakh": 1, "call_lakh": 1},
                    {"strike": 25800, "put_lakh": 2, "call_lakh": 2},
                ],
            }
        )
    with pytest.raises(lab.LabError, match="at least one OI leg"):
        lab.save_case(
            {
                "case_id": lab.CASE_SYNTH_ID,
                "revision": 1,
                "ladder": [{"strike": 25800, "put_lakh": None, "call_lakh": ""}],
            }
        )
    with pytest.raises(lab.LabError, match="OI threshold"):
        lab.save_case(
            {"case_id": lab.CASE_SYNTH_ID, "revision": 1, "settings": {"oi_threshold": -1}}
        )
    with pytest.raises(lab.LabError, match="whole number"):
        lab.save_case(
            {"case_id": lab.CASE_SYNTH_ID, "revision": 1, "settings": {"oi_strike_step": 25.5}}
        )


def test_missing_ladder_leg_survives_as_a_missing_flag(store):
    lab.save_case(
        {
            "case_id": lab.CASE_SYNTH_ID,
            "revision": 1,
            "ladder": [
                {"strike": 25800, "put_lakh": 27, "call_lakh": None},
                {"strike": 25850, "put_lakh": 36, "call_lakh": 20},
            ],
        }
    )
    case = lab.case_detail(lab.CASE_SYNTH_ID)["case"]
    row = next(item for item in case["observations"][0]["rows"] if item["strike"] == 25800.0)
    assert row["missing"]["call"] is True
    assert row["call_lakh"] is None
    # The production adapter normalizes the missing leg to zero for the gate,
    # but the Lab keeps the gap visible instead of pretending zero OI was measured.
    run = lab.run_case(lab.CASE_SYNTH_ID, lab.ANCHOR_BROKEN)
    gate_row = next(item for item in run["detail"]["gate"]["rows"] if item["strike"] == 25800.0)
    assert gate_row["missing"]["call"] is True
    assert any("missing" in reason.lower() for reason in gate_row["reasons"])
    assert run["detail"]["reference_strike"] == pytest.approx(25800.0)
    assert run["detail"]["gate"]["call_oi"] == pytest.approx(0.0)
    assert run["detail"]["gate"]["diff"] == pytest.approx(27.0)


def test_later_market_data_cannot_rewrite_the_reviewed_case(store, tmp_path, monkeypatch):
    run = lab.run_case(lab.CASE_REAL_ID, lab.ANCHOR_BROKEN)
    original_bars = json.loads(json.dumps(run["detail"]["case_snapshot"]["bars"]))
    original_case_hash = run["detail"]["case_hash"]

    # A later poll overwrites the local CSV with a different session.
    frame = pd.read_csv(lab.INDEX_CSV)
    frame.loc[frame["timestamp"].str.startswith("2026-12-11"), ["open", "high", "low", "close"]] = 1.0
    changed_csv = tmp_path / "NIFTY50_minutes5.csv"
    frame.to_csv(changed_csv, index=False)
    monkeypatch.setattr(lab, "INDEX_CSV", changed_csv)
    lab._session_bars_cached.cache_clear()

    reopened = lab.case_detail(lab.CASE_REAL_ID)
    assert reopened["case"]["bars"] == original_bars
    assert reopened["summary"]["content_hash"] == original_case_hash
    stored_run = lab.get_run(run["run"]["id"])
    assert stored_run["detail"]["case_snapshot"]["bars"] == original_bars
    assert stored_run["detail"]["case_hash"] == original_case_hash


# ── Milestone 1: evidence selection and provenance ─────────────────────


def test_observation_eligibility_rejects_other_sessions_and_expiries(store):
    data = lab._load()
    case = data["cases"][lab.CASE_REAL_ID]
    foreign_session = {
        "id": "future@09:00",
        "role": "entry_gate",
        "role_label": "Foreign session",
        "observed_at": "09:00",
        "session": "2026-12-12",
        "expiry": None,
        "source": "recorded",
        "source_ref": "live",
        "late": False,
        "bar_index": 0,
        "rows": [lab._row_from_lakhs(25800, 999, 1, source="test")],
        "recorded": {"gate": "PASS", "strike": 25800.0, "diff": 998},
    }
    foreign_expiry = json.loads(json.dumps(foreign_session))
    foreign_expiry["id"] = "otherexpiry@13:00"
    foreign_expiry["session"] = "2026-12-11"
    foreign_expiry["observed_at"] = "13:00"
    foreign_expiry["expiry"] = "2026-12-31"
    case["observations"] = list(case["observations"]) + [foreign_session, foreign_expiry]

    visible = {item["id"] for item in lab.eligible_observations(case, "13:00")}
    assert "entry_gate@13:00" in visible
    assert "future@09:00" not in visible
    assert "otherexpiry@13:00" not in visible
    assert lab._observation_visible(foreign_session, case, "23:59") is False
    assert (
        lab._observation_visible(foreign_expiry, case, "23:59") is False
    )


def test_late_observation_flag_is_retained(store):
    data = lab._load()
    case = data["cases"][lab.CASE_REAL_ID]
    case["observations"][-1]["source_ref"] = "late_snapshot"
    case["observations"][-1]["late"] = True
    lab._write(data)
    packet = lab._packet(case, lab.VIEW_BAR_CLOSE)
    assert packet["observation"]["late"] is True
    assert packet["observation"]["source_ref"] == "late_snapshot"
    assert lab._evidence_brief({**packet, "eligible": []})["late"] is True


def test_case_detail_exposes_the_chart_timeline(store):
    detail = lab.case_detail(lab.CASE_REAL_ID)
    case = detail["case"]
    assert [event["kind"] for event in case["events"]] == ["breakout", "armed", "trigger"]
    assert [event["bar_index"] for event in case["events"]] == [39, 43, 44]
    assert case["trigger"]["time"] == "12:55"
    assert case["trigger"]["note"].startswith("The candle shows the index crossed")
    assert case["bars"][44]["clock"] == "12:55"
    assert len(case["bars"]) == 77
    assert case["anchors"]["entry_atm"] if "entry_atm" in case["anchors"] else True
    assert detail["summary"]["anchors"]["entry_atm"] == pytest.approx(25850.0)
    assert detail["case"]["expiry"] is None
    assert "not captured" in detail["case"]["expiry_source"]


def test_session_bars_come_from_the_local_project_csv(store):
    bars = lab.session_bars("2026-12-11")
    assert len(bars) == 77
    assert bars[0]["clock"] == "09:15"
    assert bars[-1]["clock"] == "15:35"
    assert bars[44]["time"] == "2026-12-11 12:55"
    assert bars[44]["close"] == pytest.approx(25866.5)
    with pytest.raises(lab.LabError):
        lab.session_bars("1990-01-01")


# ── Milestone 1: production gate parity ────────────────────────────────


def test_nearest_strike_matches_the_production_resolver(store):
    levels = [25776.1, 25825.0, 25824.99, 25800.0, 25849.999, 25900.0, 25750.25]
    for step in (50, 100, 25):
        for offset in (0, 1, -1):
            for level in levels:
                assert lab._target_strike(
                    level, {"oi_strike_step": step, "oi_strike_offset": offset}
                ) == _nearest_strike(level, step, offset)


def _assert_gate_matches_production(side, level, settings, rows):
    got = lab.evaluate_gate(side, level, settings, rows)
    ladder = [
        OIRow(strike=row["strike"], put_oi=row["put_lakh"] or 0.0, call_oi=row["call_lakh"] or 0.0)
        for row in rows
    ]
    config = Nifty3PConfig(
        oi_mode=OI_MODE_LADDER,
        oi_threshold=settings["oi_threshold"],
        oi_strike_step=settings["oi_strike_step"],
        oi_strike_offset=settings["oi_strike_offset"],
        oi_require_near=settings["oi_require_near"],
        pcr_min_ce=settings["pcr_min_ce"],
        pcr_max_pe=settings["pcr_max_pe"],
    )
    expected = evaluate_oi_gate(side, level, config, ladder)
    assert got["passed"] == expected.passed
    assert got["available"] == expected.available
    assert got["reason"] == expected.reason
    assert got["near_ok"] == expected.near_ok
    assert got["threshold_ok"] == expected.threshold_ok
    assert got["pcr_ok"] == expected.pcr_ok
    assert got["ref_strike"] == expected.ref_strike
    if expected.diff is None:
        assert got["diff"] is None
    else:
        assert got["diff"] == pytest.approx(expected.diff, abs=1e-9)
    return got


def test_gate_parity_ce_arithmetic_and_equality(store):
    settings = dict(lab.GATE_SETTINGS)
    blocked = _assert_gate_matches_production("CE", 25776.1, settings, [_row(25800, 10, 5)])
    assert blocked["passed"] is False
    assert blocked["diff"] == pytest.approx(5.0)
    equal = _assert_gate_matches_production("CE", 25776.1, settings, [_row(25800, 17, 5)])
    assert equal["passed"] is True, "equality must pass the threshold"
    assert equal["diff"] == pytest.approx(12.0)
    passing = _assert_gate_matches_production("CE", 25776.1, settings, [_row(25800, 20, 5)])
    assert passing["passed"] is True
    assert passing["diff"] == pytest.approx(15.0)


def test_gate_parity_pe_arithmetic_and_equality(store):
    settings = dict(lab.GATE_SETTINGS)
    passing = _assert_gate_matches_production("PE", 25864.55, settings, [_row(25850, 5, 20)])
    assert passing["passed"] is True
    assert passing["diff"] == pytest.approx(15.0)
    equal = _assert_gate_matches_production("PE", 25864.55, settings, [_row(25850, 5, 17)])
    assert equal["passed"] is True
    blocked = _assert_gate_matches_production("PE", 25864.55, settings, [_row(25850, 5, 10)])
    assert blocked["passed"] is False


def test_gate_parity_half_step_rounding_and_offset(store):
    settings = dict(lab.GATE_SETTINGS)
    rows = [_row(25800, 20, 5), _row(25850, 20, 5)]
    # 25,825 is exactly halfway: half-up rounds to 25,850.
    half_up = _assert_gate_matches_production("CE", 25825.0, settings, rows)
    assert half_up["ref_strike"] == pytest.approx(25850.0)
    below = _assert_gate_matches_production("CE", 25824.99, settings, rows)
    assert below["ref_strike"] == pytest.approx(25800.0)
    offset_settings = {**settings, "oi_strike_offset": 1}
    offset = _assert_gate_matches_production("CE", 25776.1, offset_settings, rows)
    assert offset["ref_strike"] == pytest.approx(25850.0)


def test_gate_parity_absent_target_exact_and_fallback_tie(store):
    settings = dict(lab.GATE_SETTINGS)
    level = 25825.0  # target 25,850
    rows = [_row(25800, 20, 5), _row(25900, 20, 5)]
    exact = _assert_gate_matches_production("CE", level, settings, rows)
    assert exact["passed"] is False
    assert exact["available"] is True
    assert exact["target_strike"] == pytest.approx(25850.0)
    assert "not found in OI ladder" in exact["reason"]

    fallback_settings = {**settings, "oi_require_near": False}
    fallback = _assert_gate_matches_production("CE", level, fallback_settings, rows)
    assert fallback["ref_strike"] == pytest.approx(25800.0), "a tie picks the lower strike"
    assert fallback["passed"] is True


def test_gate_parity_pcr_enabled_and_missing_call_oi(store):
    settings = {**lab.GATE_SETTINGS, "pcr_min_ce": 1.2}
    rows = [_row(25800, 20, 5), _row(25900, 10, 10)]
    passing = _assert_gate_matches_production("CE", 25776.1, settings, rows)
    assert passing["pcr"] == pytest.approx(2.0)
    assert passing["pcr_configured"] is True
    assert passing["passed"] is True
    assert "pcr_input" in {role for row in passing["rows"] for role in row["roles"]}

    zero_call = [_row(25800, 20, 0)]
    blocked = _assert_gate_matches_production("CE", 25776.1, settings, zero_call)
    assert blocked["pcr"] is None
    assert blocked["pcr_ok"] is False
    assert blocked["passed"] is False
    assert "PCR unavailable" in blocked["reason"]

    incomplete = [_row(25800, 20, None, missing_call=True)]
    blocked_incomplete = _assert_gate_matches_production("CE", 25776.1, settings, incomplete)
    assert blocked_incomplete["passed"] is False
    assert blocked_incomplete["pcr_ok"] is False
    assert any("call leg missing" in reason for reason in blocked_incomplete["rows"][0]["reasons"])


def test_missing_target_still_gets_a_row_with_a_reason(store):
    gate = _gate([_row(25800, 27, 16)], level=25864.55)
    assert gate["passed"] is False
    ghost = next(row for row in gate["rows"] if row["strike"] == 25850.0)
    assert ghost["source"] == "not_captured"
    assert ghost["roles"] == ["target"]
    assert ghost["put_lakh"] is None
    assert ghost["reasons"]


# ── Milestone 3: deterministic runs, reviews and comparison ────────────


def test_runs_store_identity_fields_and_are_deterministic(store):
    first = lab.run_case(lab.CASE_REAL_ID, lab.ANCHOR_BROKEN)
    second = lab.run_case(lab.CASE_REAL_ID, lab.ANCHOR_BROKEN)
    detail = first["detail"]
    assert detail["strategy_fingerprint"] == lab._file_sha(lab.STRATEGY_FILE)
    assert detail["strategy_file"] == "nifty_three_phase.py"
    assert detail["settings"] == lab.GATE_SETTINGS
    assert detail["case_revision"] == 1
    assert detail["case_snapshot"]["bars"]
    assert len(detail["input_hash"]) == 64
    assert len(detail["case_hash"]) == 64
    assert first["detail"]["input_hash"] == second["detail"]["input_hash"]
    assert first["detail"]["case_hash"] == second["detail"]["case_hash"]
    assert first["detail"]["strategy_fingerprint"] == second["detail"]["strategy_fingerprint"]
    comparison = lab.compare_runs(first["run"]["id"], second["run"]["id"])
    assert comparison["same_inputs"] is True
    assert comparison["result"]["changed"] is False
    assert "Identical gate inputs" in comparison["notes"][0]


def test_run_rejects_unknown_anchor_and_view(store):
    with pytest.raises(lab.LabError, match="anchor"):
        lab.run_case(lab.CASE_REAL_ID, "somewhere_else")
    with pytest.raises(lab.LabError, match="view"):
        lab.run_case(lab.CASE_REAL_ID, lab.ANCHOR_BROKEN, "whenever")


def test_review_workflow_saves_a_plain_verdict(store):
    """A plain verdict + reason saves and reopens without an expected answer."""
    run = lab.run_case(lab.CASE_REAL_ID)  # current rule: entry anchor
    saved = lab.save_review(
        {"run_id": run["run"]["id"], "verdict": "correct", "notes": "Looks right."}
    )
    review = saved["review"]
    assert review["verdict"] == "correct"
    assert review["run_id"] == run["run"]["id"]
    assert "expectation_key" not in review
    assert "expectation_hash" not in review
    assert "expectation" not in saved
    reopened = lab.get_run(run["run"]["id"])
    assert reopened["review"]["verdict"] == "correct"
    assert "expectation" not in reopened
    opened_case = lab.case_detail(lab.CASE_REAL_ID)
    assert opened_case["review"]["verdict"] == "correct"
    assert "expectation" not in opened_case


def test_review_validation_and_change_request(store):
    run = lab.run_case(lab.CASE_REAL_ID, lab.ANCHOR_BROKEN)
    with pytest.raises(lab.LabError, match="Choose Correct"):
        lab.save_review({"run_id": run["run"]["id"], "verdict": "maybe", "notes": ""})
    with pytest.raises(lab.LabError, match="Explain"):
        lab.save_review(
            {"run_id": run["run"]["id"], "verdict": "change_requested", "notes": ""}
        )
    saved = lab.save_review(
        {
            "run_id": run["run"]["id"],
            "verdict": "change_requested",
            "notes": "The rule should also check the strike nearest the entry before passing.",
        }
    )
    assert saved["review"]["verdict"] == "change_requested"
    with pytest.raises(lab.LabError, match="Run not found"):
        lab.save_review(
            {"run_id": "missing", "verdict": "needs_evidence", "notes": "Evidence is missing."}
        )


def test_compare_runs_across_revisions_reports_settings_and_result(store):
    baseline = lab.run_case(lab.CASE_SYNTH_ID, lab.ANCHOR_BROKEN)
    lab.save_case(
        {"case_id": lab.CASE_SYNTH_ID, "revision": 1, "settings": {"oi_threshold": 10.0}}
    )
    comparison_run = lab.run_case(lab.CASE_SYNTH_ID, lab.ANCHOR_BROKEN)
    result = lab.compare_runs(baseline["run"]["id"], comparison_run["run"]["id"])
    assert result["same_case"] is True
    assert result["same_revision"] is False
    assert result["same_inputs"] is False
    assert result["result"] == {
        "changed": True,
        "baseline_gate": "BLOCK",
        "comparison_gate": "PASS",
    }
    assert result["settings_changed"] == [
        {"key": "oi_threshold", "before": 12.0, "after": 10.0}
    ]
    assert any("Different case revisions" in note for note in result["notes"])
    assert any("Gate result changed" in note for note in result["notes"])
    with pytest.raises(lab.LabError, match="different runs"):
        lab.compare_runs(baseline["run"]["id"], baseline["run"]["id"])
    with pytest.raises(lab.LabError, match="Run not found"):
        lab.compare_runs(baseline["run"]["id"], "nope")
    entry = lab.run_case(lab.CASE_SYNTH_ID, lab.ANCHOR_ENTRY)
    anchor_compare = lab.compare_runs(baseline["run"]["id"], entry["run"]["id"])
    assert anchor_compare["anchor_changed"] is True
    assert anchor_compare["reference"] == {
        "baseline": 25800.0,
        "comparison": 25850.0,
        "changed": True,
    }
    assert anchor_compare["result"]["changed"] is True


def test_corrupt_state_is_reported_not_silently_reset(store):
    store.write_text("{not json", encoding="utf-8")
    with pytest.raises(StateReadError):
        lab._load()
    store.write_text(json.dumps({"version": 99, "cases": {}, "runs": [], "reviews": []}), encoding="utf-8")
    with pytest.raises(StateReadError):
        lab._load()
    store.write_text(json.dumps({"version": lab.SCHEMA_VERSION, "cases": {}, "runs": []}), encoding="utf-8")
    with pytest.raises(StateReadError):
        lab._load()


def test_engine_restart_guard_blocks_new_runs(store, tmp_path, monkeypatch):
    unrelated = tmp_path / "nifty_three_phase.py"
    unrelated.write_text("# a different engine build\n", encoding="utf-8")
    monkeypatch.setattr(lab, "STRATEGY_FILE", unrelated)
    status = lab.engine_status()
    assert status["restart_required"] is True
    assert status["changed_files"]
    with pytest.raises(lab.RestartRequired):
        lab.run_case(lab.CASE_REAL_ID, lab.ANCHOR_BROKEN)


# ── Coding-agent prompt (Phase 2 parity) ───────────────────────────────


def test_agent_prompt_from_a_saved_verdict_has_the_evidence_and_comment_format(store):
    run = lab.run_case(lab.CASE_REAL_ID, lab.ANCHOR_BROKEN)
    review = lab.save_review(
        {
            "run_id": run["run"]["id"],
            "verdict": "change_requested",
            "notes": (
                "The gate should also check the strike nearest the entry (25,850) "
                "before passing a CE signal."
            ),
        }
    )["review"]
    prompt = lab.build_prompt(run["run"]["id"])
    assert prompt["ok"] is True
    assert prompt["review_id"] == review["id"]
    assert prompt["verdict"] == "change_requested"
    assert prompt["verdict_label"] == "Wrong - change requested" or prompt["verdict_label"] == "Wrong — change requested"
    text = prompt["prompt"]
    for needle in (
        "Phase 3 Lab review",
        lab.CASE_REAL_ID,
        run["run"]["id"],
        "CUR-2026-12-11-CE-1230-06-25776",
        "25,776.10",
        "25,864.55",
        "25,800.00",
        "25,850.00",
        "+45.73L",
        "12.00L",
        "evaluate_oi_gate",
        "_nearest_strike",
        "# Phase 3 Lab",
        "Case comment name: #P3TestCase1",
        "· #P3TestCase1 · review verdict: change_requested —",
        "nifty_three_phase.py",
        "tests/test_phase3_lab.py",
        "smallest strategy change",
        "Exact reproducible case fixture",
        "The gate should also check the strike nearest the entry",
    ):
        assert needle in text, needle
    assert "— (missing)" not in text
    assert len(text) < 40_000, len(text)
    assert prompt["current_hashes"]["nifty_three_phase.py"] == lab._file_sha(lab.STRATEGY_FILE)
    assert prompt["line_hints"]["evaluate_oi_gate"] and prompt["line_hints"]["nearest_strike"]
    # Selecting the saved review by id renders the same prompt.
    again = lab.build_prompt(run["run"]["id"], review["id"])
    assert again["prompt"] == text


def test_agent_prompt_requires_a_saved_verdict(store):
    run = lab.run_case(lab.CASE_REAL_ID, lab.ANCHOR_BROKEN)
    with pytest.raises(lab.LabError, match="Save a verdict"):
        lab.build_prompt(run["run"]["id"])
    with pytest.raises(lab.LabError, match="Save a verdict"):
        lab.build_prompt(run["run"]["id"], "missing-review-id")


def test_agent_prompt_for_needs_evidence_asks_for_data_not_a_code_change(store):
    run = lab.run_case(lab.CASE_SYNTH_ID, lab.ANCHOR_ENTRY)
    lab.save_review(
        {
            "run_id": run["run"]["id"],
            "verdict": "needs_evidence",
            "notes": "Capture the 25,850 OI row before deciding whether the rule should check it.",
        }
    )
    text = lab.build_prompt(run["run"]["id"])["prompt"]
    assert "Gather evidence for my Phase 3 Lab review" in text
    assert "Do not change the strategy" in text
    assert "smallest additional evidence" in text
    assert "25,850.00" in text
    assert "Capture the 25,850 OI row" in text
    assert "smallest strategy change" not in text


def test_agent_prompt_for_correct_preserves_behaviour(store):
    run = lab.run_case(lab.CASE_REAL_ID)  # current rule: entry anchor -> BLOCK
    lab.save_review(
        {"run_id": run["run"]["id"], "verdict": "correct", "notes": "Matches the evidence."}
    )
    payload = lab.build_prompt(run["run"]["id"])
    text = payload["prompt"]
    assert payload["verdict"] == "correct"
    assert "preserve the behaviour" in text
    assert "Case comment name: #P3TestCase1" in text
    assert "· #P3TestCase1 · review verdict: correct —" in text
    # The removed optional expected answer must not appear anywhere in the prompt.
    assert "Optional expected answer" not in text
    assert "Expectation used" not in text
    assert '"reviewed_expectation"' not in text
    assert '"expectation_key"' not in text
    assert '"expectation_hash"' not in text


def test_p3_test_case_comment_names_are_stable(store):
    data = lab._load()
    assert lab.p3_test_case_name(lab.CASE_REAL_ID, data) == "#P3TestCase1"
    assert lab.p3_test_case_name(lab.CASE_SYNTH_ID, data) == "#P3TestCase2"
    assert lab.p3_test_case_name(lab.CASE_NOT_REACHED_ID, data) == "#P3TestCase3"
    assert lab.p3_test_case_name("future-case", data) == "#P3TestCase<unknown>"
    data["cases"] = {**data["cases"], "future-case": {}}
    assert lab.p3_test_case_name("future-case", data) == "#P3TestCase4"


def test_agent_prompt_uses_the_short_case_name_and_verdict_convention(store):
    synth = lab.run_case(lab.CASE_SYNTH_ID, lab.ANCHOR_ENTRY)
    lab.save_review(
        {
            "run_id": synth["run"]["id"],
            "verdict": "change_requested",
            "notes": "Check the strike nearest the entry before passing.",
        }
    )
    synth_text = lab.build_prompt(synth["run"]["id"])["prompt"]
    assert "Case comment name: #P3TestCase2" in synth_text
    assert "· #P3TestCase2 · review verdict: change_requested —" in synth_text

    not_reached = lab.run_case(lab.CASE_NOT_REACHED_ID)
    lab.save_review(
        {
            "run_id": not_reached["run"]["id"],
            "verdict": "correct",
            "notes": "Phase 3 was correctly skipped.",
        }
    )
    not_reached_text = lab.build_prompt(not_reached["run"]["id"])["prompt"]
    assert "Case comment name: #P3TestCase3" in not_reached_text
    assert "· #P3TestCase3 · review verdict: correct —" in not_reached_text


def test_agent_prompt_uses_the_frozen_run_snapshot_after_a_case_edit(store):
    run = lab.run_case(lab.CASE_SYNTH_ID, lab.ANCHOR_BROKEN)
    lab.save_review(
        {
            "run_id": run["run"]["id"],
            "verdict": "change_requested",
            "notes": "The threshold comparison should be reviewed for this strike.",
        }
    )
    lab.save_case(
        {"case_id": lab.CASE_SYNTH_ID, "revision": 1, "settings": {"oi_threshold": 10.0}}
    )
    text = lab.build_prompt(run["run"]["id"])["prompt"]
    assert f'"oi_threshold": 12.0' in text, "the prompt must describe the frozen revision, not the edited one"
    assert "revision 1" in text
    assert "threshold: 12.00L" in text
