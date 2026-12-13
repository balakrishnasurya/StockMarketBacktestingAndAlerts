"""Add focused, unreviewed Phase 2 boundary cases after existing Lab cases.

Run from the repository root: ``python tools/seed_phase2_lab_edges.py``.
These expected events describe the current engine, not a reviewer verdict.
The seed is additive and refuses to overwrite a case with the same title.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import phase2_lab as lab  # noqa: E402


CE_FIRST = (99.0, 100.0, 98.0, 99.5)
CE_BREAKOUT = (99.5, 104.0, 99.0, 103.5)
CE_PULLBACK = (103.5, 104.0, 101.0, 101.5)
PE_FIRST = (101.0, 102.0, 100.0, 100.5)
PE_BREAKOUT = (100.5, 101.0, 96.0, 96.5)
PE_PULLBACK = (96.5, 99.0, 96.2, 98.5)


def _case(
    title: str,
    question: str,
    rule: str,
    side: str,
    candles: list[tuple[float, float, float, float]],
    events: dict[int, str],
    *,
    settings: dict | None = None,
) -> dict:
    start = datetime(2026, 11, 16, 9, 15)
    bars = []
    for index, (open_, high, low, close) in enumerate(candles):
        bars.append({
            "time": (start + timedelta(minutes=5 * index)).strftime("%Y-%m-%d %H:%M"),
            "open": open_, "high": high, "low": low, "close": close,
            "expected_ce": events.get(index, "") if side == "CE" else "",
            "expected_pe": events.get(index, "") if side == "PE" else "",
        })
    return {
        "title": title,
        "question": question,
        "rule": rule,
        "side": side,
        "levels": [100.0],
        "settings": settings or {},
        "bars": bars,
    }


def boundary_cases() -> list[dict]:
    """One changed condition per case; CE and PE mirrors where useful."""
    return [
        _case(
            "Edge: CE wick touches breakout level",
            "At 09:20 the green candle's high touches 100.00, but it closes at 99.80. Should an intrabar touch alone start a CE breakout? Breakout buffer is zero here.",
            "breakout", "CE", [CE_FIRST, (99.5, 100.0, 99.4, 99.8)], {}, settings={"brk_buf": 0.0},
        ),
        _case(
            "Edge: CE wick crosses breakout level, close stays below",
            "At 09:20 the green candle's high reaches 101.00 above level 100.00, but it closes at 99.80. Should the wick alone start a CE breakout? Breakout buffer is zero here.",
            "breakout", "CE", [CE_FIRST, (99.5, 101.0, 99.4, 99.8)], {}, settings={"brk_buf": 0.0},
        ),
        _case(
            "Edge: CE close equals buffered breakout threshold",
            "At 09:20 the green candle closes at 103.00 above level 100.00. With a zero breakout buffer, should this start a CE breakout?",
            "breakout", "CE", [CE_FIRST, (99.5, 103.0, 99.4, 103.0)], {1: "breakout"},
        ),
        _case(
            "Edge: PE wick touches breakout level",
            "At 09:20 the red candle's low touches 100.00, but it closes at 100.20. Should an intrabar touch alone start a PE breakout? Breakout buffer is zero here.",
            "breakout", "PE", [PE_FIRST, (100.5, 100.6, 100.0, 100.2)], {}, settings={"brk_buf": 0.0},
        ),
        _case(
            "Edge: PE wick crosses breakout level, close stays above",
            "At 09:20 the red candle's low reaches 99.00 below level 100.00, but it closes at 100.20. Should the wick alone start a PE breakout? Breakout buffer is zero here.",
            "breakout", "PE", [PE_FIRST, (100.5, 100.6, 99.0, 100.2)], {}, settings={"brk_buf": 0.0},
        ),
        _case(
            "Edge: PE close equals buffered breakout threshold",
            "At 09:20 the red candle closes at 97.00 below level 100.00. With a zero breakout buffer, should this start a PE breakdown?",
            "breakout", "PE", [PE_FIRST, (100.5, 100.6, 97.0, 97.0)], {1: "breakout"},
        ),
        _case(
            "Edge: CE pullback retest touches level",
            "With a retest required and zero retest distance, does the red pullback whose low touches level 100.00 arm CE?",
            "pullback", "CE", [CE_FIRST, CE_BREAKOUT, (103.5, 104.0, 100.0, 102.0)], {1: "breakout", 2: "armed"},
            settings={"require_retest": True, "retest_dist": 0.0},
        ),
        _case(
            "Edge: CE trigger arrives one candle late",
            "The first candle after the pullback stays below its high of 104.00; the following candle crosses it. Should CE still trigger, or does your next-candle rule expire the setup?",
            "trigger", "CE", [CE_FIRST, CE_BREAKOUT, CE_PULLBACK, (101.5, 103.9, 101.0, 102.5), (102.5, 104.5, 102.0, 104.2)],
            {1: "breakout", 2: "armed", 4: "trigger"}, settings={"max_wait_trig": 0},
        ),
        _case(
            "Edge: PE trigger arrives one candle late",
            "The first candle after the pullback stays above its low of 96.20; the following candle crosses it. Should PE still trigger, or does your next-candle rule expire the setup?",
            "trigger", "PE", [PE_FIRST, PE_BREAKOUT, PE_PULLBACK, (98.5, 99.0, 96.3, 97.5), (97.5, 98.0, 95.8, 96.0)],
            {1: "breakout", 2: "armed", 4: "trigger"}, settings={"max_wait_trig": 0},
        ),
        _case(
            "Edge: PE trigger wick equals pullback low",
            "On the candle after a PE pullback, the low only touches its 96.20 trigger line. Does equality count as a trigger, or must the wick move below it?",
            "trigger", "PE", [PE_FIRST, PE_BREAKOUT, PE_PULLBACK, (98.5, 98.8, 96.2, 96.3)],
            {1: "breakout", 2: "armed"},
        ),
    ]


def seed() -> list[dict]:
    existing = {case["title"]: case for case in lab.catalog()["cases"]}
    added = []
    for raw in boundary_cases():
        preview = lab.validate_case(raw, case_id="edge-preview", revision=1, origin="custom")
        observed = lab._execute(preview)
        if not observed["suggestion_matches"]:
            raise RuntimeError(f"The suggested event timeline differs from the engine: {raw['title']}")
        previous = existing.get(raw["title"])
        if previous:
            fields = ("question", "rule", "side", "levels", "settings", "bars")
            if any(previous[field] != preview[field] for field in fields):
                raise RuntimeError(f"An existing case has this title but different content: {raw['title']}")
            continue
        saved = lab.save_case(raw)["case"]
        run = lab.run_case(saved["id"])["run"]
        if not run["suggestion_matches"]:
            raise RuntimeError(f"The saved case did not match its suggested events: {raw['title']}")
        added.append({"number": saved["case_number"], "id": saved["id"], "title": saved["title"], "result": run["actual_summary"]})
        existing[saved["title"]] = saved
    return added


if __name__ == "__main__":
    for item in seed():
        print(f"{item['number']}: {item['title']} [{item['id']}] - {item['result']}")
