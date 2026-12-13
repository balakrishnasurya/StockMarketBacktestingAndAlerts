"""Phase 2 Lab: repeatable cases, review history, export, and test delivery."""
from __future__ import annotations

import copy
import io
from datetime import datetime, timedelta

import pytest
from openpyxl import load_workbook

from services import phase2_lab as lab

# Lab-case traceability (see docs/LAB_CASE_TRACEABILITY.md): cases 3/4 are the
# wick-trigger reviews; cases 15/16 supplied the fixed crossing-price fill rule;
# case 5 (pe_reclaim) was revised on 2026-12-11: pullback wick depth is
# unrestricted, but a close through the broken level invalidates the setup
# (CE mirrored); case 6 (ce_retest) removed the pullback retest gate; cases 7
# (ce_rearm) and 8 (ce_expiry) were accepted as correct; case 9 (ce_invalidated)
# revised 2026-12-11: a close through the broken level invalidates (accepted;
# PE mirrored); case 10 (ce_exact_buffer) confirmed the wick above the pullback
# high triggers with no +1 buffer; case 11 (ce_outside_session) extended the
# active session to
# 09:20–15:15 IST; case 12 (ce_two_levels) accepted the highest crossed CE
# level; case 13 (ce_cooldown) kept the 5-bar per-level cooldown; case 14
# (pe_other_level_cooldown) revision 2 (2026-12-11): revision 1 was restored to
# its reviewed fixture (09:55 close 25,653.30), where the close rule invalidates
# the second setup, and the rebuilt 09:55 close 25,640.00 restores the accepted
# two-call cooldown timeline; case 17 (7d45d13a8b0d) kept the strict-close
# breakout (a wick touch is not one); case 18 (e15e4f2c695a) confirmed a wick
# crossing the level is not enough; case 19 (1d72a4d759a6) removed the default
# 3-point breakout buffer; case 20 (b6990bcbb2c0) confirmed the PE mirror (a wick touch
# is not a breakdown); case 21 (213d1743acb5) confirmed a wick crossing is not
# enough; case 22 (eb2276445ab2) confirmed the zero default buffer on the PE
# side; case 23 (0a25640921e6) confirmed exact-touch pullbacks arm despite
# legacy retest settings; case 24 (3060d781efb1) kept the delayed trigger with
# max_wait_trig = 0; case 25 (db5308a5423b) confirmed the PE mirror; case 26
# (0c4ed35e0d82) confirmed an exact touch of the pullback low does not trigger.


@pytest.fixture
def lab_store(tmp_path, monkeypatch):
    path = tmp_path / "phase2_lab.json"
    monkeypatch.setattr(lab, "STORE_FILE", path)
    return path


def test_starter_cases_are_unreviewed_and_exercise_the_engine(lab_store):
    cases = lab.catalog()["cases"]
    assert len(cases) >= 12
    assert [case["case_number"] for case in cases] == list(range(1, len(cases) + 1))
    assert all(case["last_review"] is None for case in cases)
    for case in cases:
        result = lab._execute(lab.validate_case(case, case_id=case["id"], revision=1, origin="starter"))
        assert result["suggestion_matches"], case["id"]
    multi = lab._execute(lab.STARTER_BY_ID["ce_two_levels"])
    assert multi["steps"][1]["events"]["ce"][0]["level"] == 105
    exact = lab._execute(lab.STARTER_BY_ID["ce_exact_buffer"])
    assert [(signal["side"], signal["time"]) for signal in exact["signals"]] == [("CE", "09:30")]
    late = lab._execute(lab.STARTER_BY_ID["ce_outside_session"])
    assert [(signal["side"], signal["time"]) for signal in late["signals"]] == [("CE", "15:05")]
    assert late["steps"][-1]["events"]["ce"][0]["kind"] == "trigger"
    cool = lab._execute(lab.STARTER_BY_ID["ce_cooldown"])
    assert "cooldown" in cool["steps"][-1]["explain"]["ce"]["text"]
    other_level = lab._execute(lab.STARTER_BY_ID["pe_other_level_cooldown"])
    assert [(signal["time"][-5:], signal["level"]) for signal in other_level["signals"]] == [("09:35", 25776.55)]
    assert other_level["steps"][7]["events"]["pe"][0]["kind"] == "breakout"
    assert other_level["steps"][7]["events"]["pe"][0]["level"] == 25646.0
    assert other_level["steps"][8]["events"]["pe"][0]["kind"] == "invalidated"
    assert other_level["steps"][9]["events"]["pe"][0]["kind"] == "breakout"


def test_wick_cases_trigger_at_the_crossing_price(lab_store):
    """Cases ce_wick/pe_wick rev 1: entry is the crossing price, fixed 30/45."""
    ce = lab._execute(lab.validate_case(lab.STARTER_BY_ID["ce_wick"], case_id="ce_wick", revision=1, origin="starter"))
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]]) for step in ce["steps"][1:]] == [
        ("09:20", ["breakout"]),
        ("09:25", ["armed"]),
        ("09:30", ["trigger"]),
    ]
    assert [(signal["side"], signal["time"], signal["entry"], signal["stop"], signal["target"]) for signal in ce["signals"]] == [
        ("CE", "09:30", 104.0, 74.0, 149.0)
    ]
    assert ce["suggestion_matches"] is True

    pe = lab._execute(lab.validate_case(lab.STARTER_BY_ID["pe_wick"], case_id="pe_wick", revision=1, origin="starter"))
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["pe"]]) for step in pe["steps"][1:]] == [
        ("09:20", ["breakout"]),
        ("09:25", ["armed"]),
        ("09:30", ["trigger"]),
    ]
    assert [(signal["side"], signal["time"], signal["entry"], signal["stop"], signal["target"]) for signal in pe["signals"]] == [
        ("PE", "09:30", 96.2, 126.2, 51.2)
    ]
    assert pe["suggestion_matches"] is True


def test_decisions_b_ce_case_15_books_the_crossing_price_ticket(lab_store):
    """Case 15 (`6b828d493ecb`, revision 2): Decision B crossing-price fill.

    The reviewer enters when the next candle crosses the 104.00 pullback high,
    with no +1 buffer or wait for the close; the stop is 30 points below the
    entry and the target 45 points above. This asserts the reviewed revision-2
    fixture and its Lab source checks.
    """
    fixture = {
        "id": "6b828d493ecb",
        "revision": 2,
        "title": "Decision B · CE wick, trigger-level fill",
        "question": (
            "At 09:30 IST, high 105.60 crosses the CE trigger line 105.00, but "
            "the close is 104.00. For Decision B, should the Lab book Entry at "
            "105.00, and how does that change Risk and Target compared with a "
            "close fill?"
        ),
        "rule": "trigger",
        "side": "CE",
        "levels": [100.0],
        "settings": {},
        "bars": [
            {"time": "2026-11-16 09:15", "open": 99.0, "high": 100.0, "low": 98.0, "close": 99.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:20", "open": 99.5, "high": 104.0, "low": 99.0, "close": 103.5, "expected_ce": "breakout", "expected_pe": ""},
            {"time": "2026-11-16 09:25", "open": 103.5, "high": 104.0, "low": 101.0, "close": 101.5, "expected_ce": "armed", "expected_pe": ""},
            {"time": "2026-11-16 09:30", "open": 101.5, "high": 105.6, "low": 101.2, "close": 104.0, "expected_ce": "trigger", "expected_pe": ""},
        ],
    }
    case = lab.validate_case(fixture, case_id="6b828d493ecb", revision=2, origin="custom")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]]) for step in run["steps"][1:]] == [
        ("09:20", ["breakout"]),
        ("09:25", ["armed"]),
        ("09:30", ["trigger"]),
    ]
    assert [(signal["side"], signal["time"], signal["level"], signal["entry"], signal["stop"], signal["target"]) for signal in run["signals"]] == [
        ("CE", "09:30", 100.0, 104.0, 74.0, 149.0),
    ]
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("breakout", "cross", "2026-11-16 09:20"),
        ("pullback", "tolerance", "2026-11-16 09:25"),
        ("trigger", "wick", "2026-11-16 09:30"),
        ("trigger", "entry", "2026-11-16 09:30"),
        ("trigger", "stop", "2026-11-16 09:30"),
        ("trigger", "target", "2026-11-16 09:30"),
    ]


def test_decisions_b_pe_case_16_books_the_crossing_price_ticket(lab_store):
    """Case 16 (`b4ac290657d9`, revision 2): Decision B PE crossing-price fill.

    The reviewer enters when the next candle crosses below the 96.20 pullback
    low, with no -1 buffer or wait for the close; the stop is 30 points above
    the entry and the target 45 points below. This asserts the reviewed
    revision-2 fixture and its Lab source checks.
    """
    fixture = {
        "id": "b4ac290657d9",
        "revision": 2,
        "title": "Decision B · PE wick, trigger-level fill",
        "question": (
            "At 09:30 IST, low 94.60 crosses below the PE trigger line 95.20, "
            "but the close is 96.00. For Decision B, should the Lab book Entry "
            "at 95.20, and how does that change Risk and Target compared with a "
            "close fill?"
        ),
        "rule": "trigger",
        "side": "PE",
        "levels": [100.0],
        "settings": {},
        "bars": [
            {"time": "2026-11-16 09:15", "open": 101.0, "high": 102.0, "low": 100.0, "close": 100.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:20", "open": 100.5, "high": 101.0, "low": 96.0, "close": 96.5, "expected_ce": "", "expected_pe": "breakout"},
            {"time": "2026-11-16 09:25", "open": 96.5, "high": 99.0, "low": 96.2, "close": 98.5, "expected_ce": "", "expected_pe": "armed"},
            {"time": "2026-11-16 09:30", "open": 98.5, "high": 98.8, "low": 94.6, "close": 96.0, "expected_ce": "", "expected_pe": "trigger"},
        ],
    }
    case = lab.validate_case(fixture, case_id="b4ac290657d9", revision=2, origin="custom")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["pe"]]) for step in run["steps"][1:]] == [
        ("09:20", ["breakout"]),
        ("09:25", ["armed"]),
        ("09:30", ["trigger"]),
    ]
    assert [(signal["side"], signal["time"], signal["level"], signal["entry"], signal["stop"], signal["target"]) for signal in run["signals"]] == [
        ("PE", "09:30", 100.0, 96.2, 126.2, 51.2),
    ]
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("breakout", "cross", "2026-11-16 09:20"),
        ("pullback", "tolerance", "2026-11-16 09:25"),
        ("trigger", "wick", "2026-11-16 09:30"),
        ("trigger", "entry", "2026-11-16 09:30"),
        ("trigger", "stop", "2026-11-16 09:30"),
        ("trigger", "target", "2026-11-16 09:30"),
    ]


def test_edge_ce_wick_touch_case_does_not_break_out(lab_store):
    """Case 17 (`7d45d13a8b0d`, revision 1): a wick touch is not a breakout."""
    fixture = {
        "id": "7d45d13a8b0d",
        "revision": 1,
        "title": "Edge: CE wick touches breakout level",
        "question": (
            "At 09:20 the green candle's high touches 100.00, but it closes at "
            "99.80. Should an intrabar touch alone start a CE breakout? Breakout "
            "buffer is zero here."
        ),
        "rule": "breakout",
        "side": "CE",
        "levels": [100.0],
        "settings": {"brk_buf": 0.0},
        "bars": [
            {"time": "2026-11-16 09:15", "open": 99.0, "high": 100.0, "low": 98.0, "close": 99.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:20", "open": 99.5, "high": 100.0, "low": 99.4, "close": 99.8, "expected_ce": "", "expected_pe": ""},
        ],
    }
    case = lab.validate_case(fixture, case_id="7d45d13a8b0d", revision=1, origin="custom")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]]) for step in run["steps"]] == [
        ("09:15", []),
        ("09:20", []),
    ]
    assert run["signals"] == []
    assert run["actual_summary"] == "No call"
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("breakout", "direction", "2026-11-16 09:20"),
        ("breakout", "cross", "2026-11-16 09:20"),
    ]


def test_edge_ce_wick_cross_case_does_not_break_out(lab_store):
    """Case 18 (`e15e4f2c695a`, revision 1): wick crossing is not a breakout."""
    fixture = {
        "id": "e15e4f2c695a",
        "revision": 1,
        "title": "Edge: CE wick crosses breakout level, close stays below",
        "question": (
            "At 09:20 the green candle's high reaches 101.00 above level 100.00, "
            "but it closes at 99.80. Should the wick alone start a CE breakout? "
            "Breakout buffer is zero here."
        ),
        "rule": "breakout",
        "side": "CE",
        "levels": [100.0],
        "settings": {"brk_buf": 0.0},
        "bars": [
            {"time": "2026-11-16 09:15", "open": 99.0, "high": 100.0, "low": 98.0, "close": 99.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:20", "open": 99.5, "high": 101.0, "low": 99.4, "close": 99.8, "expected_ce": "", "expected_pe": ""},
        ],
    }
    case = lab.validate_case(fixture, case_id="e15e4f2c695a", revision=1, origin="custom")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]]) for step in run["steps"]] == [
        ("09:15", []),
        ("09:20", []),
    ]
    assert run["signals"] == []
    assert run["actual_summary"] == "No call"
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("breakout", "direction", "2026-11-16 09:20"),
        ("breakout", "cross", "2026-11-16 09:20"),
    ]


def test_edge_ce_buffered_threshold_case_breaks_out_with_zero_buffer(lab_store):
    """Case 19 (`1d72a4d759a6`, revision 1): default breakout buffer removed.

    The reviewed candle closes 3 points above level 100.00; with the new
    ``brk_buf = 0`` default the breakout event appears (with no call yet). The
    stored revision-1 suggestion still expects no event until the reviewer
    saves the new timeline, so this fixture uses the reviewed expectation.
    """
    fixture = {
        "id": "1d72a4d759a6",
        "revision": 1,
        "title": "Edge: CE close equals buffered breakout threshold",
        "question": (
            "At 09:20 the green candle closes exactly at 103.00, level 100.00 "
            "plus the default 3-point breakout buffer. Does equality count as a "
            "CE breakout?"
        ),
        "rule": "breakout",
        "side": "CE",
        "levels": [100.0],
        "settings": {},
        "bars": [
            {"time": "2026-11-16 09:15", "open": 99.0, "high": 100.0, "low": 98.0, "close": 99.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:20", "open": 99.5, "high": 103.0, "low": 99.4, "close": 103.0, "expected_ce": "breakout", "expected_pe": ""},
        ],
    }
    case = lab.validate_case(fixture, case_id="1d72a4d759a6", revision=1, origin="custom")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]]) for step in run["steps"]] == [
        ("09:15", []),
        ("09:20", ["breakout"]),
    ]
    assert run["signals"] == []
    assert run["actual_summary"] == "No call"
    assert run["suggestion_matches"] is True
    assert lab.catalog()["settings_defaults"]["brk_buf"] == 0.0
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("breakout", "direction", "2026-11-16 09:20"),
        ("breakout", "cross", "2026-11-16 09:20"),
    ]


def test_edge_pe_wick_touch_case_does_not_break_out(lab_store):
    """Case 20 (`b6990bcbb2c0`, revision 1): a wick touch is not a breakout."""
    fixture = {
        "id": "b6990bcbb2c0",
        "revision": 1,
        "title": "Edge: PE wick touches breakout level",
        "question": (
            "At 09:20 the red candle's low touches 100.00, but it closes at "
            "100.20. Should an intrabar touch alone start a PE breakout? Breakout "
            "buffer is zero here."
        ),
        "rule": "breakout",
        "side": "PE",
        "levels": [100.0],
        "settings": {"brk_buf": 0.0},
        "bars": [
            {"time": "2026-11-16 09:15", "open": 101.0, "high": 102.0, "low": 100.0, "close": 100.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:20", "open": 100.5, "high": 100.6, "low": 100.0, "close": 100.2, "expected_ce": "", "expected_pe": ""},
        ],
    }
    case = lab.validate_case(fixture, case_id="b6990bcbb2c0", revision=1, origin="custom")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["pe"]]) for step in run["steps"]] == [
        ("09:15", []),
        ("09:20", []),
    ]
    assert run["signals"] == []
    assert run["actual_summary"] == "No call"
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("breakout", "direction", "2026-11-16 09:20"),
        ("breakout", "cross", "2026-11-16 09:20"),
    ]


def test_edge_pe_wick_cross_case_does_not_break_out(lab_store):
    """Case 21 (`213d1743acb5`, revision 1): wick crossing is not a breakdown."""
    fixture = {
        "id": "213d1743acb5",
        "revision": 1,
        "title": "Edge: PE wick crosses breakout level, close stays above",
        "question": (
            "At 09:20 the red candle's low reaches 99.00 below level 100.00, but "
            "it closes at 100.20. Should the wick alone start a PE breakout? "
            "Breakout buffer is zero here."
        ),
        "rule": "breakout",
        "side": "PE",
        "levels": [100.0],
        "settings": {"brk_buf": 0.0},
        "bars": [
            {"time": "2026-11-16 09:15", "open": 101.0, "high": 102.0, "low": 100.0, "close": 100.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:20", "open": 100.5, "high": 100.6, "low": 99.0, "close": 100.2, "expected_ce": "", "expected_pe": ""},
        ],
    }
    case = lab.validate_case(fixture, case_id="213d1743acb5", revision=1, origin="custom")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["pe"]]) for step in run["steps"]] == [
        ("09:15", []),
        ("09:20", []),
    ]
    assert run["signals"] == []
    assert run["actual_summary"] == "No call"
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("breakout", "direction", "2026-11-16 09:20"),
        ("breakout", "cross", "2026-11-16 09:20"),
    ]


def test_edge_pe_buffered_threshold_case_breaks_out_with_zero_buffer(lab_store):
    """Case 22 (`eb2276445ab2`, revision 1): default breakout buffer removed (PE).

    The reviewed candle closes 3 points below level 100.00; with the new
    ``brk_buf = 0`` default the PE breakdown event appears (with no call yet).
    The stored revision-1 suggestion still expects no event until the reviewer
    saves the new timeline, so this fixture uses the reviewed expectation.
    """
    fixture = {
        "id": "eb2276445ab2",
        "revision": 1,
        "title": "Edge: PE close equals buffered breakout threshold",
        "question": (
            "At 09:20 the red candle closes exactly at 97.00, level 100.00 minus "
            "the default 3-point breakout buffer. Does equality count as a PE "
            "breakout?"
        ),
        "rule": "breakout",
        "side": "PE",
        "levels": [100.0],
        "settings": {},
        "bars": [
            {"time": "2026-11-16 09:15", "open": 101.0, "high": 102.0, "low": 100.0, "close": 100.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:20", "open": 100.5, "high": 100.6, "low": 97.0, "close": 97.0, "expected_ce": "", "expected_pe": "breakout"},
        ],
    }
    case = lab.validate_case(fixture, case_id="eb2276445ab2", revision=1, origin="custom")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["pe"]]) for step in run["steps"]] == [
        ("09:15", []),
        ("09:20", ["breakout"]),
    ]
    assert run["signals"] == []
    assert run["actual_summary"] == "No call"
    assert run["suggestion_matches"] is True
    assert lab.catalog()["settings_defaults"]["brk_buf"] == 0.0
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("breakout", "direction", "2026-11-16 09:20"),
        ("breakout", "cross", "2026-11-16 09:20"),
    ]


def test_edge_ce_retest_touch_case_arms_on_an_exact_level_touch(lab_store):
    """Case 23 (`0a25640921e6`, revision 1): legacy retest settings are inert."""
    fixture = {
        "id": "0a25640921e6",
        "revision": 1,
        "title": "Edge: CE pullback retest touches level",
        "question": (
            "With a retest required and zero retest distance, does the red "
            "pullback whose low touches level 100.00 arm CE?"
        ),
        "rule": "pullback",
        "side": "CE",
        "levels": [100.0],
        "settings": {"require_retest": True, "retest_dist": 0.0},
        "bars": [
            {"time": "2026-11-16 09:15", "open": 99.0, "high": 100.0, "low": 98.0, "close": 99.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:20", "open": 99.5, "high": 104.0, "low": 99.0, "close": 103.5, "expected_ce": "breakout", "expected_pe": ""},
            {"time": "2026-11-16 09:25", "open": 103.5, "high": 104.0, "low": 100.0, "close": 102.0, "expected_ce": "armed", "expected_pe": ""},
        ],
    }
    case = lab.validate_case(fixture, case_id="0a25640921e6", revision=1, origin="custom")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]]) for step in run["steps"]] == [
        ("09:15", []),
        ("09:20", ["breakout"]),
        ("09:25", ["armed"]),
    ]
    assert run["signals"] == []
    assert run["actual_summary"] == "No call"
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("breakout", "cross", "2026-11-16 09:20"),
        ("pullback", "tolerance", "2026-11-16 09:25"),
    ]


def test_edge_ce_trigger_late_case_triggers_on_the_next_cross(lab_store):
    """Case 24 (`3060d781efb1`, revision 1): a delayed cross still triggers."""
    fixture = {
        "id": "3060d781efb1",
        "revision": 1,
        "title": "Edge: CE trigger arrives one candle late",
        "question": (
            "The first candle after the pullback stays below its high of 104.00; "
            "the following candle crosses it. Should CE still trigger, or does "
            "your next-candle rule expire the setup?"
        ),
        "rule": "trigger",
        "side": "CE",
        "levels": [100.0],
        "settings": {"max_wait_trig": 0},
        "bars": [
            {"time": "2026-11-16 09:15", "open": 99.0, "high": 100.0, "low": 98.0, "close": 99.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:20", "open": 99.5, "high": 104.0, "low": 99.0, "close": 103.5, "expected_ce": "breakout", "expected_pe": ""},
            {"time": "2026-11-16 09:25", "open": 103.5, "high": 104.0, "low": 101.0, "close": 101.5, "expected_ce": "armed", "expected_pe": ""},
            {"time": "2026-11-16 09:30", "open": 101.5, "high": 103.9, "low": 101.0, "close": 102.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:35", "open": 102.5, "high": 104.5, "low": 102.0, "close": 104.2, "expected_ce": "trigger", "expected_pe": ""},
        ],
    }
    case = lab.validate_case(fixture, case_id="3060d781efb1", revision=1, origin="custom")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]]) for step in run["steps"]] == [
        ("09:15", []),
        ("09:20", ["breakout"]),
        ("09:25", ["armed"]),
        ("09:30", []),
        ("09:35", ["trigger"]),
    ]
    assert [(signal["side"], signal["time"], signal["level"], signal["entry"], signal["stop"], signal["target"]) for signal in run["signals"]] == [
        ("CE", "09:35", 100.0, 104.0, 74.0, 149.0),
    ]
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("breakout", "cross", "2026-11-16 09:20"),
        ("pullback", "tolerance", "2026-11-16 09:25"),
        ("trigger", "wick", "2026-11-16 09:35"),
        ("trigger", "entry", "2026-11-16 09:35"),
        ("trigger", "stop", "2026-11-16 09:35"),
        ("trigger", "target", "2026-11-16 09:35"),
    ]


def test_edge_pe_trigger_late_case_triggers_on_the_next_cross(lab_store):
    """Case 25 (`db5308a5423b`, revision 1): a delayed cross still triggers (PE)."""
    fixture = {
        "id": "db5308a5423b",
        "revision": 1,
        "title": "Edge: PE trigger arrives one candle late",
        "question": (
            "The first candle after the pullback stays above its low of 96.20; "
            "the following candle crosses it. Should PE still trigger, or does "
            "your next-candle rule expire the setup?"
        ),
        "rule": "trigger",
        "side": "PE",
        "levels": [100.0],
        "settings": {"max_wait_trig": 0},
        "bars": [
            {"time": "2026-11-16 09:15", "open": 101.0, "high": 102.0, "low": 100.0, "close": 100.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:20", "open": 100.5, "high": 101.0, "low": 96.0, "close": 96.5, "expected_ce": "", "expected_pe": "breakout"},
            {"time": "2026-11-16 09:25", "open": 96.5, "high": 99.0, "low": 96.2, "close": 98.5, "expected_ce": "", "expected_pe": "armed"},
            {"time": "2026-11-16 09:30", "open": 98.5, "high": 99.0, "low": 96.3, "close": 97.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:35", "open": 97.5, "high": 98.0, "low": 95.8, "close": 96.0, "expected_ce": "", "expected_pe": "trigger"},
        ],
    }
    case = lab.validate_case(fixture, case_id="db5308a5423b", revision=1, origin="custom")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["pe"]]) for step in run["steps"]] == [
        ("09:15", []),
        ("09:20", ["breakout"]),
        ("09:25", ["armed"]),
        ("09:30", []),
        ("09:35", ["trigger"]),
    ]
    assert [(signal["side"], signal["time"], signal["level"], signal["entry"], signal["stop"], signal["target"]) for signal in run["signals"]] == [
        ("PE", "09:35", 100.0, 96.2, 126.2, 51.2),
    ]
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("breakout", "cross", "2026-11-16 09:20"),
        ("pullback", "tolerance", "2026-11-16 09:25"),
        ("trigger", "wick", "2026-11-16 09:35"),
        ("trigger", "entry", "2026-11-16 09:35"),
        ("trigger", "stop", "2026-11-16 09:35"),
        ("trigger", "target", "2026-11-16 09:35"),
    ]


def test_edge_pe_trigger_touch_case_does_not_trigger(lab_store):
    """Case 26 (`0c4ed35e0d82`, revision 1): an exact touch is not a trigger."""
    fixture = {
        "id": "0c4ed35e0d82",
        "revision": 1,
        "title": "Edge: PE trigger wick equals pullback low",
        "question": (
            "On the candle after a PE pullback, the low only touches its 96.20 "
            "trigger line. Does equality count as a trigger, or must the wick "
            "move below it?"
        ),
        "rule": "trigger",
        "side": "PE",
        "levels": [100.0],
        "settings": {},
        "bars": [
            {"time": "2026-11-16 09:15", "open": 101.0, "high": 102.0, "low": 100.0, "close": 100.5, "expected_ce": "", "expected_pe": ""},
            {"time": "2026-11-16 09:20", "open": 100.5, "high": 101.0, "low": 96.0, "close": 96.5, "expected_ce": "", "expected_pe": "breakout"},
            {"time": "2026-11-16 09:25", "open": 96.5, "high": 99.0, "low": 96.2, "close": 98.5, "expected_ce": "", "expected_pe": "armed"},
            {"time": "2026-11-16 09:30", "open": 98.5, "high": 98.8, "low": 96.2, "close": 96.3, "expected_ce": "", "expected_pe": ""},
        ],
    }
    case = lab.validate_case(fixture, case_id="0c4ed35e0d82", revision=1, origin="custom")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["pe"]]) for step in run["steps"]] == [
        ("09:15", []),
        ("09:20", ["breakout"]),
        ("09:25", ["armed"]),
        ("09:30", []),
    ]
    assert run["signals"] == []
    assert run["actual_summary"] == "No call"
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("breakout", "cross", "2026-11-16 09:20"),
        ("pullback", "tolerance", "2026-11-16 09:25"),
        ("trigger", "wick", "2026-11-16 09:30"),
        ("trigger", "entry", "2026-11-16 09:30"),
        ("trigger", "stop", "2026-11-16 09:30"),
        ("trigger", "target", "2026-11-16 09:30"),
    ]


def test_pe_reclaim_case_timeline_invalidates_on_the_close(lab_store):
    """Case 5 (pe_reclaim) rev 1, revised 2026-12-11: close above 100 invalidates.

    The reviewer replaced the old 50-point reclaim-tolerance verdict: the
    09:25 close back above the broken level cancels the PE idea, and 09:30 is
    a fresh breakdown. No call is made.
    """
    case = lab.STARTER_BY_ID["pe_reclaim"]
    assert "close" in case["question"]
    run = lab.run_case("pe_reclaim")["run"]
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["pe"]]) for step in run["steps"][1:]] == [
        ("09:20", ["breakout"]),
        ("09:25", ["invalidated"]),
        ("09:30", ["breakout"]),
    ]
    assert run["signals"] == []
    assert run["actual_summary"] == "No call"
    assert run["suggestion_matches"] is True
    defaults = lab.catalog()["settings_defaults"]
    assert "pb_tol" not in defaults and "pre_arm_inval_buf" not in defaults
    assert [(check["rule"], check["key"], check["candle_time"]) for check in run["code_checks"]] == [
        ("breakout", "cross", "2026-11-16 09:20"),
        ("pullback", "tolerance", "2026-11-16 09:25"),
        ("invalidation", "before_arm", "2026-11-16 09:25"),
    ]


def test_ce_retest_case_arms_a_shallow_pullback_without_a_retest(lab_store):
    """Case 6 (ce_retest) rev 1: the reviewed shallow pullback arms CE.

    The reviewer confirmed a tight 1-point retest is not required, so the red
    pullback whose low is 102 against level 100 arms. The fixture has no later
    trigger candle, so the reviewed signal outcome is still no call.
    """
    run = lab.run_case("ce_retest")["run"]
    assert run["case_revision"] == 1
    assert run["case_snapshot"]["settings"] == {"require_retest": True, "retest_dist": 1.0}
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]]) for step in run["steps"][1:]] == [
        ("09:20", ["breakout"]),
        ("09:25", ["armed"]),
    ]
    assert run["signals"] == []
    assert run["actual_summary"] == "No call"
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"]) for check in run["code_checks"]] == [
        ("breakout", "cross"), ("pullback", "tolerance"),
    ]
    defaults = lab.catalog()["settings_defaults"]
    assert "require_retest" not in defaults and "retest_dist" not in defaults


def test_saving_case_preserves_hidden_legacy_settings_without_a_revision_bump(lab_store):
    """Case 6 repair: the editor no longer renders require_retest/retest_dist.

    When a browser round-trips the older case, it omits those no-op settings.
    The save must keep them and stay revision 1, otherwise it orphans the saved
    verdict and baseline run that belong to revision 1.
    """
    starter = copy.deepcopy(lab.STARTER_BY_ID["ce_retest"])
    same = lab.save_case({**starter, "settings": {}})
    assert same["unchanged"] is True
    assert same["case"]["revision"] == 1
    assert same["case"]["settings"] == {"require_retest": True, "retest_dist": 1.0}

    edited = {**starter, "title": "CE: shallow retest still arms", "settings": {}}
    saved = lab.save_case(edited)["case"]
    assert saved["revision"] == 2
    assert saved["settings"] == {"require_retest": True, "retest_dist": 1.0}


def test_saving_case_keeps_an_explicit_setting_equal_to_the_current_default(lab_store):
    """Cases 17/18 repair: an explicit value equal to today's default is kept.

    The breakout buffer default changed to 0.0, so edge cases that explicitly
    stored ``brk_buf: 0.0`` looked like they had no override. Dropping it on the
    next save bumped the revision and hid the revision-1 verdict.
    """
    default = lab.Nifty3PConfig().brk_buf
    custom = copy.deepcopy(lab.STARTER_BY_ID["ce_clean"])
    custom["id"] = ""
    custom["revision"] = 0
    custom["title"] = "Explicit default breakout buffer"
    custom["settings"] = {"brk_buf": default}
    first = lab.save_case(custom)["case"]
    assert first["revision"] == 1
    assert first["settings"] == {"brk_buf": default}

    fields = ("id", "revision", "title", "question", "rule", "side", "levels", "settings", "bars")
    payload = {key: first[key] for key in fields}
    payload["settings"] = {}  # what the editor sends when the value equals the default
    second = lab.save_case(payload)
    assert second["unchanged"] is True
    assert second["case"]["revision"] == 1
    assert second["case"]["settings"] == {"brk_buf": default}


def test_save_case_rejects_a_stale_page_hash(lab_store, monkeypatch):
    """Case 9 repair: a tab loaded before a starter edit must not overwrite it.

    Starter content changes without a revision bump, so the revision check alone
    cannot tell a stale tab from a current one. The catalog hash closes that gap.
    """
    starter = copy.deepcopy(lab.STARTER_BY_ID["ce_clean"])
    loaded_hash = lab._case_content_hash(starter)
    changed = copy.deepcopy(starter)
    changed["question"] = "Updated starter wording that the old tab never loaded."
    monkeypatch.setitem(lab.STARTER_BY_ID, "ce_clean", changed)

    with pytest.raises(lab.LabError, match="out of date"):
        lab.save_case({**starter, "base_hash": loaded_hash})
    saved = lab.save_case({**changed, "base_hash": lab._case_content_hash(changed)})
    assert saved["unchanged"] is True
    assert saved["case"]["revision"] == 1


def test_ce_rearm_case_trails_the_trigger_line_to_the_lower_high(lab_store):
    """Case 7 (ce_rearm) rev 1: accepted re-arm behavior (verdict correct)."""
    run = lab.run_case("ce_rearm")["run"]
    assert run["case_revision"] == 1
    assert run["case_snapshot"]["settings"] == {}
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]], step["state"]["ce_pb_high"]) for step in run["steps"]] == [
        ("09:15", [], None),
        ("09:20", ["breakout"], None),
        ("09:25", ["armed"], 104.0),
        ("09:30", ["armed"], 102.5),
        ("09:35", ["trigger"], None),
    ]
    assert run["suggestion_matches"] is True
    assert [(signal["side"], signal["time"], signal["entry"], signal["stop"], signal["target"]) for signal in run["signals"]] == [
        ("CE", "09:35", 102.5, 72.5, 147.5),
    ]
    assert [(check["key"], check["candle_time"]) for check in run["code_checks"] if check["key"] == "rearm"] == [
        ("rearm", "2026-11-16 09:30"),
    ]


def test_ce_expiry_case_expires_after_the_pullback_wait(lab_store):
    """Case 8 (ce_expiry) rev 1: accepted expiry after the configured wait."""
    run = lab.run_case("ce_expiry")["run"]
    assert run["case_revision"] == 1
    assert run["case_snapshot"]["settings"] == {"max_wait_pb": 1}
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]], step["state"]["ce"]) for step in run["steps"]] == [
        ("09:15", [], 0),
        ("09:20", ["breakout"], 1),
        ("09:25", [], 1),
        ("09:30", ["expired"], 0),
    ]
    assert run["signals"] == []
    assert run["actual_summary"] == "No call"
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in run["code_checks"]] == [
        ("breakout", "cross", "2026-11-16 09:20"),
        ("invalidation", "wait_pullback", "2026-11-16 09:30"),
    ]


def test_ce_invalidated_case_invalidates_at_the_close(lab_store):
    """Case 9 (ce_invalidated) rev 1: a close through the level invalidates."""
    run = lab.run_case("ce_invalidated")["run"]
    assert run["case_revision"] == 1
    assert run["case_snapshot"]["settings"] == {}
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]], step["state"]["ce"]) for step in run["steps"]] == [
        ("09:15", [], 0),
        ("09:20", ["breakout"], 1),
        ("09:25", ["invalidated"], 0),
    ]
    assert run["signals"] == []
    assert run["actual_summary"] == "No call"
    assert run["suggestion_matches"] is True
    defaults = lab.catalog()["settings_defaults"]
    assert "pb_tol" not in defaults and "pre_arm_inval_buf" not in defaults
    assert [(check["rule"], check["key"], check["candle_time"]) for check in run["code_checks"]] == [
        ("breakout", "cross", "2026-11-16 09:20"),
        ("invalidation", "before_arm", "2026-11-16 09:25"),
    ]


def test_ce_exact_buffer_case_triggers_above_the_pullback_high(lab_store):
    """Case 10 (ce_exact_buffer) rev 1: no +1 buffer; a break above 104 fires."""
    run = lab.run_case("ce_exact_buffer")["run"]
    assert run["case_revision"] == 1
    assert run["case_snapshot"]["settings"] == {}
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]], step["state"]["ce"]) for step in run["steps"]] == [
        ("09:15", [], 0),
        ("09:20", ["breakout"], 1),
        ("09:25", ["armed"], 2),
        ("09:30", ["trigger"], 0),
    ]
    assert [(signal["side"], signal["time"], signal["entry"], signal["stop"], signal["target"]) for signal in run["signals"]] == [
        ("CE", "09:30", 104.0, 74.0, 149.0),
    ]
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in run["code_checks"]] == [
        ("breakout", "cross", "2026-11-16 09:20"),
        ("pullback", "tolerance", "2026-11-16 09:25"),
        ("trigger", "wick", "2026-11-16 09:30"),
        ("trigger", "entry", "2026-11-16 09:30"),
        ("trigger", "stop", "2026-11-16 09:30"),
        ("trigger", "target", "2026-11-16 09:30"),
    ]


def test_ce_outside_session_case_triggers_inside_the_extended_window(lab_store):
    """Case 11 (ce_outside_session) rev 1: the session now ends at 15:15 IST."""
    run = lab.run_case("ce_outside_session")["run"]
    assert run["case_revision"] == 1
    assert run["case_snapshot"]["settings"] == {}
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]], step["state"]["ce"]) for step in run["steps"]] == [
        ("14:50", [], 0),
        ("14:55", ["breakout"], 1),
        ("15:00", ["armed"], 2),
        ("15:05", ["trigger"], 0),
    ]
    assert [(signal["side"], signal["time"], signal["entry"], signal["stop"], signal["target"]) for signal in run["signals"]] == [
        ("CE", "15:05", 104.0, 74.0, 149.0),
    ]
    assert run["suggestion_matches"] is True
    assert lab.catalog()["settings_defaults"]["trade_session"] == "0920-1515"
    assert [(check["rule"], check["key"], check["candle_time"]) for check in run["code_checks"]] == [
        ("trigger", "entry", "2026-11-16 15:05"),
        ("session", "window", "2026-11-16 15:05"),
        ("trigger", "session", "2026-11-16 15:05"),
    ]


def test_ce_two_levels_case_selects_the_highest_level(lab_store):
    """Case 12 (ce_two_levels) rev 1: accepted highest-level selection."""
    run = lab.run_case("ce_two_levels")["run"]
    assert run["case_revision"] == 1
    assert run["case_snapshot"]["settings"] == {}
    assert run["case_snapshot"]["levels"] == [100.0, 105.0]
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]], step["state"]["ce_level"]) for step in run["steps"]] == [
        ("09:15", [], None),
        ("09:20", ["breakout"], 105.0),
        ("09:25", ["armed"], 105.0),
        ("09:30", ["trigger"], None),
    ]
    assert [(signal["side"], signal["time"], signal["level"], signal["entry"], signal["stop"], signal["target"]) for signal in run["signals"]] == [
        ("CE", "09:30", 105.0, 109.5, 79.5, 154.5),
    ]
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in run["code_checks"]] == [
        ("breakout", "cross", "2026-11-16 09:20"),
        ("multi_level", "select", "2026-11-16 09:20"),
    ]


def test_ce_cooldown_case_keeps_the_five_bar_level_cooldown(lab_store):
    """Case 13 (ce_cooldown) rev 1: accepted 5-bar per-level cooldown."""
    run = lab.run_case("ce_cooldown")["run"]
    assert run["case_revision"] == 1
    assert run["case_snapshot"]["settings"] == {}
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["ce"]], step["state"]["ce"]) for step in run["steps"]] == [
        ("09:15", [], 0),
        ("09:20", ["breakout"], 1),
        ("09:25", ["armed"], 2),
        ("09:30", ["trigger"], 0),
        ("09:35", [], 0),
        ("09:40", [], 0),
    ]
    assert [(signal["side"], signal["time"], signal["level"], signal["entry"], signal["stop"], signal["target"]) for signal in run["signals"]] == [
        ("CE", "09:30", 100.0, 104.0, 74.0, 149.0),
    ]
    assert run["suggestion_matches"] is True
    assert "5-bar cooldown" in run["steps"][-1]["explain"]["ce"]["text"]
    assert lab.catalog()["settings_defaults"]["cooldown_bars"] == 5
    assert [(check["rule"], check["key"], check["candle_time"]) for check in run["code_checks"]] == [
        ("trigger", "entry", "2026-11-16 09:30"),
        ("cooldown", "mark", "2026-11-16 09:30"),
        ("cooldown", "eligible", "2026-11-16 09:40"),
        ("cooldown", "scan", "2026-11-16 09:40"),
    ]


def test_pe_other_level_cooldown_case_revision_1_shows_the_close_rule(lab_store):
    """Case 14 (pe_other_level_cooldown) rev 1: restored reviewed fixture.

    The 09:55 pullback closes 25,653.30, back above the broken 25,646.00 level,
    so under the case #5 close rule the second setup invalidates instead of
    arming: revision 1 makes only the 09:35 call. Revision 2 rebuilds the 09:55
    close to 25,640.00 and restores the accepted two-call cooldown timeline.
    """
    run = lab.run_case("pe_other_level_cooldown")["run"]
    assert run["case_revision"] == 1
    assert run["case_snapshot"]["settings"] == {}
    assert run["case_snapshot"]["levels"] == [25646.0, 25776.55]
    assert run["case_snapshot"]["bars"][8]["close"] == 25653.30
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["pe"]]) for step in run["steps"][1:]] == [
        ("09:20", ["breakout"]),
        ("09:25", ["armed"]),
        ("09:30", []),
        ("09:35", ["trigger"]),
        ("09:40", []),
        ("09:45", []),
        ("09:50", ["breakout"]),
        ("09:55", ["invalidated"]),
        ("10:00", ["breakout"]),
    ]
    assert [(signal["side"], signal["time"], signal["level"], signal["entry"], signal["stop"], signal["target"]) for signal in run["signals"]] == [
        ("PE", "09:35", 25776.55, 25726.5, 25756.5, 25681.5),
    ]
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in run["code_checks"]] == [
        ("trigger", "entry", "2026-12-03 09:35"),
        ("cooldown", "mark", "2026-12-03 09:35"),
        ("cooldown", "eligible", "2026-12-03 10:00"),
        ("cooldown", "scan", "2026-12-03 10:00"),
    ]


def test_pe_other_level_cooldown_case_revision_2_restores_both_calls(lab_store):
    """Case 14 (pe_other_level_cooldown) rev 2: rebuilt 09:55 close 25,640.00.

    The reviewed revision-2 fixture keeps the 09:55 high 25,661.30 but closes at
    25,640.00, below the broken 25,646.00 level, so the second PE setup arms at
    09:55 and triggers at 10:00 while the 25,776.55 level is still cooling. The
    accepted timeline has both per-level cooldown calls.
    """
    rows = [
        (25779.85, 25820.00, 25754.65, 25776.55),
        (25778.75, 25791.95, 25723.10, 25727.05),
        (25729.65, 25764.95, 25726.50, 25764.40),
        (25766.65, 25785.10, 25751.60, 25753.90),
        (25756.00, 25760.45, 25711.95, 25717.40),
        (25720.05, 25726.85, 25676.65, 25687.75),
        (25690.70, 25706.40, 25646.20, 25655.15),
        (25656.15, 25656.20, 25622.25, 25624.15),
        (25627.15, 25661.30, 25622.20, 25640.00),
        (25654.75, 25654.75, 25606.85, 25611.20),
    ]
    expected_pe = {1: "breakout", 2: "armed", 4: "trigger", 7: "breakout", 8: "armed", 9: "trigger"}
    fixture = {
        "id": "pe_other_level_cooldown",
        "revision": 2,
        "title": "PE: other level stays eligible",
        "question": (
            "After the 25,776.55 PE call at 09:35, should a new breakdown of "
            "25,646 at 09:50 still open a separate PE setup while the first "
            "level is cooling?"
        ),
        "rule": "cooldown",
        "side": "PE",
        "levels": [25646.0, 25776.55],
        "settings": {},
        "bars": [
            {
                "time": (datetime(2026, 12, 3, 9, 15) + timedelta(minutes=5 * index)).strftime("%Y-%m-%d %H:%M"),
                "open": o, "high": h, "low": l, "close": c,
                "expected_ce": "",
                "expected_pe": expected_pe.get(index, ""),
            }
            for index, (o, h, l, c) in enumerate(rows)
        ],
    }
    case = lab.validate_case(fixture, case_id="pe_other_level_cooldown", revision=2, origin="starter")
    run = lab._execute(case)
    assert [(step["bar"]["time"][-5:], [event["kind"] for event in step["events"]["pe"]]) for step in run["steps"][1:]] == [
        ("09:20", ["breakout"]),
        ("09:25", ["armed"]),
        ("09:30", []),
        ("09:35", ["trigger"]),
        ("09:40", []),
        ("09:45", []),
        ("09:50", ["breakout"]),
        ("09:55", ["armed"]),
        ("10:00", ["trigger"]),
    ]
    assert [(signal["side"], signal["time"], signal["level"], signal["entry"], signal["stop"], signal["target"]) for signal in run["signals"]] == [
        ("PE", "09:35", 25776.55, 25726.5, 25756.5, 25681.5),
        ("PE", "10:00", 25646.0, 25622.2, 25652.2, 25577.2),
    ]
    assert run["suggestion_matches"] is True
    assert [(check["rule"], check["key"], check["candle_time"]) for check in lab._case_code_checks(case, lab.source_view())] == [
        ("trigger", "entry", "2026-12-03 09:35"),
        ("cooldown", "mark", "2026-12-03 09:35"),
        ("cooldown", "eligible", "2026-12-03 09:50"),
        ("cooldown", "scan", "2026-12-03 09:50"),
    ]


def test_case_numbers_follow_catalog_order_across_revisions(lab_store):
    cases = lab.catalog()["cases"]
    edited = copy.deepcopy(cases[0])
    edited["title"] = "Updated CE breakout"
    assert lab.save_case(edited)["case"]["case_number"] == 1

    new_case = copy.deepcopy(cases[0])
    new_case.pop("id")
    new_case["title"] = "Additional CE case"
    created = lab.save_case(new_case)["case"]
    assert created["case_number"] == len(cases) + 1
    ordered = lab.catalog()["cases"]
    assert [case["case_number"] for case in ordered] == list(range(1, len(ordered) + 1))
    assert ordered[0]["revision"] == 2
    assert ordered[0]["case_number"] == 1
    assert ordered[-1]["id"] == created["id"]


def test_case_revision_preserves_run_and_review_history(lab_store):
    first = lab.run_case("ce_clean")["run"]
    assert first["signals"][0]["side"] == "CE"
    assert "trigger line" in first["steps"][3]["explain"]["ce"]["measured"]
    approved = lab.review_run(first["id"], {"verdict": "correct", "notes": "Matches my chart reading."})["review"]
    assert "Reproducible case data" in approved["change_request"]
    case = copy.deepcopy(lab.catalog()["cases"][0])
    case["title"] = "CE setup with my note"
    saved = lab.save_case(case)["case"]
    assert saved["revision"] == 2
    assert saved["last_review"] is None
    assert saved["history"][0]["verdict"] == "correct"
    assert lab.get_run(first["id"])["run"]["case_snapshot"]["revision"] == 1
    with pytest.raises(lab.LabError, match="another tab"):
        lab.save_case(case)


def test_disagreement_requires_a_desired_rule_and_cannot_be_approved_as_matching(lab_store):
    case = copy.deepcopy(lab.STARTER_BY_ID["ce_clean"])
    case["bars"][3]["expected_ce"] = ""
    saved = lab.save_case(case)["case"]
    run = lab.run_case(saved["id"])["run"]
    assert not run["suggestion_matches"]
    with pytest.raises(lab.LabError, match="Edit the expected events"):
        lab.review_run(run["id"], {"verdict": "correct", "notes": ""})
    with pytest.raises(lab.LabError, match="desired behavior"):
        lab.review_run(run["id"], {"verdict": "change_requested", "notes": "Wrong trigger"})
    review = lab.review_run(run["id"], {"verdict": "change_requested", "notes": "This is a false call.", "desired": "Do not trigger on this candle."})["review"]
    assert "Do not trigger on this candle" in review["change_request"]
    assert "Code checks (run snapshot):" in review["change_request"]
    assert "nifty_three_phase.py:" in review["change_request"]
    assert '"expected_signals": []' in review["change_request"]


def test_simple_review_keeps_the_existing_verdict_codes_and_one_view(lab_store):
    wrong_run = lab.run_case("ce_wick")["run"]
    with pytest.raises(lab.LabError, match="My view"):
        lab.review_run(wrong_run["id"], {"verdict": "change_requested", "view": ""})
    wrong = lab.review_run(wrong_run["id"], {"verdict": "change_requested", "view": "The wick break should trigger."})["review"]
    assert wrong["verdict"] == "change_requested"
    assert wrong["view"] == "The wick break should trigger."
    assert wrong["notes"] == wrong["desired"] == wrong["view"]
    assert "The wick break should trigger." in wrong["change_request"]
    assert lab.get_run(wrong_run["id"])["review"]["view"] == wrong["view"]

    correct_run = lab.run_case("ce_clean")["run"]
    correct = lab.review_run(correct_run["id"], {"verdict": "correct", "view": "The close confirms the entry."})["review"]
    assert correct["desired"] == ""
    assert correct["view"] == "The close confirms the entry."

    evidence_run = lab.run_case("pe_clean")["run"]
    evidence = lab.review_run(evidence_run["id"], {"verdict": "needs_evidence", "view": "Compare another live session."})["review"]
    assert evidence["verdict"] == "needs_evidence"
    assert evidence["view"] == "Compare another live session."


def test_old_two_field_reviews_appear_as_one_view_without_rewriting_state(lab_store):
    run = lab.run_case("ce_wick")["run"]
    lab.review_run(run["id"], {"verdict": "change_requested", "notes": "The alert was late.", "desired": "Trigger on the wick break."})
    stored = lab._load()
    stored["reviews"][-1].pop("view")
    lab._write(stored)

    case = next(case for case in lab.catalog()["cases"] if case["id"] == "ce_wick")
    assert case["last_review"]["view"] == "The alert was late.\n\nWhat should happen: Trigger on the wick break."
    assert lab.get_run(run["id"])["review"]["view"] == case["last_review"]["view"]
    assert "view" not in lab._load()["reviews"][-1]

    rerun = lab.run_case("ce_wick")["run"]
    case = next(case for case in lab.catalog()["cases"] if case["id"] == "ce_wick")
    assert case["last_run"]["id"] == rerun["id"]
    assert case["last_review"]["run_id"] == run["id"]
    assert "Trigger on the wick break." in case["last_review"]["view"]

    stored = lab._load()
    stored["reviews"][-1]["notes"] = ""
    lab._write(stored)
    case = next(case for case in lab.catalog()["cases"] if case["id"] == "ce_wick")
    assert case["last_review"]["view"] == "Trigger on the wick break."


def test_export_has_case_log_and_bar_events(lab_store):
    run = lab.run_case("pe_clean")["run"]
    lab.review_run(run["id"], {"verdict": "correct", "notes": "PE is right."})
    book = load_workbook(io.BytesIO(lab.export_workbook()), read_only=True)
    assert book.sheetnames == ["Case Log", "Code Checks", "Bar Events", "Run History", "Decisions", "Telegram Tests", "Source Files", "Fix History", "Reviewed Expectations", "Coverage Summary"]
    rows = list(book["Case Log"].values)
    pe = next(row for row in rows[1:] if row[0] == "pe_clean")
    assert pe[9] == "PE trigger at 09:30"
    assert pe[11] == "correct"
    assert "PE L" in pe[17]
    assert pe[18] == "run snapshot"
    assert rows[0][20:22] == ("My view", "Case #")
    assert pe[21] == 2
    assert pe[22] == "Reviewed correct"
    assert pe[24] == run["id"]
    assert "nifty_three_phase.py=" in pe[26]
    checks = [row for row in list(book["Code Checks"].values)[1:] if row[0] == "pe_clean"]
    assert {(row[5], row[4]) for row in checks} == {("breakout", "2026-11-16 09:20"), ("pullback", "2026-11-16 09:25"), ("trigger", "2026-11-16 09:30")}
    assert all(isinstance(row[6], int) and row[8] in lab.source_view()["lines"][row[6] - 1] for row in checks)
    assert all(row[2] == run["id"] and row[10] == "run snapshot" and row[11] == run["code_fingerprint"] for row in checks)
    events = list(book["Bar Events"].values)
    assert any(row[0] == run["id"] and row[11] == "trigger" and row[12] == "trigger" for row in events[1:])
    assert any(row[1] == run["id"] and row[5] == "correct" and row[7] == "PE is right." for row in list(book["Decisions"].values)[1:])
    assert list(book["Decisions"].values)[0][-2:] == ("Legacy review", "Case #")
    for sheet in book.sheetnames:
        if sheet not in {"Case Log", "Coverage Summary"}:
            assert list(book[sheet].values)[0][-1] == "Case #", sheet
    source_rows = [row for row in list(book["Source Files"].values)[1:] if row[1] == "pe_clean"]
    assert {row[3] for row in source_rows} == {"nifty_three_phase.py", "services/nifty_notifier.py"}
    assert all(row[8] is True for row in source_rows)
    assert all(row[-1] == 2 for sheet, column in (("Code Checks", 0), ("Bar Events", 1), ("Run History", 1), ("Decisions", 2), ("Fix History", 1)) for row in list(book[sheet].values)[1:] if row[column] == "pe_clean")


def test_review_log_maps_case_candles_to_source_lines(lab_store):
    source = lab.source_view()
    cases = {case["id"]: case for case in lab.catalog()["cases"]}
    for case in cases.values():
        assert case["code_checks"]
        assert case["code_checks_origin"] == "current"
        assert case["code_checks_fingerprint"] == source["code_fingerprint"]
        times = {bar["time"] for bar in case["bars"]}
        for check in case["code_checks"]:
            assert check["candle_time"] in times
            assert check["source"] == source["lines"][check["line"] - 1].strip()
    wick = [(check["key"], check["candle_time"]) for check in cases["ce_wick"]["code_checks"] if check["rule"] == "trigger"]
    assert wick == [
        ("wick", "2026-11-16 09:30"),
        ("entry", "2026-11-16 09:30"),
        ("stop", "2026-11-16 09:30"),
        ("target", "2026-11-16 09:30"),
    ]
    rearm = next(check for check in cases["ce_rearm"]["code_checks"] if check["key"] == "rearm")
    assert rearm["candle_time"] == "2026-11-16 09:30"
    assert "ce_pb_high" in rearm["source"]
    other_level = cases["pe_other_level_cooldown"]
    assert [(check["key"], check["candle_time"]) for check in other_level["code_checks"] if check["rule"] == "cooldown"] == [
        ("mark", "2026-12-03 09:35"), ("eligible", "2026-12-03 10:00"), ("scan", "2026-12-03 10:00")
    ]


def test_rerun_history_keeps_each_code_line_snapshot(lab_store):
    first = lab.run_case("ce_clean")["run"]
    second = lab.run_case("ce_clean")["run"]
    case = next(item for item in lab.catalog()["cases"] if item["id"] == "ce_clean")
    assert [item["id"] for item in case["history"]] == [first["id"], second["id"]]
    assert all(item["code_checks"] == first["code_checks"] for item in case["history"])
    book = load_workbook(io.BytesIO(lab.export_workbook()), read_only=True)
    exported_ids = {row[2] for row in list(book["Code Checks"].values)[1:] if row[0] == "ce_clean"}
    assert exported_ids == {first["id"], second["id"]}


def test_older_run_without_captured_lines_is_labeled_current_source(lab_store):
    run = lab.run_case("ce_clean")["run"]
    data = lab._load()
    data["runs"][0].pop("code_checks")
    data["runs"][0].pop("code_checks_fingerprint")
    lab._write(data)
    case = next(item for item in lab.catalog()["cases"] if item["id"] == "ce_clean")
    assert case["last_run"]["id"] == run["id"]
    assert case["code_checks_origin"] == "current"
    assert case["history"][0]["code_checks"] == []
    book = load_workbook(io.BytesIO(lab.export_workbook()), read_only=True)
    check = next(row for row in list(book["Code Checks"].values)[1:] if row[0] == "ce_clean")
    assert check[10] == "current source"


def test_test_alert_uses_real_formatter_and_does_not_touch_live_dedupe(lab_store, tmp_path, monkeypatch):
    from services import nifty_notifier

    live_state = tmp_path / "live_notifier_state.json"
    monkeypatch.setattr(nifty_notifier, "STATE_FILE", live_state)
    sent = []
    monkeypatch.setattr(lab.telegram, "send_message", lambda text, kind: sent.append((text, kind)) or {"ok": True, "message_id": 731})
    run = lab.run_case("ce_clean")["run"]
    outcome = lab.send_test(run["id"], 0)
    assert outcome["delivery"]["message_id"] == 731
    assert sent[0][1] == "lab"
    assert "TEST — simulated setup" in sent[0][0]
    assert "NIFTY CE · TRIGGER" in sent[0][0]
    assert "Stop" in sent[0][0] and "Target" in sent[0][0]
    assert not live_state.exists()
    assert lab.get_run(run["id"])["deliveries"][0]["ok"] is True


def test_paced_replay_uses_separate_test_switches_and_bar_close_tickets(client, lab_store, isolated_state, monkeypatch):
    sent = []
    monkeypatch.setattr(lab.telegram, "send_message", lambda text, kind: sent.append((text, kind)) or {"ok": True, "message_id": 800 + len(sent), "error": None})
    run = client.post("/api/phase2-lab/run", json={"case_id": "ce_clean"}).get_json()["run"]
    replay_id = "abcdef0123456789"
    armed = {"run_id": run["id"], "bar_index": 2, "side": "CE", "kind": "armed", "playback_id": replay_id}
    trigger = {**armed, "bar_index": 3, "kind": "trigger"}

    flags = client.get("/api/phase2-lab/replay-settings").get_json()
    assert flags["armed"] is False and flags["trigger"] is False
    assert client.post("/api/phase2-lab/replay-alert", json=armed).get_json()["skipped"] is True
    assert not sent

    saved = client.post("/api/telegram/config", json={"nifty_lab_armed_test_enabled": True}).get_json()["config"]["settings"]
    assert saved["nifty_lab_armed_test_enabled"] is True
    assert saved["nifty_lab_trigger_test_enabled"] is False
    armed_result = client.post("/api/phase2-lab/replay-alert", json=armed).get_json()
    assert armed_result["delivery"]["message_id"] == 801
    assert "TEST — PHASE 2 LAB · ARMED" in sent[0][0]
    assert "NIFTY CE · ARMED" in sent[0][0]
    assert "Trigger" in sent[0][0] and "104.00" in sent[0][0]
    assert "09:30 IST" in sent[0][0]
    assert "OI bypassed" in sent[0][0]
    assert sent[0][1] == "lab_armed"
    assert client.post("/api/phase2-lab/replay-alert", json=trigger).get_json()["skipped"] is True
    assert len(sent) == 1

    client.post("/api/telegram/config", json={"nifty_lab_trigger_test_enabled": True})
    trigger_result = client.post("/api/phase2-lab/replay-alert", json=trigger).get_json()
    assert trigger_result["delivery"]["message_id"] == 802
    assert "TEST — PHASE 2 LAB · TRIGGER" in sent[1][0]
    assert "NIFTY CE · TRIGGER" in sent[1][0]
    assert "09:35 IST" in sent[1][0]
    assert "Stop" in sent[1][0] and "Target" in sent[1][0]
    assert sent[1][1] == "lab_trigger"
    repeated = client.post("/api/phase2-lab/replay-alert", json=trigger).get_json()
    assert repeated["duplicate"] is True and len(sent) == 2
    assert client.post("/api/phase2-lab/replay-alert", json={**armed, "bar_index": 1}).status_code == 400
    assert not (isolated_state["SETTINGS_FILE"].parent / "nifty_telegram_state.json").exists()
    deliveries = client.get(f"/api/phase2-lab/runs/{run['id']}").get_json()["deliveries"]
    assert [(item["kind"], item["simulated_at"][-5:]) for item in deliveries] == [("armed", "09:30"), ("trigger", "09:35")]
    history = next(item for item in lab.catalog()["cases"] if item["id"] == "ce_clean")["history"][-1]
    assert [item["kind"] for item in history["deliveries"]] == ["armed", "trigger"]
    book = load_workbook(io.BytesIO(lab.export_workbook()), read_only=True)
    assert {row[9] for row in list(book["Telegram Tests"].values)[1:]} == {"armed", "trigger"}


def test_replay_respects_simulated_alert_window(client, lab_store, isolated_state, monkeypatch):
    sent = []
    monkeypatch.setattr(lab.telegram, "send_message", lambda *args, **kwargs: sent.append(args) or {"ok": True, "message_id": 1})
    run = lab.run_case("ce_clean")["run"]
    client.post("/api/telegram/config", json={"nifty_lab_armed_test_enabled": True, "nifty_notify_window_start": "09:20", "nifty_notify_window_end": "09:25"})
    result = client.post("/api/phase2-lab/replay-alert", json={"run_id": run["id"], "bar_index": 2, "side": "CE", "kind": "armed", "playback_id": "12345678abcd"}).get_json()
    assert result["skipped"] is True
    assert "window" in result["reason"].lower()
    assert sent == []


def test_rearmed_pullback_does_not_send_a_second_armed_ticket(client, lab_store, isolated_state, monkeypatch):
    sent = []
    monkeypatch.setattr(lab.telegram, "send_message", lambda text, kind: sent.append((text, kind)) or {"ok": True, "message_id": 91})
    run = lab.run_case("ce_rearm")["run"]
    client.post("/api/telegram/config", json={"nifty_lab_armed_test_enabled": True})
    base = {"run_id": run["id"], "side": "CE", "kind": "armed", "playback_id": "12345678abcd"}
    first = client.post("/api/phase2-lab/replay-alert", json={**base, "bar_index": 2}).get_json()
    second = client.post("/api/phase2-lab/replay-alert", json={**base, "bar_index": 3}).get_json()
    assert first["delivery"]["ok"] is True
    assert second["skipped"] is True and "one ARMED" in second["reason"]
    assert len(sent) == 1


def test_pe_replay_formats_armed_and_trigger_in_order(client, lab_store, isolated_state, monkeypatch):
    sent = []
    monkeypatch.setattr(lab.telegram, "send_message", lambda text, kind: sent.append((text, kind)) or {"ok": True, "message_id": 100 + len(sent)})
    client.post("/api/telegram/config", json={"nifty_lab_armed_test_enabled": True, "nifty_lab_trigger_test_enabled": True})
    run = lab.run_case("pe_clean")["run"]
    base = {"run_id": run["id"], "side": "PE", "playback_id": "fedcba9876543210"}
    armed = client.post("/api/phase2-lab/replay-alert", json={**base, "bar_index": 2, "kind": "armed"}).get_json()
    triggered = client.post("/api/phase2-lab/replay-alert", json={**base, "bar_index": 3, "kind": "trigger"}).get_json()
    assert armed["delivery"]["message_id"] == 101
    assert triggered["delivery"]["message_id"] == 102
    assert "NIFTY PE · ARMED" in sent[0][0]
    assert "· 96.20 ↓" in sent[0][0]
    assert "NIFTY PE · TRIGGER" in sent[1][0]
    assert [item[1] for item in sent] == ["lab_armed", "lab_trigger"]


def test_page_and_routes_are_separate_from_nifty_desk(client, lab_store):
    html = client.get("/?page=phase2_lab").data.decode("utf-8")
    assert 'id="page-phase2_lab"' in html
    assert 'href="#/phase2_lab"' in html
    assert "phase2_lab.js" in html
    assert 'id="labCasePicker"' in html
    assert 'id="labCaseSearch"' in html
    assert 'id="labCaseOptions"' in html
    assert 'id="labCaseStatus"' in html
    assert 'id="labCaseAssumption"' in html
    assert 'id="labCaseChallenge"' in html
    assert 'id="labCaseFocus"' in html
    assert 'id="labCaseTimeline"' in html
    assert 'id="labReplaySpeed"' in html
    assert 'id="labReplayEvents"' in html
    assert 'class="lab-analysis-grid"' in html
    assert 'class="lab-analysis-decision"' in html
    assert "<th>Code checks</th>" in html
    assert 'id="labReviewJump"' in html
    assert 'id="labReviewSection"' in html
    assert 'id="labView"' in html
    assert 'id="labNotes"' not in html
    review_controls = html.split('id="labReviewTitle"', 1)[1].split('id="labExpectationsPanel"', 1)[0]
    assert review_controls.count('<select') == 1
    assert review_controls.count('<textarea') == 1
    assert 'id="labExpectationNote"' not in html
    assert 'id="labFixStatus"' in html
    assert 'id="labComparePanel"' in html
    assert 'id="labPromptPanel"' in html
    assert 'id="labDiffView"' in html
    assert 'id="labExpectationRows"' in html
    assert 'id="labCoverageRows"' in html
    assert 'id="labVerifyButton"' in html
    assert '<option value="correct">Correct</option>' in html
    assert '<option value="change_requested">Wrong</option>' in html
    assert '<option value="needs_evidence">Need more data</option>' in html
    assert 'id="labSignalBox"' in html
    assert 'class="lab-decision-more"' in html
    assert "Manual stepping and scrubbing do not send alerts" in html
    assert client.get("/api/phase2-lab").get_json()["cases"]
    run = client.post("/api/phase2-lab/run", json={"case_id": "ce_clean"}).get_json()["run"]
    assert run["code_checks"]
    assert run["code_checks_fingerprint"] == run["code_fingerprint"]
    logged = next(item for item in client.get("/api/phase2-lab").get_json()["cases"] if item["id"] == "ce_clean")
    assert logged["code_checks_origin"] == "run"
    assert [check["line"] for check in logged["code_checks"]] == [check["line"] for check in run["code_checks"]]
    assert client.get(f"/api/phase2-lab/runs/{run['id']}").get_json()["run"]["id"] == run["id"]
    saved_review = client.post("/api/phase2-lab/reviews", json={"run_id": run["id"], "verdict": "correct", "view": "This chart matches my rule."})
    assert saved_review.status_code == 200
    assert saved_review.get_json()["review"]["view"] == "This chart matches my rule."
    assert client.get(f"/api/phase2-lab/runs/{run['id']}").get_json()["review"]["view"] == "This chart matches my rule."
    reviewed_case = next(item for item in client.get("/api/phase2-lab").get_json()["cases"] if item["id"] == "ce_clean")
    assert reviewed_case["case_number"] == 1
    assert reviewed_case["review_status"] == "correct"
    export = client.get("/api/phase2-lab/export.xlsx")
    assert export.status_code == 200
    assert export.data[:2] == b"PK"
    assert client.post("/api/phase2-lab/send-test", json={"run_id": run["id"], "signal_index": 9}).status_code == 400


def test_lab_source_drawer_exposes_complete_fixed_strategy_and_rule_ranges(client):
    html = client.get("/?page=phase2_lab").data.decode("utf-8")
    assert 'id="labCodeToggle"' in html
    assert 'id="labCodePanel"' in html
    assert 'id="labCodeTarget"' in html
    assert 'id="labCodeFullscreen"' in html
    assert ">Full screen</button>" in html
    assert "Jump to exact line" in html
    assert 'id="labEditorPanel"' in html
    assert 'aria-expanded="false"' in html
    assert html.index('id="labChart"') < html.index('id="labEditorPanel"')
    assert html.index('id="labChart"') < html.index('id="labCodePanel"')

    response = client.get("/api/phase2-lab/source")
    assert response.status_code == 200
    source = response.get_json()
    assert source["lines"] == (lab.BASE_DIR / "nifty_three_phase.py").read_text(encoding="utf-8").splitlines()
    assert len(source["lines"]) > 2000
    assert source["code_fingerprint"] == lab._fingerprint()
    ce_start, ce_end = source["ranges"]["trigger"]["CE"][0]
    pe_start, pe_end = source["ranges"]["trigger"]["PE"][0]
    assert ce_end < pe_start
    assert "CE trigger" in source["lines"][ce_start - 1]
    assert "PE trigger" in source["lines"][pe_start - 1]
    assert "ce_cool" in "\n".join(source["lines"][ce_start - 1:ce_end])
    for rule, sides in source["anchors"].items():
        for side, checks in sides.items():
            assert all(isinstance(line, int) and any(start <= line <= end for start, end in source["ranges"][rule][side]) for line in checks.values())
    assert source["lines"][source["anchors"]["trigger"]["CE"]["entry"] - 1].strip() == "entry = trigger_level"
    assert source["lines"][source["anchors"]["trigger"]["PE"]["entry"] - 1].strip() == "entry = trigger_level"
    assert source["lines"][source["anchors"]["trigger"]["CE"]["stop"] - 1].strip() == "stop = entry - risk"
    assert source["lines"][source["anchors"]["trigger"]["PE"]["stop"] - 1].strip() == "stop = entry + risk"
    assert source["lines"][source["anchors"]["trigger"]["CE"]["target"] - 1].strip() == "target=float(entry + float(cfg.rr_target) * risk),"
    assert source["lines"][source["anchors"]["trigger"]["PE"]["target"] - 1].strip() == "target=float(entry - float(cfg.rr_target) * risk),"
    assert "retest" not in source["anchors"]["pullback"]["CE"]
    assert "bar_close >= ce_level" in source["lines"][source["anchors"]["pullback"]["CE"]["tolerance"] - 1]
    assert "bar_close <= pe_level" in source["lines"][source["anchors"]["pullback"]["PE"]["tolerance"] - 1]
    assert source["ranges"]["multi_level"]["CE"][0] == source["ranges"]["breakout"]["CE"][0]
    assert client.get("/api/phase2-lab/source?path=app.py").get_json()["file"] == "nifty_three_phase.py"


def test_browser_shaped_case_save_and_review_routes(client, lab_store):
    source = copy.deepcopy(lab.STARTER_BY_ID["pe_clean"])
    source["id"] = ""
    source["revision"] = 0
    source["title"] = "My PE chart example"
    source["levels"] = [str(value) for value in source["levels"]]
    for bar in source["bars"]:
        for key in ("open", "high", "low", "close"):
            bar[key] = str(bar[key])
    save = client.post("/api/phase2-lab/cases", json=source)
    assert save.status_code == 200
    case_id = save.get_json()["case"]["id"]
    run = client.post("/api/phase2-lab/run", json={"case_id": case_id}).get_json()["run"]
    response = client.post("/api/phase2-lab/reviews", json={"run_id": run["id"], "verdict": "correct", "notes": "This matches the chart."})
    assert response.status_code == 200
    found = next(item for item in client.get("/api/phase2-lab").get_json()["cases"] if item["id"] == case_id)
    assert found["review_status"] == "correct"
    assert found["history"][-1]["verdict"] == "correct"


def test_save_route_requires_the_current_page_hash_for_an_existing_case(client, lab_store):
    """A pre-update tab must reload instead of saving old starter content."""
    case = client.get("/api/phase2-lab").get_json()["cases"][0]
    payload = {key: case[key] for key in ("id", "revision", "title", "question", "rule", "side", "levels", "settings", "bars")}
    missing = client.post("/api/phase2-lab/cases", json=payload)
    assert missing.status_code == 400
    assert "out of date" in missing.get_json()["error"]
    payload["base_hash"] = case["content_hash"]
    saved = client.post("/api/phase2-lab/cases", json=payload)
    assert saved.status_code == 200
    assert saved.get_json()["unchanged"] is True
