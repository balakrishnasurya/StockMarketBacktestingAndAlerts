"""Offline tests for the ARMED-PASS option plan path in the notifier.

These pin the contract from docs/NIFTY_OPTION_STRIKE_SELECTION_PLAN.md §8/§9:

* a pending ARMED setup whose *current* live OI gate passes is announced once,
  using a fresh current option plan and saving the delivered snapshot;
* the old improvement rule, frozen BLOCK gate and armed-candle age cannot hide
  it, while the legacy improvement warning keeps working unchanged;
* the dedicated ``armed_pass|session|variant|side|stable_setup_id`` marker
  survives polls, price changes and restarts but is never consumed by a failed
  send or by a setup that triggered/expired in between;
* trigger tickets render the event-specific plan and never reuse the ARMED one.
"""
from __future__ import annotations

import sys
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import IST  # noqa: E402
from services import nifty_notifier, telegram  # noqa: E402

SESSION = "2026-12-02"
NOW = datetime(2026, 12, 2, 14, 26, tzinfo=IST)
EXPIRY = "2026-12-15"
SETUP_ID = f"{SESSION}-CE-1405-01-25655"
PE_SETUP_ID = f"{SESSION}-PE-1405-01-25648"

BASE_SETTINGS = {
    "nifty_telegram_enabled": True,
    "nifty_notify_interval_minutes": 1,
    "nifty_notify_sides": ["ce", "pe"],
    "nifty_notify_gate_outcomes": ["pass", "block", "unknown"],
    "nifty_notify_duplicate_mode": "prefer_curated",
    "nifty_notify_window_start": "09:20",
    "nifty_notify_window_end": "15:05",
    "nifty_notify_max_per_day": 0,
    "nifty_notify_cooldown_minutes": 0,
    "nifty_notify_style": "c1",
    "nifty_notify_include_footer": False,
    "nifty_notify_paused_until": None,
    "nifty_level_tracks": ["auto", "curated"],
    "nifty_notify_early_enabled": True,
}


class Recorder:
    def __init__(self, fail_first: bool = False):
        self.sent: list[str] = []
        self.fail_first = fail_first

    def __call__(self, text):
        if self.fail_first:
            self.fail_first = False
            return {"ok": False, "error": "network down"}
        self.sent.append(text)
        return {"ok": True, "message_id": len(self.sent)}


@pytest.fixture
def notify_env(monkeypatch, tmp_path, isolated_state):
    monkeypatch.setattr(
        nifty_notifier, "STATE_FILE", tmp_path / "nifty_telegram_state.json"
    )
    monkeypatch.setattr(
        telegram,
        "telegram_status",
        lambda: {"configured": True, "missing": [], "enabled": True},
    )
    monkeypatch.setattr(
        nifty_notifier, "load_settings", lambda: dict(BASE_SETTINGS)
    )
    return tmp_path


def uses_settings(monkeypatch, **overrides):
    settings = {**BASE_SETTINGS, **overrides}
    monkeypatch.setattr(nifty_notifier, "load_settings", lambda: dict(settings))


def gate(
    name: str,
    diff: float,
    observed: str = "14:25",
    *,
    strike: float = 25_650.0,
    threshold: float = 12.0,
    source: str = "live",
) -> dict:
    return {
        "gate": name,
        "passed": name == "PASS",
        "available": True,
        "strike": strike,
        "diff": diff,
        "threshold": threshold,
        "put_oi": 26.4 if name == "PASS" else 16.3,
        "call_oi": 12.1 if name == "PASS" else 14.2,
        "pcr": 0.7,
        "reason": "passed" if name == "PASS" else "below threshold",
        "source": source,
        "observed_at": observed,
    }


def not_reached() -> dict:
    return {
        "gate": "NOT_REACHED",
        "passed": None,
        "available": None,
        "strike": None,
        "diff": None,
        "threshold": 12.0,
        "put_oi": None,
        "call_oi": None,
        "pcr": None,
        "reason": "Phase 2 did not trigger",
        "source": "none",
        "observed_at": "",
    }


def plan(
    *,
    side: str = "CE",
    stage: str = "armed",
    status: str = "selected",
    entry: float | None = 107.0,
    sl: float | None = 86.0,
    tp: float | None = 138.5,
    strike: float = 25_600.0,
    tick_size: float | None = 0.05,
    rr: float | None = 1.5,
    reason: str = "",
    reason_code: str = "",
    trigger: float = 25_684.4,
    fetched_at: datetime = NOW - timedelta(seconds=4),
) -> dict:
    return {
        "status": status,
        "reason_code": reason_code or ("selected" if status == "selected" else "no_candidates"),
        "reason": reason or ("selected" if status == "selected" else "No eligible ITM contract survived the filters"),
        "setup_id": SETUP_ID,
        "session": SESSION,
        "variant": "auto",
        "side": side,
        "stage": stage,
        "instrument_key": f"NSE_FO|{int(strike)}{side}",
        "trading_symbol": f"NIFTY{EXPIRY.replace('-', '')}{int(strike)}{side}",
        "expiry": EXPIRY,
        "strike": strike,
        "option_type": side,
        "tick_size": tick_size,
        "tick_size_source": "contract_metadata" if tick_size else "nifty_default",
        "entry": entry,
        "sl": sl,
        "tp": tp,
        "entry_raw": entry,
        "sl_raw": sl,
        "tp_raw": tp,
        "risk_points": 30.0,
        "reward_points": 45.0,
        "baseline_rr": rr,
        "rounded_rr": rr,
        "entry_basis": "projected_ask_at_trigger" if stage == "armed" else "observed_ask",
        "estimated": True,
        "delta_signed": 0.7 if side == "CE" else -0.7,
        "delta_abs": 0.7,
        "intrinsic": 75.0,
        "extrinsic": 32.0,
        "extrinsic_ratio": 0.32,
        "spread": 0.5,
        "score": 0.006,
        "bid": 106.5,
        "ask": 107.0,
        "midpoint": 106.75,
        "ltp": 107.0,
        "bid_qty": 750,
        "ask_qty": 825,
        "underlying_spot_at_quote": 25_675.0,
        "underlying_trigger": trigger,
        "underlying_chart_stop": 25_655.0,
        "underlying_chart_target": 25_730.0,
        "oi_reference_strike": 25_650.0,
        "gate_mode": "ladder",
        "gate_snapshot_id": f"{SETUP_ID}|armed|14:25",
        "quote_snapshot_id": "expiry|quote",
        "quote_fetched_at": fetched_at.isoformat(),
        "exchange_quote_at": None,
        "quote_age_s": 4.0,
        "observed_at": f"{SESSION}T14:25:00+05:30",
        "trigger_displacement": None,
        "source": "upstox_option_chain",
        "rejection_counts": {},
        "selection_version": "nifty-option-select-v1",
        "plan_version": "nifty-option-plan-v1",
        "config_version": "nifty-option-config-v1",
    }


def armed_item(
    *,
    side: str = "CE",
    variant: str = "auto",
    setup_id: str = SETUP_ID,
    trigger: float = 25_684.4,
    breakout_time: str = "14:05",
    armed_time: str = "14:20",
    breakout_level: float = 25_655.0,
    pullback: float = 25_663.4,
    frozen: bool = True,
    current: dict | None = None,
    option_plan: dict | None = None,
    outcome: str = "pending",
    trigger_node: dict | None = None,
    end_node: dict | None = None,
) -> dict:
    item = {
        "id": setup_id,
        "date": SESSION,
        "session_date": SESSION,
        "side": side,
        "variant": variant,
        "phase1": {
            "level": breakout_level,
            "tag": "R3" if side == "CE" else "S3",
            "kind": "resistance" if side == "CE" else "support",
        },
        "phase2": {
            "breakout": {
                "time": breakout_time,
                "level": breakout_level,
                "bar": 8,
            },
            "armed": {
                "time": armed_time,
                "pullback": pullback,
                "trigger_level": trigger,
                "bar": 9,
            },
            "trigger": trigger_node,
            "end": end_node,
            "outcome": outcome,
            "trigger_level": trigger,
        },
        "phase3": not_reached(),
    }
    if frozen:
        item["phase3_breakout"] = gate("BLOCK", 2.1, breakout_time)
        item["phase3_armed"] = gate("BLOCK", 5.4, armed_time)
    if current is not None:
        item["phase3_current"] = current
    if option_plan is not None:
        item["option_plan_armed"] = option_plan
    return item


def triggered_item(
    *,
    side: str = "CE",
    variant: str = "auto",
    setup_id: str = SETUP_ID,
    entry: float = 25_668.4,
    time: str = "14:25",
    trigger_plan: dict | None = None,
    armed_plan: dict | None = None,
    gate_name: str = "PASS",
    gate_source: str = "live",
) -> dict:
    item = armed_item(
        side=side,
        variant=variant,
        setup_id=setup_id,
        trigger=25_684.4,
        frozen=False,
        outcome="triggered",
        trigger_node={"time": time, "entry": entry, "bar": 15},
    )
    item["phase3"] = gate(gate_name, 13.2, "14:25", source=gate_source)
    item["paper"] = {
        "entry": entry,
        "stop": 25_650.1,
        "target": 25_695.85,
        "state": "open",
    }
    if trigger_plan is not None:
        item["option_plan_trigger"] = trigger_plan
    if armed_plan is not None:
        item["option_plan_armed"] = armed_plan
    return item


def preview_trigger(item: dict) -> dict:
    preview = dict(item)
    preview["forming"] = "trigger"
    preview["forming_of"] = "14:25"
    preview["observed_at"] = f"{SESSION}T14:25:40+05:30"
    return preview


def payload(
    *items,
    preview_items=None,
    events=None,
    spot: float = 25_660.3,
    session: str = SESSION,
) -> dict:
    result = {
        "ok": True,
        "generated_at": f"{session}T14:26:00+05:30",
        "ticker": {"spot": spot},
        "events": events or [],
        "traces": {"session_date": session, "items": list(items)},
    }
    if preview_items is not None:
        result["preview"] = {
            "ok": True,
            "session_date": session,
            "observed_at": f"{session}T14:26:00+05:30",
            "engine": {"inval_buf": 5.0, "brk_buf": 3.0, "max_break_dist": 80.0},
            "forming": {},
            "tracks": {},
            "items": list(preview_items),
            "counts": {},
        }
    return result


def trigger_event(
    *, side: str = "CE", time: str = "14:25", price: float = 25_668.4,
    level: float = 25_655.0, variant: str = "auto",
) -> dict:
    return {
        "time": time,
        "kind": "trigger",
        "side": side,
        "phase": 2,
        "status": "trigger",
        "level": level,
        "price": price,
        "variant": variant,
    }


def _seen() -> dict:
    state = nifty_notifier._load_state()
    return state["sessions"][SESSION]["seen"]


def _armed_pass_keys() -> list[str]:
    return [key for key in _seen() if key.startswith("armed_pass|")]


def assert_armed_plan_ticket(text: str) -> None:
    assert "NIFTY CE · ARMED · OI PASS" in text
    assert "NIFTY 15 DEC 25600 CALL" in text
    assert "Estimated entry: 107.00-110.00" in text
    assert "Estimated TP: 138.50" in text
    assert "Estimated SL: 86.00" in text
    assert "R:R 1:1.5 at reference entry" in text


def test_armed_ce_pass_sends_once_with_option_block(notify_env):
    item = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    recorder = Recorder()
    result = nifty_notifier.check(
        now=NOW, payload=payload(item), send=recorder
    )
    assert result["ok"] is True
    assert result["armed_pass_candidates"] == 1
    assert result["armed_pass_sent"] == 1
    assert result["early_sent"] == 0
    assert len(recorder.sent) == 1
    text = recorder.sent[0]
    assert_armed_plan_ticket(text)
    # Underlying context stays visible and the OI reference strike is labelled
    # distinctly from the traded contract.
    assert "Breakout 14:05 · 25,655.00" in text
    assert "Trigger  14:25 · 25,684.40 ↑" in text
    assert "OI strike 25,650" in text
    assert "Ready above NIFTY 25,684 — waiting for trigger" in text
    assert "14:25 IST" in text and "Auto" in text

    keys = _armed_pass_keys()
    assert len(keys) == 1
    assert keys[0] == f"armed_pass|{SESSION}|auto|CE|{SETUP_ID}"
    # The first notification already at PASS satisfies both markers.
    assert any(key.startswith(f"early|{SESSION}|auto|CE|") for key in _seen())

    again = nifty_notifier.check(
        now=NOW + timedelta(minutes=1), payload=payload(item), send=recorder
    )
    assert again["armed_pass_sent"] == 0
    assert len(recorder.sent) == 1
    assert len(_armed_pass_keys()) == 1


def test_armed_pe_pass_mirrors_the_call_ticket(notify_env):
    item = armed_item(
        side="PE",
        variant="curated",
        setup_id=PE_SETUP_ID,
        trigger=25_629.2,
        breakout_level=25_648.0,
        pullback=25_640.2,
        current=gate("PASS", 12.8, "14:25"),
        option_plan=plan(side="PE", strike=25_750.0, trigger=25_629.2),
    )
    recorder = Recorder()
    nifty_notifier.check(now=NOW, payload=payload(item, spot=25_642.1), send=recorder)
    assert len(recorder.sent) == 1
    text = recorder.sent[0]
    assert "NIFTY PE · ARMED · OI PASS" in text
    assert "NIFTY 15 DEC 25750 PUT" in text
    assert "Estimated entry: 107.00-110.00" in text
    assert "Estimated TP: 138.50" in text
    assert "Estimated SL: 86.00" in text
    assert "Ready below NIFTY 25,629 — waiting for trigger" in text


def test_armed_pass_unavailable_plan_keeps_underlying_levels(notify_env):
    item = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(
            status="unavailable",
            entry=None,
            sl=None,
            tp=None,
            rr=None,
            reason="No eligible ITM contract survived the filters",
            reason_code="no_candidates",
        ),
    )
    recorder = Recorder()
    nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert len(recorder.sent) == 1
    text = recorder.sent[0]
    assert "NIFTY CE · ARMED · OI PASS" in text
    assert (
        "Option plan unavailable: No eligible ITM contract survived the filters"
        in text
    )
    # The setup alert survives, but no made-up option numbers appear.
    assert "Breakout 14:05 · 25,655.00" in text
    assert "Trigger  14:25 · 25,684.40 ↑" in text
    assert "Estimated entry" not in text
    assert "NIFTY 15 DEC" not in text


def test_block_early_then_pass_sends_exactly_one_update(notify_env):
    # 1) The legacy improving-OI warning (still BLOCK) goes out first.
    blocked = armed_item(
        frozen=True,
        current=None,
        option_plan=None,
    )
    recorder = Recorder()
    first = nifty_notifier.check(now=NOW, payload=payload(blocked), send=recorder)
    assert first["early_sent"] == 1
    assert first["armed_pass_sent"] == 0
    assert len(recorder.sent) == 1
    assert "NIFTY CE · ARMED" in recorder.sent[0]
    assert "OI PASS" not in recorder.sent[0]

    # 2) The same still-pending setup now reads a live PASS.
    passed = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    second = nifty_notifier.check(now=NOW, payload=payload(passed), send=recorder)
    assert second["armed_pass_sent"] == 1
    assert len(recorder.sent) == 2
    update = recorder.sent[1]
    assert "NIFTY CE · ARMED · OI PASS UPDATE" in update
    assert "NIFTY 15 DEC 25600 CALL" in update
    assert "Estimated entry: 107.00-110.00" in update
    assert len(_armed_pass_keys()) == 1
    # The BLOCK ticket is not re-sent as a duplicate.
    assert sum("OI PASS UPDATE" in text for text in recorder.sent) == 1

    third = nifty_notifier.check(now=NOW, payload=payload(passed), send=recorder)
    assert third["armed_pass_sent"] == 0
    assert len(recorder.sent) == 2
    assert len(_armed_pass_keys()) == 1


def test_armed_pass_without_oi_improvement_still_sends(notify_env):
    # Frozen armed diff is WORSE than breakout (3.0 vs 12.0): the legacy rule
    # would skip; the live PASS must not be hidden by it.
    item = armed_item(current=gate("PASS", 13.2, "14:25"), option_plan=plan())
    item["phase3_breakout"] = gate("BLOCK", 12.0, "14:05")
    item["phase3_armed"] = gate("BLOCK", 3.0, "14:20")
    setups = nifty_notifier.extract_early_setups(payload(item), now=NOW)
    assert len(setups) == 1
    assert setups[0]["oi_pass"] is True
    recorder = Recorder()
    result = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert result["armed_pass_sent"] == 1
    assert len(recorder.sent) == 1
    assert_armed_plan_ticket(recorder.sent[0])


def test_armed_pass_survives_old_armed_candle_age(notify_env):
    item = armed_item(
        breakout_time="09:10",
        armed_time="09:25",
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    recorder = Recorder()
    result = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert result["early_stale"] == 0
    assert result["armed_pass_stale"] == 0
    assert result["armed_pass_sent"] == 1
    assert len(recorder.sent) == 1


def test_old_pass_observation_is_not_alerted(notify_env):
    # The armed candle is old *and* the new PASS read itself is stale, so it
    # must not be presented as a fresh opportunity.
    item = armed_item(
        breakout_time="09:10",
        armed_time="09:25",
        current=gate("PASS", 13.2, "12:00"),
        option_plan=plan(),
    )
    recorder = Recorder()
    result = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert result["armed_pass_sent"] == 0
    assert result["armed_pass_stale"] == 1
    assert recorder.sent == []
    assert _armed_pass_keys() == []


def test_armed_pass_without_frozen_gates_still_sends(notify_env):
    item = armed_item(
        frozen=False,
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    setups = nifty_notifier.extract_early_setups(payload(item), now=NOW)
    assert len(setups) == 1 and setups[0]["oi_pass"] is True
    recorder = Recorder()
    result = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert result["armed_pass_sent"] == 1
    text = recorder.sent[0]
    assert_armed_plan_ticket(text)
    assert "OI now" in text
    assert "OI @ breakout" not in text
    assert "Breakout 14:05 · 25,655.00" in text


def test_armed_pass_duplicate_preference_prefers_curated(notify_env):
    auto = armed_item(
        variant="auto",
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    curated = armed_item(
        variant="curated",
        setup_id=f"CUR-{SETUP_ID}",
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    recorder = Recorder()
    result = nifty_notifier.check(
        now=NOW, payload=payload(auto, curated), send=recorder
    )
    assert result["armed_pass_sent"] == 1
    assert result["armed_pass_suppressed"].get("duplicate_prefer_curated") == 1
    assert len(recorder.sent) == 1
    assert "Curated" in recorder.sent[0]


def test_legacy_pass_ticket_is_not_reannounced_when_a_plan_appears(notify_env):
    # First poll: the legacy improvement rule already fires at a frozen PASS,
    # so the pass itself was announced (without an option plan).
    legacy_pass = armed_item()
    legacy_pass["phase3_breakout"] = gate("BLOCK", 2.1, "14:05")
    legacy_pass["phase3_armed"] = gate("PASS", 12.8, "14:20")
    recorder = Recorder()
    first = nifty_notifier.check(
        now=NOW, payload=payload(legacy_pass), send=recorder
    )
    assert first["early_sent"] == 1
    assert "NIFTY CE · ARMED" in recorder.sent[0]
    assert "OI PASS" not in recorder.sent[0]

    # Second poll: a fresh live PASS plus a plan. §8 says do not send another
    # ARMED message merely because quoting recovered; the trigger re-selects.
    with_plan = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    with_plan["phase3_breakout"] = gate("BLOCK", 2.1, "14:05")
    with_plan["phase3_armed"] = gate("PASS", 12.8, "14:20")
    second = nifty_notifier.check(
        now=NOW, payload=payload(with_plan), send=recorder
    )
    assert second["armed_pass_sent"] == 0
    assert second["armed_pass_suppressed"].get("already_announced") == 1
    assert len(recorder.sent) == 1


def test_armed_pass_marker_uses_confirmed_identity(notify_env):
    confirmed = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    preview = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    preview["id"] = "PREVIEW-ONLY-ID"
    preview["forming"] = "armed"
    preview["forming_of"] = "14:20"
    preview["observed_at"] = f"{SESSION}T14:25:40+05:30"
    recorder = Recorder()
    result = nifty_notifier.check(
        now=NOW,
        payload=payload(confirmed, preview_items=[preview]),
        send=recorder,
    )
    assert result["armed_pass_candidates"] == 1
    assert result["armed_pass_sent"] == 1
    assert len(recorder.sent) == 1
    keys = _armed_pass_keys()
    assert keys == [f"armed_pass|{SESSION}|auto|CE|{SETUP_ID}"]
    assert not any("PREVIEW-ONLY-ID" in key for key in _seen())


def test_same_poll_trigger_suppresses_armed_pass(notify_env):
    pending = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    trig = triggered_item(
        trigger_plan=plan(stage="trigger", entry=108.0, sl=87.0, tp=139.5)
    )
    trig["id"] = SETUP_ID
    preview = preview_trigger(trig)
    recorder = Recorder()
    result = nifty_notifier.check(
        now=datetime(2026, 12, 2, 14, 26, 30, tzinfo=IST),
        payload=payload(pending, preview_items=[preview]),
        send=recorder,
    )
    assert result["sent"] == 1
    assert result["armed_pass_sent"] == 0
    assert result["armed_pass_suppressed"].get("trigger_priority") == 1
    assert len(recorder.sent) == 1
    assert "TRIGGER" in recorder.sent[0]
    assert "ARMED" not in recorder.sent[0]
    assert "Entry: 108.00-111.00" in recorder.sent[0]


def test_trigger_styles_share_the_same_option_block(notify_env):
    item = triggered_item(
        trigger_plan=plan(stage="trigger", entry=108.0, sl=87.0, tp=139.5)
    )
    data = payload(
        item,
        events=[trigger_event(price=25_668.4)],
        spot=25_668.4,
    )
    trigger = nifty_notifier.extract_triggers(data, now=NOW)[0]
    assert trigger["option_plan"]["stage"] == "trigger"
    texts = {
        style: nifty_notifier.format_trigger(trigger, data, style=style)
        for style in ("c1", "c2", "c3")
    }
    shared = [
        "NIFTY 15 DEC 25600 CALL",
        "Entry: 108.00-111.00",
        "TP (est.): 139.50",
        "SL (est.): 87.00",
        "R:R 1:1.5 at reference entry",
    ]
    for style, text in texts.items():
        for chunk in shared:
            assert chunk in text, (style, chunk)
        # NIFTY trigger/gate context stays visible around the option block
        # (each style lays the gate out differently).
        assert "NIFTY CE · TRIGGER" in text
        assert "OI gate" in text
        assert "25,650" in text
        assert "14:25 IST · Auto" in text


def test_trigger_without_trigger_plan_never_reuses_armed_plan(notify_env):
    item = triggered_item(
        armed_plan=plan(),  # ARMED plan exists, trigger plan does not
        gate_name="PASS",
    )
    data = payload(item, events=[trigger_event(price=25_668.4)], spot=25_668.4)
    text = nifty_notifier.format_trigger(
        nifty_notifier.extract_triggers(data, now=NOW)[0], data
    )
    assert "Option plan unavailable: trigger option plan not captured" in text
    assert "NIFTY 15 DEC 25600 CALL" not in text
    assert "Estimated entry" not in text

    blocked = triggered_item(armed_plan=plan(), gate_name="BLOCK")
    blocked_data = payload(
        blocked, events=[trigger_event(price=25_668.4)], spot=25_668.4
    )
    blocked_text = nifty_notifier.format_trigger(
        nifty_notifier.extract_triggers(blocked_data, now=NOW)[0], blocked_data
    )
    assert "Option plan unavailable" not in blocked_text
    assert "NIFTY 15 DEC 25600 CALL" not in blocked_text


def test_entry_upper_bound_never_exceeds_entry_plus_three():
    rows = nifty_notifier.format_option_plan(
        plan(entry=100.02, sl=79.02, tp=131.52, tick_size=0.05)
    )
    assert "Estimated entry: 100.02-103.00" in rows
    upper = Decimal("103.00")
    assert upper <= Decimal("100.02") + Decimal("3")

    awkward = nifty_notifier.format_option_plan(
        plan(entry=100.01, sl=79.01, tp=131.51, tick_size=0.03)
    )
    assert "Estimated entry: 100.01-102.99" in awkward

    # Missing tick metadata falls back to the NIFTY 0.05 default.
    fallback = nifty_notifier.format_option_plan(
        plan(entry=100.0, sl=79.0, tp=131.5, tick_size=None)
    )
    assert "Estimated entry: 100.00-103.00" in fallback


def test_failed_armed_pass_send_is_retried_then_deduped(notify_env):
    item = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    recorder = Recorder(fail_first=True)
    first = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert first["ok"] is False
    assert first["armed_pass_sent"] == 0
    assert first["armed_pass_failed"] == 1
    assert first["failed_events"][0]["status"] == "failed"
    assert recorder.sent == []
    assert _armed_pass_keys() == []

    second = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert second["ok"] is True
    assert second["armed_pass_sent"] == 1
    assert len(recorder.sent) == 1
    assert len(_armed_pass_keys()) == 1

    third = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert third["armed_pass_sent"] == 0
    assert len(recorder.sent) == 1


def test_failed_armed_pass_is_not_retried_after_the_setup_triggered(notify_env):
    item = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    recorder = Recorder(fail_first=True)
    first = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert first["armed_pass_failed"] == 1
    assert _armed_pass_keys() == []

    # By the retry the setup has triggered: no ARMED PASS resurrection.
    triggered = triggered_item(
        trigger_plan=plan(stage="trigger", entry=108.0, sl=87.0, tp=139.5)
    )
    triggered["id"] = SETUP_ID
    second = nifty_notifier.check(
        now=NOW, payload=payload(triggered), send=recorder
    )
    assert second["armed_pass_sent"] == 0
    assert recorder.sent == []
    assert _armed_pass_keys() == []


@pytest.mark.parametrize("age_seconds, allowed", [(30, True), (31, False), (120, False)])
def test_selected_armed_quote_age_is_checked_at_delivery(notify_env, age_seconds, allowed):
    item = armed_item(
        current=gate("PASS", 13.2, "14:26"),
        option_plan=plan(fetched_at=NOW - timedelta(seconds=age_seconds)),
    )
    recorder = Recorder()
    result = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert result["armed_pass_sent"] == int(allowed)
    if not allowed:
        assert result["armed_pass_suppressed"]["stale_option_plan"] == 1
        assert recorder.sent == []
        assert _armed_pass_keys() == []


@pytest.mark.parametrize("stamp", [None, "bad timestamp", "2026-12-02T14:26:00"])
def test_selected_armed_plan_without_known_quote_time_is_deferred(notify_env, stamp):
    selected = plan()
    selected["quote_fetched_at"] = stamp
    selected["quote_age_s"] = 0  # Cached age/observed_at cannot establish freshness.
    item = armed_item(current=gate("PASS", 13.2, "14:26"), option_plan=selected)
    recorder = Recorder()
    result = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert result["armed_pass_suppressed"]["unknown_option_plan_age"] == 1
    assert recorder.sent == []
    assert _armed_pass_keys() == []


def test_failed_send_does_not_retry_a_stale_armed_quote(notify_env):
    item = armed_item(
        current=gate("PASS", 13.2, "14:26"), option_plan=plan(fetched_at=NOW)
    )
    recorder = Recorder(fail_first=True)
    first = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert first["armed_pass_failed"] == 1

    item["phase3_current"] = gate("PASS", 13.2, "14:28")
    retry = nifty_notifier.check(
        now=NOW + timedelta(minutes=2), payload=payload(item), send=recorder
    )
    assert retry["armed_pass_suppressed"]["stale_option_plan"] == 1
    assert recorder.sent == []
    assert _armed_pass_keys() == []


def test_armed_delivery_rechecks_clock_after_building_payload(notify_env, monkeypatch):
    item = armed_item(
        current=gate("PASS", 13.2, "14:26"), option_plan=plan(fetched_at=NOW)
    )
    moments = iter([NOW, NOW + timedelta(seconds=31)])
    monkeypatch.setattr(nifty_notifier, "ist_now", lambda: next(moments))
    recorder = Recorder()
    result = nifty_notifier.check(payload=payload(item), send=recorder)
    assert result["ok"], result
    assert result["armed_pass_suppressed"]["stale_option_plan"] == 1
    assert recorder.sent == []
    assert _armed_pass_keys() == []


def test_failed_send_retries_latest_desk_draft_and_preserves_sent_snapshot(
    notify_env, monkeypatch
):
    import pandas as pd
    from nifty_oi import OptionChain
    from nifty_three_phase import Nifty3PConfig, OI_MODE_LADDER
    from services import nifty_desk, nifty_trace

    monkeypatch.setattr(nifty_trace, "TRACE_STORE_FILE", notify_env / "traces.json")

    def poll(at, ask):
        item = armed_item(
            trigger=25_685.0, current=gate("PASS", 13.2, at.strftime("%H:%M"))
        )
        chain = OptionChain(
            expiry=EXPIRY,
            spot=25_675.0,
            rows=pd.DataFrame([{
                "strike": 25_600.0,
                "call_instrument_key": "NSE_FO|25600CE",
                "call_bid": ask - 0.5,
                "call_ask": ask,
                "call_bid_qty": 75,
                "call_ask_qty": 75,
                "call_delta": 0.7,
            }]),
            fetched_at=at,
            tick_size=0.05,
        )
        traces = {"date": SESSION, "variant": "auto", "items": [item]}
        nifty_desk._attach_option_plans(
            traces, chain=chain, session_date=at.date(), variant="auto", now=at,
            gate_cfg=Nifty3PConfig(oi_mode=OI_MODE_LADDER),
        )
        merged = nifty_trace.merge_live_traces(traces, persist=True, variant="auto")
        return payload(*merged["items"], spot=25_675.0)

    recorder = Recorder(fail_first=True)
    first_payload = poll(NOW, 100.0)
    first = nifty_notifier.check(now=NOW, payload=first_payload, send=recorder)
    assert first["armed_pass_failed"] == 1
    assert _armed_pass_keys() == []

    later = NOW + timedelta(minutes=2)
    fresh_payload = poll(later, 104.0)
    trace = fresh_payload["traces"]["items"][0]
    assert trace["option_plan_armed"]["entry"] == 107.0  # First observation only.
    assert trace["option_plan_armed_current"]["entry"] == 111.0
    sent = nifty_notifier.check(now=later, payload=fresh_payload, send=recorder)
    assert sent["armed_pass_sent"] == 1
    assert "Estimated entry: 111.00-114.00" in recorder.sent[0]
    assert "Estimated SL: 90.00" in recorder.sent[0]
    assert "Estimated TP: 142.50" in recorder.sent[0]
    saved = deepcopy(_seen()[_armed_pass_keys()[0]]["option_plan"])
    assert saved == trace["option_plan_armed_current"]

    # A restart/rebuild with other numbers cannot change the delivered record.
    again = nifty_notifier.check(
        now=later + timedelta(minutes=1),
        payload=poll(later + timedelta(minutes=1), 105.0), send=recorder,
    )
    assert again["armed_pass_sent"] == 0
    assert len(recorder.sent) == 1
    assert _seen()[_armed_pass_keys()[0]]["option_plan"] == saved


def test_current_unavailable_plan_never_falls_back_to_old_selected_plan(notify_env):
    item = armed_item(current=gate("PASS", 13.2, "14:26"), option_plan=plan())
    item["option_plan_armed_current"] = plan(
        status="unavailable", reason="No eligible contract in the current chain"
    )
    recorder = Recorder()
    result = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert result["armed_pass_sent"] == 1
    assert "Option plan unavailable: No eligible contract in the current chain" in recorder.sent[0]
    assert "Estimated entry:" not in recorder.sent[0]


@pytest.mark.parametrize("side", ["CE", "PE"])
@pytest.mark.parametrize("legacy_marker", [False, True])
def test_distance_suppression_retries_when_price_approaches_trigger(
    notify_env, side, legacy_marker
):
    trigger = 25_684.4
    direction = 1 if side == "CE" else -1
    item = armed_item(
        side=side, current=gate("PASS", 13.2, "14:26"),
        option_plan=plan(side=side, trigger=trigger),
    )
    recorder = Recorder()
    first = nifty_notifier.check(
        now=NOW, payload=payload(item, spot=trigger - direction * 40), send=recorder
    )
    assert first["armed_pass_suppressed"]["far_from_trigger"] == 1
    assert recorder.sent == []
    assert _armed_pass_keys() == []
    audits = [key for key in _seen() if key.startswith("armed_pass_deferred|")]
    assert len(audits) == 1
    assert _seen()[audits[0]]["reason"] == "far_from_trigger"

    if legacy_marker:
        # Upgrade a session where the old implementation consumed the real marker.
        state = nifty_notifier._load_state()
        seen = state["sessions"][SESSION]["seen"]
        old_key = audits[0].replace("armed_pass_deferred|", "armed_pass|", 1)
        seen[old_key] = seen.pop(audits[0])
        assert nifty_notifier._save_state(state)

    later = NOW + timedelta(minutes=1)
    item["phase3_current"] = gate("PASS", 13.2, "14:27")
    item["option_plan_armed_current"] = plan(side=side, fetched_at=later)
    second = nifty_notifier.check(
        now=later, payload=payload(item, spot=trigger - direction * 10), send=recorder
    )
    assert second["armed_pass_sent"] == 1
    assert len(recorder.sent) == 1
    assert len(_armed_pass_keys()) == 1
    again = nifty_notifier.check(
        now=later, payload=payload(item, spot=trigger - direction * 10), send=recorder
    )
    assert again["armed_pass_sent"] == 0
    assert len(recorder.sent) == 1


def test_dry_run_with_stale_armed_plan_does_not_consume_or_audit_state(notify_env):
    item = armed_item(
        current=gate("PASS", 13.2, "14:26"),
        option_plan=plan(fetched_at=NOW - timedelta(minutes=2)),
    )
    result = nifty_notifier.check(now=NOW, payload=payload(item), dry_run=True)
    assert result["armed_pass_would_send"] == 0
    assert result["armed_pass_suppressed"]["stale_option_plan"] == 1
    assert not nifty_notifier.STATE_FILE.exists()


def test_block_warning_then_distance_deferral_still_sends_one_pass_update(notify_env):
    recorder = Recorder()
    blocked = armed_item()
    first = nifty_notifier.check(now=NOW, payload=payload(blocked), send=recorder)
    assert first["early_sent"] == 1

    passed = armed_item(current=gate("PASS", 13.2, "14:26"), option_plan=plan())
    far = nifty_notifier.check(
        now=NOW, payload=payload(passed, spot=25_640), send=recorder
    )
    assert far["armed_pass_suppressed"]["far_from_trigger"] == 1
    assert _armed_pass_keys() == []

    near = nifty_notifier.check(
        now=NOW, payload=payload(passed, spot=25_675), send=recorder
    )
    assert near["armed_pass_sent"] == 1
    assert len(recorder.sent) == 2
    assert "ARMED · OI PASS UPDATE" in recorder.sent[-1]
    assert _seen()[f"early|{SESSION}|auto|CE|{SETUP_ID}"]["gate"] == "BLOCK"


def test_dry_run_renders_armed_pass_without_state(notify_env):
    item = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    recorder = Recorder()
    result = nifty_notifier.check(
        now=NOW, payload=payload(item), send=recorder, dry_run=True
    )
    assert result["dry_run"] is True
    assert result["armed_pass_candidates"] == 1
    assert result["armed_pass_sent"] == 0
    assert result["armed_pass_would_send"] == 1
    assert recorder.sent == []
    rendered = [
        record for record in result["would_send"] if record["kind"] == "armed_pass"
    ]
    assert len(rendered) == 1
    assert "Estimated entry: 107.00-110.00" in rendered[0]["text"]
    assert "NIFTY 15 DEC 25600 CALL" in rendered[0]["text"]
    assert not nifty_notifier.STATE_FILE.exists()


def test_filters_suppress_the_armed_pass(notify_env, monkeypatch):
    item = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    recorder = Recorder()

    # Side filter.
    uses_settings(monkeypatch, nifty_notify_sides=["pe"])
    result = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert result["armed_pass_sent"] == 0
    assert result["armed_pass_suppressed"].get("side_filter") == 1
    assert recorder.sent == []

    # Track filter (fresh setup identity so the earlier PASS suppression does
    # not mask this path).
    other = armed_item(
        setup_id=f"{SESSION}-CE-1405-02-25660",
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    uses_settings(monkeypatch, nifty_level_tracks=["curated"])
    result = nifty_notifier.check(now=NOW, payload=payload(other), send=recorder)
    assert result["armed_pass_sent"] == 0
    assert result["armed_pass_suppressed"].get("track_filter") == 1

    # Master early-alert switch.
    uses_settings(monkeypatch, nifty_notify_early_enabled=False)
    result = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert result["armed_pass_candidates"] == 0
    assert result["armed_pass_sent"] == 0

    # Master Telegram switch.
    uses_settings(monkeypatch, nifty_telegram_enabled=False)
    result = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert result["skipped"] == "disabled"
    assert recorder.sent == []


def test_pause_and_window_still_apply_to_armed_pass(notify_env, monkeypatch):
    item = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    recorder = Recorder()

    uses_settings(
        monkeypatch,
        nifty_notify_paused_until=(NOW + timedelta(minutes=10)).isoformat(),
    )
    paused = nifty_notifier.check(now=NOW, payload=payload(item), send=recorder)
    assert paused["skipped"] == "paused"
    assert recorder.sent == []

    uses_settings(monkeypatch)
    outside = nifty_notifier.check(
        now=datetime(2026, 12, 2, 16, 0, tzinfo=IST),
        payload=payload(item),
        send=recorder,
    )
    assert outside["skipped"] == "window_closed"
    assert recorder.sent == []


def test_pass_block_pass_oscillation_does_not_resend(notify_env):
    passed = armed_item(
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    recorder = Recorder()
    nifty_notifier.check(now=NOW, payload=payload(passed), send=recorder)
    assert len(recorder.sent) == 1

    blocked = armed_item(
        current=gate("BLOCK", 5.0, "14:26"),
        option_plan=None,
    )
    nifty_notifier.check(now=NOW, payload=payload(blocked), send=recorder)
    assert len(recorder.sent) == 1

    nifty_notifier.check(now=NOW, payload=payload(passed), send=recorder)
    assert len(recorder.sent) == 1
    assert len(_armed_pass_keys()) == 1


def test_moved_trigger_defers_the_old_estimate(notify_env):
    """Wait for a draft priced against the new trigger instead of sending history."""
    moved = armed_item(
        trigger=25_690.0,
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(),
    )
    recorder = Recorder()
    first = nifty_notifier.check(now=NOW, payload=payload(moved), send=recorder)
    assert first["armed_pass_suppressed"]["option_plan_trigger_changed"] == 1
    assert recorder.sent == []
    assert _armed_pass_keys() == []

    moved["option_plan_armed_current"] = plan(
        trigger=25_690.0, entry=111.0, sl=90.0, tp=142.5
    )
    second = nifty_notifier.check(now=NOW, payload=payload(moved), send=recorder)
    assert second["armed_pass_sent"] == 1
    assert "Estimated entry: 111.00-114.00" in recorder.sent[0]
    assert "Ready above NIFTY 25,690 — waiting for trigger" in recorder.sent[0]
    assert "Estimate for NIFTY" not in recorder.sent[0]


def test_matching_trigger_needs_no_estimate_note(notify_env):
    aligned = armed_item(
        trigger=25_684.0,
        current=gate("PASS", 13.2, "14:25"),
        option_plan=plan(trigger=25_684.0),
    )
    recorder = Recorder()
    nifty_notifier.check(now=NOW, payload=payload(aligned), send=recorder)
    assert len(recorder.sent) == 1
    assert "Estimate for NIFTY" not in recorder.sent[0]
