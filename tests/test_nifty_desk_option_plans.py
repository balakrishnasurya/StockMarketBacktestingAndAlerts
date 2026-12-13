"""
Offline tests for the desk-side option-plan attachment.

``_attach_option_plans`` is the single place that turns a live OI PASS into a
CE/PE ticket on a setup trace. These tests pin the important guarantees:

* an ARMED plan uses the *current* gate and projects to the pending trigger,
* a TRIGGER plan only exists for a trigger captured live in this poll,
* a missing, stale, substituted-spot or synthetic chain yields a structured
  ``unavailable`` plan with a readable reason, never a made-up ticket,
* a current ARMED draft refreshes separately from the first observed plan,
* the OI reference strike stays separate from the traded strike.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # pragma: no cover - console only
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import services.nifty_desk as desk  # noqa: E402
import services.nifty_trace as trace_mod  # noqa: E402
from config import IST  # noqa: E402
from nifty_oi import OptionChain  # noqa: E402
from nifty_three_phase import CE, OI_MODE_LADDER, PE, Nifty3PConfig  # noqa: E402

NOW = datetime.now(IST)
EXPIRY = (NOW.date() + timedelta(days=5)).isoformat()
SETUP_ID = f"{NOW.date().isoformat()}-CE-0925-01-25600"


def _ce_row(strike: float, bid: float, ask: float, delta: float, qty: float = 75.0) -> dict:
    return {
        "strike": strike,
        "call_instrument_key": f"NSE_FO|{int(strike)}CE",
        "call_bid": bid,
        "call_ask": ask,
        "call_bid_qty": qty,
        "call_ask_qty": qty,
        "call_delta": delta,
        "call_ltp": ask,
    }


def _pe_row(strike: float, bid: float, ask: float, delta: float, qty: float = 75.0) -> dict:
    return {
        "strike": strike,
        "put_instrument_key": f"NSE_FO|{int(strike)}PE",
        "put_bid": bid,
        "put_ask": ask,
        "put_bid_qty": qty,
        "put_ask_qty": qty,
        "put_delta": delta,
        "put_ltp": ask,
    }


def _chain(
    rows: list[dict],
    *,
    spot: float = 25675.0,
    fetched_at: datetime | None = None,
    tick_size: float | None = 0.05,
    genuine: bool = True,
    expiry: str = EXPIRY,
    source: str = "upstox_option_chain",
) -> OptionChain:
    return OptionChain(
        expiry=expiry,
        spot=spot,
        rows=pd.DataFrame(rows),
        fetched_at=fetched_at or NOW,
        tick_size=tick_size,
        spot_is_genuine=genuine,
        source=source,
    )


def _armed_item(
    *,
    side: str = CE,
    trigger: float = 25685.0,
    gate: dict | None = None,
    setup_id: str = SETUP_ID,
) -> dict:
    return {
        "id": setup_id,
        "seq": 1,
        "date": NOW.date().isoformat(),
        "side": side,
        "variant": "auto",
        "phase1": {"level": 25600.0},
        "phase2": {
            "outcome": "pending",
            "armed": {
                "time": "09:25",
                "pullback": 25675.0,
                "trigger_level": trigger,
                "bar": 5,
            },
            "trigger_level": trigger,
        },
        "phase3_current": gate
        if gate is not None
        else {
            "gate": "PASS",
            "passed": True,
            "available": True,
            "source": "live",
            "observed_at": "09:26",
            "strike": 25600.0,
        },
    }


def _trigger_item(
    *,
    side: str = CE,
    gate: dict | None = None,
    setup_id: str = SETUP_ID,
    entry: float = 25685.0,
) -> dict:
    item = _armed_item(side=side, setup_id=setup_id)
    item["phase2"] = {
        "outcome": "triggered",
        "armed": item["phase2"]["armed"],
        "trigger": {"time": "09:35", "entry": entry, "bar": 7},
        "trigger_level": item["phase2"]["trigger_level"],
    }
    item["phase3"] = gate or {
        "gate": "PASS",
        "passed": True,
        "available": True,
        "source": "live",
        "observed_at": "09:35",
        "strike": 25600.0,
    }
    item.pop("phase3_current", None)
    return item


def _payload(*items: dict) -> dict:
    return {
        "date": NOW.date().isoformat(),
        "session_date": NOW.date().isoformat(),
        "variant": "auto",
        "items": list(items),
        "counts": {},
    }


def _attach(payload: dict, chain, *, cfg: Nifty3PConfig | None = None) -> None:
    desk._attach_option_plans(
        payload,
        chain=chain,
        session_date=NOW.date(),
        variant="auto",
        now=NOW,
        gate_cfg=cfg or Nifty3PConfig(oi_mode=OI_MODE_LADDER),
    )


def test_armed_pass_attaches_estimated_plan():
    item = _armed_item()
    _attach(_payload(item), _chain([_ce_row(25600, 99.5, 100.0, 0.70)]))
    plan = item["option_plan_armed"]
    assert plan["status"] == "selected", plan["reason"]
    assert plan["stage"] == "armed"
    assert plan["side"] == CE
    assert plan["entry"] == 107.00
    assert plan["sl"] == 86.00
    assert plan["tp"] == 138.50
    assert plan["entry_basis"] == "projected_ask_at_trigger"
    assert plan["estimated"] is True
    assert plan["underlying_trigger"] == 25685.0
    assert plan["underlying_spot_at_quote"] == 25675.0
    assert plan["underlying_chart_stop"] == 25655.0
    assert plan["underlying_chart_target"] == 25730.0
    assert plan["oi_reference_strike"] == 25600.0
    assert plan["tick_size"] == 0.05
    assert plan["setup_id"] == SETUP_ID
    print("✅ test_armed_pass_attaches_estimated_plan PASSED")


def test_armed_block_or_unknown_attaches_no_plan():
    blocked = _armed_item(
        gate={"gate": "BLOCK", "passed": False, "available": True,
              "source": "live", "observed_at": "09:26", "strike": 25600.0}
    )
    _attach(_payload(blocked), _chain([_ce_row(25600, 99.5, 100.0, 0.70)]))
    assert "option_plan_armed" not in blocked

    unknown = _armed_item(
        gate={"gate": "UNKNOWN", "passed": None, "available": False,
              "source": "none", "observed_at": "09:26", "strike": None}
    )
    _attach(_payload(unknown), None)
    assert "option_plan_armed" not in unknown
    print("✅ test_armed_block_or_unknown_attaches_no_plan PASSED")


def test_trigger_plan_requires_a_live_event_gate():
    live = _trigger_item()
    _attach(_payload(live), _chain([_ce_row(25600, 99.5, 100.0, 0.70)]))
    plan = live["option_plan_trigger"]
    assert plan["status"] == "selected", plan["reason"]
    assert plan["stage"] == "trigger"
    assert plan["entry"] == 100.00  # observed ask, not a projection
    assert plan["entry_basis"] == "observed_ask"

    late = _trigger_item(
        gate={"gate": "PASS", "passed": True, "available": True,
              "source": "late_snapshot", "observed_at": "13:40", "strike": 25600.0}
    )
    _attach(_payload(late), _chain([_ce_row(25600, 99.5, 100.0, 0.70)]))
    assert "option_plan_trigger" not in late

    replay = _trigger_item(
        gate={"gate": "PASS", "passed": True, "available": True,
              "source": "replay", "observed_at": "09:35", "strike": 25600.0}
    )
    _attach(_payload(replay), _chain([_ce_row(25600, 99.5, 100.0, 0.70)]))
    assert "option_plan_trigger" not in replay
    print("✅ test_trigger_plan_requires_a_live_event_gate PASSED")


def test_pe_plan_is_mirrored():
    item = _armed_item(side=PE, trigger=25665.0)
    _attach(_payload(item), _chain([_pe_row(25750, 99.5, 100.0, -0.70)]))
    plan = item["option_plan_armed"]
    assert plan["status"] == "selected", plan["reason"]
    assert plan["side"] == PE
    assert plan["option_type"] == PE
    assert plan["entry"] == 107.00
    assert plan["sl"] == 86.00
    assert plan["tp"] == 138.50
    assert plan["delta_signed"] == -0.70
    print("✅ test_pe_plan_is_mirrored PASSED")


def test_unusable_chain_yields_structured_unavailable_plan():
    missing = _armed_item()
    _attach(_payload(missing), None)
    plan = missing["option_plan_armed"]
    assert plan["status"] == "unavailable"
    assert plan["reason_code"] == "snapshot_missing"
    assert plan["entry"] is None

    stale = _armed_item()
    _attach(
        _payload(stale),
        _chain([_ce_row(25600, 99.5, 100.0, 0.70)], fetched_at=NOW - timedelta(seconds=90)),
    )
    assert stale["option_plan_armed"]["reason_code"] == "stale_snapshot"

    substituted = _armed_item()
    _attach(
        _payload(substituted),
        _chain([_ce_row(25600, 99.5, 100.0, 0.70)], genuine=False),
    )
    assert substituted["option_plan_armed"]["reason_code"] == "spot_not_genuine"

    synthetic = _armed_item()
    _attach(
        _payload(synthetic),
        _chain([_ce_row(25600, 99.5, 100.0, 0.70)], source="synthetic_chain"),
    )
    assert synthetic["option_plan_armed"]["reason_code"] == "non_live_snapshot"
    print("✅ test_unusable_chain_yields_structured_unavailable_plan PASSED")


def test_selected_strike_differs_from_oi_reference_strike():
    """A deeper ITM contract may be traded while the OI gate stays put."""
    item = _armed_item()
    # OI ref 25600, but only the 25550 contract clears a 0.75 delta floor.
    _attach(
        _payload(item),
        _chain([_ce_row(25550, 159.5, 160.0, 0.80)]),
        cfg=Nifty3PConfig(oi_mode=OI_MODE_LADDER),
    )
    plan = item["option_plan_armed"]
    assert plan["status"] == "selected", plan["reason"]
    assert plan["strike"] == 25550.0
    assert plan["oi_reference_strike"] == 25600.0
    print("✅ test_selected_strike_differs_from_oi_reference_strike PASSED")


def test_tick_provenance_marks_the_default():
    item = _armed_item()
    _attach(
        _payload(item),
        _chain([_ce_row(25600, 99.5, 100.0, 0.70)], tick_size=None),
    )
    plan = item["option_plan_armed"]
    assert plan["status"] == "selected", plan["reason"]
    assert plan["tick_size"] == 0.05
    assert plan["tick_size_source"] == "nifty_default"
    print("✅ test_tick_provenance_marks_the_default PASSED")


def test_first_plan_is_frozen_across_polls(monkeypatch, tmp_path):
    monkeypatch.setattr(trace_mod, "TRACE_STORE_FILE", tmp_path / "traces.json")

    first = _armed_item()
    _attach(_payload(first), _chain([_ce_row(25600, 99.5, 100.0, 0.70)]))
    merged_first = trace_mod.merge_live_traces(
        _payload(dict(first)), persist=True, variant="auto"
    )
    frozen = merged_first["items"][0]["option_plan_armed"]
    assert frozen["entry"] == 107.00

    # A later poll sees a moved quote; retain history and refresh the live draft.
    second = _armed_item()
    _attach(_payload(second), _chain([_ce_row(25600, 103.5, 104.0, 0.70)]))
    assert second["option_plan_armed"]["entry"] != 107.00
    merged_second = trace_mod.merge_live_traces(
        _payload(dict(second)), persist=True, variant="auto"
    )
    assert merged_second["items"][0]["option_plan_armed"]["entry"] == 107.00
    current = merged_second["items"][0]["option_plan_armed_current"]
    assert current["status"] == "selected"
    assert (current["entry"], current["sl"], current["tp"]) == (111.0, 90.0, 142.5)

    # A trace without a new plan keeps the stored one.
    bare = _armed_item()
    merged_third = trace_mod.merge_live_traces(
        _payload(bare), persist=True, variant="auto"
    )
    assert merged_third["items"][0]["option_plan_armed"]["entry"] == 107.00
    assert "option_plan_armed_current" not in merged_third["items"][0]
    print("✅ test_first_plan_is_frozen_across_polls PASSED")


if __name__ == "__main__":  # pragma: no cover - manual runner
    failures = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            try:
                if func.__code__.co_argcount:
                    import tempfile

                    with tempfile.TemporaryDirectory() as tmp:
                        monkeypatch = pytest.MonkeyPatch()
                        try:
                            func(monkeypatch, Path(tmp))
                        finally:
                            monkeypatch.undo()
                else:
                    func()
            except Exception as exc:  # noqa: BLE001
                failures += 1
                import traceback

                traceback.print_exc()
                print(f"❌ {name}: {type(exc).__name__}: {exc}")
    print("\n" + ("ALL DESK OPTION-PLAN TESTS PASSED ✅" if not failures else f"{failures} FAILED ❌"))
    raise SystemExit(1 if failures else 0)
