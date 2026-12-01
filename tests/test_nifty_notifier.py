"""Offline tests for NIFTY Live Desk trigger notifications."""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import IST  # noqa: E402
from services import nifty_notifier, telegram  # noqa: E402

if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))


def live_payload(
    *,
    session: str = "2026-11-29",
    basis: str = "intrabar",
    events=None,
    traces=None,
    spot: float = 25_431.5,
    pcr: float = 0.92,
    vix: float = 12.4,
) -> dict:
    return {
        "ok": True,
        "generated_at": f"{session}T10:36:00+05:30",
        "trigger": {"basis": basis, "label": basis.title()},
        "ticker": {
            "spot": spot,
            "change_pct": -0.12,
            "pcr": pcr,
            "vix": vix,
            "expiry": "2026-12-04",
        },
        "events": events or [],
        "traces": {"session_date": session, "items": traces or []},
    }


def trigger_event(
    side="CE", time="10:30", price=25_432.1, level=25_400.0, variant="auto"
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


def trace_item(
    side="CE",
    time="10:30",
    entry=25_432.1,
    gate="PASS",
    paper=True,
    variant="auto",
) -> dict:
    item = {
        "side": side,
        "variant": variant,
        "phase1": {"level": 25_400.0, "tag": "R3", "kind": "resistance"},
        "phase2": {"trigger": {"time": time, "entry": entry}},
        "phase3": {
            "gate": gate,
            "strike": 25_400,
            "diff": 9.2,
            "threshold": 7.0,
        },
    }
    if paper:
        item["paper"] = {
            "entry": entry,
            "stop": 25_380.0,
            "target": 25_470.0,
            "r": 0.32,
            "state": "open",
        }
    return item


@pytest.fixture
def notify_env(monkeypatch, tmp_path, isolated_state):
    monkeypatch.setattr(nifty_notifier, "STATE_FILE", tmp_path / "nifty_telegram_state.json")
    monkeypatch.setattr(
        telegram,
        "telegram_status",
        lambda: {"configured": True, "missing": [], "enabled": True},
    )
    monkeypatch.setattr(
        nifty_notifier,
        "load_settings",
        lambda: {
            "nifty_telegram_enabled": True,
            "nifty_notify_basis": "intrabar",
            "nifty_notify_interval_minutes": 1,
        },
    )
    return tmp_path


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


def test_extract_triggers_only_trigger_events():
    payload = live_payload(
        events=[
            {"time": "10:20", "kind": "breakout", "side": "CE", "phase": 2},
            trigger_event("CE", "10:30"),
            trigger_event("PE", "11:05", price=25_380.0, level=25_420.0),
            {"time": "11:10", "kind": "gate", "side": "CE", "phase": 3},
        ],
        traces=[trace_item("CE", "10:30")],
    )
    triggers = nifty_notifier.extract_triggers(payload)
    assert [(item["side"], item["time"]) for item in triggers] == [
        ("CE", "10:30"),
        ("PE", "11:05"),
    ]
    assert triggers[0]["trace"]["phase1"]["tag"] == "R3"


def test_extract_triggers_tags_variants_and_keys():
    payload = live_payload(
        events=[
            trigger_event("CE", "10:30", variant="auto"),
            trigger_event("CE", "10:30", variant="curated"),
        ],
        traces=[
            trace_item("CE", "10:30", variant="auto"),
            trace_item("CE", "10:30", variant="curated"),
        ],
    )
    triggers = nifty_notifier.extract_triggers(payload)
    assert [item["variant"] for item in triggers] == ["auto", "curated"]
    keys = [nifty_notifier.trigger_key(item) for item in triggers]
    assert len(set(keys)) == 2
    assert "|curated|" in keys[1]
    assert triggers[1]["trace"] is not None
    text = nifty_notifier.format_trigger(triggers[1], payload)
    assert "CURATED" in text
    assert "NIFTY CE TRIGGER" in text


def test_two_tracks_send_two_messages(notify_env):
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    payload = live_payload(
        events=[
            trigger_event("CE", "10:30", variant="auto"),
            trigger_event("CE", "10:30", variant="curated"),
        ],
        traces=[
            trace_item("CE", "10:30", variant="auto"),
            trace_item("CE", "10:30", variant="curated"),
        ],
    )
    recorder = Recorder()
    result = nifty_notifier.check(now=now, payload=payload, send=recorder)
    assert result["sent"] == 2
    assert len(recorder.sent) == 2
    assert "AUTO" in recorder.sent[0]
    assert "CURATED" in recorder.sent[1]


def test_old_trigger_is_marked_stale_not_sent(notify_env):
    now = datetime(2026, 11, 29, 11, 30, tzinfo=IST)
    first_payload = live_payload(
        events=[trigger_event("CE", "10:30")],
        traces=[trace_item("CE", "10:30")],
    )
    first = nifty_notifier.check(now=now, payload=first_payload, send=Recorder())
    assert first["sent"] == 0
    assert first["seeded"] == 1

    old_payload = live_payload(
        events=[trigger_event("PE", "10:40", price=25_300.0, level=25_350.0)],
        traces=[trace_item("PE", "10:40", entry=25_300.0)],
    )
    result = nifty_notifier.check(now=now, payload=old_payload, send=Recorder())
    assert result["stale"] == 1
    assert result["sent"] == 0


def test_format_trigger_contains_levels_and_gate():
    payload = live_payload(
        events=[trigger_event()], traces=[trace_item()]
    )
    text = nifty_notifier.format_trigger(
        nifty_notifier.extract_triggers(payload)[0], payload
    )
    assert "NIFTY CE TRIGGER" in text
    assert "25,432.10" in text
    assert "25,400.00" in text
    assert "R3" in text
    assert "OI gate PASS" in text
    assert "Paper entry" in text
    assert "Spot 25,431.50" in text
    assert "Intrabar" in text
    assert "no auto-order" in text


def test_one_message_per_trigger_and_dedupe(notify_env):
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    payload = live_payload(
        events=[
            trigger_event("CE", "10:30"),
            trigger_event("PE", "10:30", price=25_300.0, level=25_350.0),
        ],
        traces=[
            trace_item("CE", "10:30"),
            trace_item("PE", "10:30", entry=25_300.0, gate="BLOCK"),
        ],
    )
    recorder = Recorder()

    first = nifty_notifier.check(now=now, payload=payload, send=recorder)
    assert first["ok"] is True
    assert first["sent"] == 2
    assert recorder.sent[0].startswith("🟢")
    assert recorder.sent[1].startswith("🔴")
    assert "OI gate BLOCK" in recorder.sent[1]

    second = nifty_notifier.check(now=now, payload=payload, send=recorder)
    assert second["sent"] == 0
    assert second["triggers"] == 2
    assert len(recorder.sent) == 2

    state = nifty_notifier._load_state()
    assert len(state["sessions"]["2026-11-29"]["seen"]) == 2


def test_first_run_seeds_old_triggers_but_sends_recent(notify_env):
    now = datetime(2026, 11, 29, 11, 0, tzinfo=IST)
    payload = live_payload(
        events=[
            trigger_event("CE", "09:30"),
            trigger_event("PE", "10:56", price=25_300.0, level=25_350.0),
        ]
    )
    recorder = Recorder()
    result = nifty_notifier.check(now=now, payload=payload, send=recorder)

    assert result["seeded"] == 1
    assert result["sent"] == 1
    assert len(recorder.sent) == 1
    assert "PE TRIGGER" in recorder.sent[0]


def test_failed_send_is_retried_on_next_check(notify_env):
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    payload = live_payload(events=[trigger_event("CE", "10:30")])
    recorder = Recorder(fail_first=True)

    first = nifty_notifier.check(now=now, payload=payload, send=recorder)
    assert first["ok"] is False
    assert first["sent"] == 0
    assert recorder.sent == []

    second = nifty_notifier.check(now=now, payload=payload, send=recorder)
    assert second["ok"] is True
    assert second["sent"] == 1
    assert len(recorder.sent) == 1


def test_disabled_and_unconfigured_short_circuit(notify_env, monkeypatch):
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    payload = live_payload(events=[trigger_event()])

    monkeypatch.setattr(
        nifty_notifier,
        "load_settings",
        lambda: {
            "nifty_telegram_enabled": False,
            "nifty_notify_basis": "intrabar",
            "nifty_notify_interval_minutes": 1,
        },
    )
    result = nifty_notifier.check(now=now, payload=payload, send=Recorder())
    assert result["skipped"] == "disabled"

    monkeypatch.setattr(
        telegram,
        "telegram_status",
        lambda: {"configured": False, "missing": ["TELEGRAM_BOT_TOKEN"], "enabled": True},
    )
    monkeypatch.setattr(
        nifty_notifier,
        "load_settings",
        lambda: {
            "nifty_telegram_enabled": True,
            "nifty_notify_basis": "intrabar",
            "nifty_notify_interval_minutes": 1,
        },
    )
    result = nifty_notifier.check(now=now, payload=payload, send=Recorder())
    assert result["skipped"] == "not_configured"


def test_real_live_payload_exposes_an_extractable_trigger(monkeypatch, tmp_path):
    """Guard the contract with services.nifty_desk: events + traces line up."""
    import services.nifty_desk as desk
    import services.nifty_levels as levels_mod
    import services.nifty_trace as trace_mod
    from test_nifty_desk import _synthetic_days

    desk.reload_caches()
    monkeypatch.setattr(desk, "token_status", lambda: "missing")
    monkeypatch.setattr(desk, "_market_open", lambda now=None: False)
    monkeypatch.setattr(desk, "_cached_vix_close", lambda: 12.5)
    monkeypatch.setattr(trace_mod, "TRACE_STORE_FILE", tmp_path / "traces.json")
    monkeypatch.setattr(
        levels_mod, "LEVELS_STORE_FILE", tmp_path / "nifty_levels.json"
    )
    frame = _synthetic_days(days=6, seed=1)
    monkeypatch.setattr(desk, "_cached_5m", lambda: frame)

    payload = desk.live_payload(trigger_basis="intrabar")
    triggers = nifty_notifier.extract_triggers(payload)

    assert payload["ok"] is True
    assert triggers, "the synthetic late-session PE trigger should be present"
    assert triggers[0]["side"] == "PE"
    assert triggers[0]["trace"] is not None
    text = nifty_notifier.format_trigger(triggers[0], payload)
    assert "NIFTY PE TRIGGER" in text
    assert "OI gate" in text
    assert "Bar 14:25 IST" in text
    desk.reload_caches()


def test_payload_error_is_reported(notify_env):
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    result = nifty_notifier.check(
        now=now, payload={"ok": False, "error": "no data"}, send=Recorder()
    )
    assert result["ok"] is False
    assert "no data" in result["error"]
