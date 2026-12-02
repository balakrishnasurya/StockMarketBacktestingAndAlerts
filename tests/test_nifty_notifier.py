"""Offline tests for NIFTY Live Desk trigger notifications."""
from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta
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


BASE_NOTIFY_SETTINGS = {
    "nifty_telegram_enabled": True,
    "nifty_notify_basis": "intrabar",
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
}


@pytest.fixture
def notify_env(monkeypatch, tmp_path, isolated_state):
    monkeypatch.setattr(nifty_notifier, "STATE_FILE", tmp_path / "nifty_telegram_state.json")
    monkeypatch.setattr(
        telegram,
        "telegram_status",
        lambda: {"configured": True, "missing": [], "enabled": True},
    )
    monkeypatch.setattr(
        nifty_notifier, "load_settings", lambda: dict(BASE_NOTIFY_SETTINGS)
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
    assert "NIFTY CE · TRIGGER" in text
    assert "10:30 IST · Curated" in text


def test_two_tracks_prefer_curated_sends_one_message(notify_env):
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
    assert result["sent"] == 1
    assert len(recorder.sent) == 1
    assert "10:30 IST · Curated" in recorder.sent[0]
    assert result["suppressed"].get("duplicate_prefer_curated") == 1


def test_two_tracks_all_mode_sends_both(notify_env, monkeypatch):
    settings = dict(
        nifty_telegram_enabled=True,
        nifty_notify_basis="intrabar",
        nifty_notify_interval_minutes=1,
        nifty_notify_sides=["ce", "pe"],
        nifty_notify_gate_outcomes=["pass", "block", "unknown"],
        nifty_notify_duplicate_mode="all",
        nifty_notify_window_start="09:20",
        nifty_notify_window_end="15:05",
        nifty_notify_max_per_day=0,
        nifty_notify_cooldown_minutes=0,
        nifty_notify_style="c1",
        nifty_notify_include_footer=False,
        nifty_notify_paused_until=None,
        nifty_level_tracks=["auto", "curated"],
    )
    monkeypatch.setattr(nifty_notifier, "load_settings", lambda: dict(settings))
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
    assert "10:30 IST · Auto" in recorder.sent[0]
    assert "10:30 IST · Curated" in recorder.sent[1]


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


def test_format_trigger_renders_option_c1_ticket():
    payload = live_payload(
        events=[trigger_event()], traces=[trace_item()]
    )
    text = nifty_notifier.format_trigger(
        nifty_notifier.extract_triggers(payload)[0], payload
    )
    # Headline and footer
    assert "NIFTY CE · TRIGGER" in text
    assert "10:30 IST · Auto" in text
    # Plan rows
    assert "Entry    25,432.10" in text
    assert "Stop     25,380.00" in text
    assert "Target   25,470.00" in text
    assert "Risk     52.10 pts" in text
    assert "R:R      1:0.7" in text
    # Gate rows
    assert "OI gate  PASS" in text
    assert "Strike   25,400" in text
    assert "Diff     9.20L  (min 7.00L)" in text
    # Removed noise
    assert "Paper" not in text
    assert "Spot" not in text
    assert "Intrabar" not in text


def test_gate_block_matches_c1_mockup_values():
    payload = live_payload(
        events=[
            trigger_event("PE", "14:25", price=25_632.10, level=25_648.0)
        ],
        traces=[trace_item("PE", "14:25", entry=25_632.10, gate="BLOCK")],
    )
    trigger = nifty_notifier.extract_triggers(payload)[0]
    trigger["trace"]["phase3"] = {
        "gate": "BLOCK",
        "strike": 25_650,
        "diff": 3.41,
        "threshold": 12.0,
    }
    trigger["trace"]["paper"] = {
        "entry": 25_632.10,
        "stop": 25_649.45,
        "target": 25_606.08,
        "state": "open",
    }
    text = nifty_notifier.format_trigger(trigger, payload)
    assert "🔴 <b>NIFTY PE · TRIGGER</b>" in text
    assert "Entry    25,632.10" in text
    assert "Stop     25,649.45" in text
    assert "Target   25,606.08" in text
    assert "Risk     17.35 pts" in text
    assert "R:R      1:1.5" in text
    assert "OI gate  BLOCK" in text
    assert "Strike   25,650" in text
    assert "Diff     3.41L  (min 12.00L)" in text
    assert "14:25 IST · Auto" in text


def test_gate_block_hidden_when_gate_is_unknown():
    payload = live_payload(
        events=[trigger_event()],
        traces=[trace_item(gate="UNKNOWN")],
    )
    text = nifty_notifier.format_trigger(
        nifty_notifier.extract_triggers(payload)[0], payload
    )
    assert "OI gate" not in text
    assert "Strike" not in text
    assert "Diff" not in text
    # The plan ticket is still clean and complete.
    assert "Entry    25,432.10" in text
    assert text.count("──────────────────") == 2


def test_track_signal_plan_wins_over_paper():
    payload = live_payload(
        events=[trigger_event("CE", "10:30")],
        traces=[trace_item("CE", "10:30", paper=False)],
    )
    payload["tracks"] = {
        "enabled": ["auto"],
        "auto": {
            "signals": [
                {
                    "side": "CE",
                    "time": "10:30",
                    "entry": 25_432.1,
                    "stop": 25_400.0,
                    "target": 25_480.0,
                    "risk": 32.1,
                    "variant": "auto",
                }
            ]
        },
    }
    text = nifty_notifier.format_trigger(
        nifty_notifier.extract_triggers(payload)[0], payload
    )
    assert "Stop     25,400.00" in text
    assert "Target   25,480.00" in text
    assert "Risk     32.10 pts" in text
    assert "R:R      1:1.5" in text


def test_format_without_gate_or_plan_keeps_headline_and_footer():
    payload = live_payload(
        events=[trigger_event("PE", "11:05", price=None)],
        traces=[],
    )
    text = nifty_notifier.format_trigger(
        nifty_notifier.extract_triggers(payload)[0], payload
    )
    assert "NIFTY PE · TRIGGER" in text
    assert "11:05 IST · Auto" in text
    assert "Entry" not in text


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
    assert "OI gate  BLOCK" in recorder.sent[1]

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
    assert "NIFTY PE · TRIGGER" in recorder.sent[0]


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
    assert "NIFTY PE · TRIGGER" in text
    assert "Entry" in text
    assert "14:25 IST" in text
    desk.reload_caches()


def test_payload_error_is_reported(notify_env):
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    result = nifty_notifier.check(
        now=now, payload={"ok": False, "error": "no data"}, send=Recorder()
    )
    assert result["ok"] is False
    assert "no data" in result["error"]


def test_quiet_check_persists_last_check(notify_env):
    """S8: a trigger-less check still records ``last_check`` (+ prunes)."""
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    quiet = live_payload(events=[])

    result = nifty_notifier.check(now=now, payload=quiet, send=Recorder())
    assert result["ok"] is True
    assert result["triggers"] == 0
    assert result["sent"] == 0

    state = nifty_notifier._load_state()
    assert state["sessions"]["2026-11-29"]["last_check"] == now.isoformat()
    assert nifty_notifier.status()["last_check"] == now.isoformat()

    later = now + timedelta(minutes=2)
    nifty_notifier.check(now=later, payload=quiet, send=Recorder())
    assert nifty_notifier.status()["last_check"] == later.isoformat()


def test_quiet_check_does_not_lose_trigger_dedupe(notify_env):
    """S8: persisting quiet checks must not re-send an already-seen trigger."""
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    payload = live_payload(
        events=[trigger_event("CE", "10:30")],
        traces=[trace_item("CE", "10:30")],
    )
    recorder = Recorder()
    first = nifty_notifier.check(now=now, payload=payload, send=recorder)
    assert first["sent"] == 1

    quiet = nifty_notifier.check(
        now=now + timedelta(minutes=2),
        payload=live_payload(events=[]),
        send=recorder,
    )
    assert quiet["triggers"] == 0

    again = nifty_notifier.check(
        now=now + timedelta(minutes=3), payload=payload, send=recorder
    )
    assert again["sent"] == 0
    assert len(recorder.sent) == 1
    assert len(nifty_notifier._load_state()["sessions"]["2026-11-29"]["seen"]) == 1


def test_last_check_write_is_rate_limited(notify_env, monkeypatch):
    """S8: a quiet check only moves ``last_check`` — no rewrite within 60 s."""
    writes: list[int] = []
    original = nifty_notifier._save_state

    def counted(state):
        writes.append(1)
        return original(state)

    monkeypatch.setattr(nifty_notifier, "_save_state", counted)
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    quiet = live_payload(events=[])

    nifty_notifier.check(now=now, payload=quiet, send=Recorder())
    assert len(writes) == 1
    nifty_notifier.check(
        now=now + timedelta(seconds=20), payload=quiet, send=Recorder()
    )
    assert len(writes) == 1
    nifty_notifier.check(
        now=now + timedelta(seconds=61), payload=quiet, send=Recorder()
    )
    assert len(writes) == 2
    assert nifty_notifier.status()["last_check"] == (
        now + timedelta(seconds=61)
    ).isoformat()


def test_first_trigger_after_quiet_checks_still_seeds(notify_env):
    """S8 must not consume the first-run grace when a quiet check came first."""
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    nifty_notifier.check(now=now, payload=live_payload(events=[]), send=Recorder())

    recorder = Recorder()
    old = live_payload(events=[trigger_event("CE", "10:00", price=25_000.0)])
    later = now + timedelta(minutes=5)
    result = nifty_notifier.check(now=later, payload=old, send=recorder)
    assert result["seeded"] == 1
    assert result["sent"] == 0
    assert recorder.sent == []

    # Once a trigger-bearing check completed, later old triggers are "stale".
    stale = live_payload(
        events=[trigger_event("PE", "10:20", price=25_300.0, level=25_350.0)]
    )
    after = nifty_notifier.check(
        now=later + timedelta(minutes=6), payload=stale, send=recorder
    )
    assert after["stale"] == 1
    assert after["sent"] == 0


def test_unreadable_state_is_reported_and_not_overwritten(notify_env, caplog):
    """S1/S2: an unreadable de-dupe store aborts the check, file untouched."""
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    path = nifty_notifier.STATE_FILE
    path.write_text(
        '{"version": 2, "sessions": {"2026-11-29": ', encoding="utf-8"
    )
    before = path.read_bytes()
    recorder = Recorder()

    with caplog.at_level(logging.WARNING, logger="services.nifty_notifier"):
        result = nifty_notifier.check(
            now=now,
            payload=live_payload(events=[trigger_event()]),
            send=recorder,
        )
    assert result["ok"] is False
    assert "StateReadError" in result["error"]
    assert "unreadable" in caplog.text.lower()
    assert recorder.sent == []  # never send without knowing the dedupe state
    assert path.read_bytes() == before


def test_side_filter_suppresses_and_records(notify_env, monkeypatch):
    monkeypatch.setattr(
        nifty_notifier,
        "load_settings",
        lambda: {**BASE_NOTIFY_SETTINGS, "nifty_notify_sides": ["ce"]},
    )
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    payload = live_payload(
        events=[trigger_event("PE", "10:30", price=25_300.0, level=25_350.0)],
        traces=[trace_item("PE", "10:30", entry=25_300.0, gate="PASS")],
    )
    recorder = Recorder()
    result = nifty_notifier.check(now=now, payload=payload, send=recorder)
    assert result["sent"] == 0
    assert result["suppressed"]["side_filter"] == 1
    assert recorder.sent == []
    state = nifty_notifier._load_state()
    entry = state["sessions"]["2026-11-29"]["seen"]["2026-11-29|auto|PE|10:30"]
    assert entry["status"] == "suppressed"
    assert entry["reason"] == "side_filter"


def test_gate_filter_suppresses_blocked_trigger(notify_env, monkeypatch):
    monkeypatch.setattr(
        nifty_notifier,
        "load_settings",
        lambda: {
            **BASE_NOTIFY_SETTINGS,
            "nifty_notify_gate_outcomes": ["pass"],
        },
    )
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    payload = live_payload(
        events=[trigger_event("CE", "10:30")],
        traces=[trace_item("CE", "10:30", gate="BLOCK")],
    )
    recorder = Recorder()
    result = nifty_notifier.check(now=now, payload=payload, send=recorder)
    assert result["sent"] == 0
    assert result["suppressed"]["gate_filter"] == 1
    assert "OI gate" in nifty_notifier.format_trigger(
        nifty_notifier.extract_triggers(payload)[0], payload
    )


def test_window_closed_skips_without_sending(notify_env, monkeypatch):
    monkeypatch.setattr(
        nifty_notifier,
        "load_settings",
        lambda: {
            **BASE_NOTIFY_SETTINGS,
            "nifty_notify_window_start": "09:20",
            "nifty_notify_window_end": "10:00",
        },
    )
    recorder = Recorder()
    result = nifty_notifier.check(
        now=datetime(2026, 11, 29, 10, 36, tzinfo=IST),
        payload=live_payload(events=[trigger_event()]),
        send=recorder,
    )
    assert result["skipped"] == "window_closed"
    assert recorder.sent == []


def test_paused_skips_without_sending(notify_env, monkeypatch):
    monkeypatch.setattr(
        nifty_notifier,
        "load_settings",
        lambda: {
            **BASE_NOTIFY_SETTINGS,
            "nifty_notify_paused_until": "2026-11-29T11:00:00+05:30",
        },
    )
    recorder = Recorder()
    result = nifty_notifier.check(
        now=datetime(2026, 11, 29, 10, 36, tzinfo=IST),
        payload=live_payload(events=[trigger_event()]),
        send=recorder,
    )
    assert result["skipped"] == "paused"
    assert result["paused"] is True
    assert recorder.sent == []


def test_daily_cap_suppresses_extra_triggers(notify_env, monkeypatch):
    monkeypatch.setattr(
        nifty_notifier,
        "load_settings",
        lambda: {**BASE_NOTIFY_SETTINGS, "nifty_notify_max_per_day": 1},
    )
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    payload = live_payload(
        events=[
            trigger_event("CE", "10:30"),
            trigger_event("PE", "10:35", price=25_300.0, level=25_350.0),
        ],
        traces=[
            trace_item("CE", "10:30"),
            trace_item("PE", "10:35", entry=25_300.0),
        ],
    )
    recorder = Recorder()
    result = nifty_notifier.check(now=now, payload=payload, send=recorder)
    assert result["sent"] == 1
    assert result["suppressed"]["daily_cap"] == 1
    assert len(recorder.sent) == 1


def test_cooldown_suppresses_second_trigger(notify_env, monkeypatch):
    monkeypatch.setattr(
        nifty_notifier,
        "load_settings",
        lambda: {**BASE_NOTIFY_SETTINGS, "nifty_notify_cooldown_minutes": 5},
    )
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    payload = live_payload(
        events=[
            trigger_event("CE", "10:30"),
            trigger_event("PE", "10:35", price=25_300.0, level=25_350.0),
        ],
        traces=[
            trace_item("CE", "10:30"),
            trace_item("PE", "10:35", entry=25_300.0),
        ],
    )
    recorder = Recorder()
    result = nifty_notifier.check(now=now, payload=payload, send=recorder)
    assert result["sent"] == 1
    assert result["suppressed"]["cooldown"] == 1


def test_dry_run_does_not_send_or_write_state(notify_env):
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    payload = live_payload(
        events=[trigger_event("CE", "10:30")],
        traces=[trace_item("CE", "10:30")],
    )
    recorder = Recorder()
    result = nifty_notifier.check(
        now=now, payload=payload, send=recorder, dry_run=True
    )
    assert result["dry_run"] is True
    assert result["sent"] == 0
    assert len(result["would_send"]) == 1
    assert recorder.sent == []
    assert not nifty_notifier.STATE_FILE.exists()


def test_dry_run_works_when_notifications_disabled(notify_env, monkeypatch):
    monkeypatch.setattr(
        nifty_notifier,
        "load_settings",
        lambda: {
            **BASE_NOTIFY_SETTINGS,
            "nifty_telegram_enabled": False,
        },
    )
    monkeypatch.setattr(
        telegram,
        "telegram_status",
        lambda: {"configured": False, "missing": ["TELEGRAM_BOT_TOKEN"], "enabled": False},
    )
    payload = live_payload(
        events=[trigger_event("CE", "10:30")],
        traces=[trace_item("CE", "10:30")],
    )
    result = nifty_notifier.check(
        now=datetime(2026, 11, 29, 10, 36, tzinfo=IST),
        payload=payload,
        send=Recorder(),
        dry_run=True,
    )
    assert result["ok"] is True
    assert len(result["would_send"]) == 1


def test_c2_and_c3_gate_layouts(notify_env):
    payload = live_payload(
        events=[trigger_event("PE", "14:25", price=25_632.10)],
        traces=[trace_item("PE", "14:25", entry=25_632.10, gate="BLOCK")],
    )
    trigger = nifty_notifier.extract_triggers(payload)[0]
    trigger["trace"]["phase3"] = {
        "gate": "BLOCK",
        "strike": 25_650,
        "diff": 3.41,
        "threshold": 12.0,
    }
    c2 = nifty_notifier.format_trigger(trigger, payload, style="c2")
    c3 = nifty_notifier.format_trigger(trigger, payload, style="c3")
    assert "OI gate  BLOCK · strike 25,650" in c2
    assert "Diff     3.41L  (min 12.00L)" in c2
    assert "OI gate BLOCK · strike 25,650 · diff 3.41L (min 12.00L)" in c3


def test_footer_option_is_appended(notify_env):
    payload = live_payload(
        events=[trigger_event()],
        traces=[trace_item()],
    )
    text = nifty_notifier.format_trigger(
        nifty_notifier.extract_triggers(payload)[0], payload, footer=True
    )
    assert "Alert only — no auto-order." in text


def test_status_reports_today_activity(notify_env, monkeypatch):
    monkeypatch.setattr(
        nifty_notifier,
        "load_settings",
        lambda: {**BASE_NOTIFY_SETTINGS, "nifty_notify_sides": ["ce"]},
    )
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    payload = live_payload(
        events=[trigger_event("PE", "10:30", price=25_300.0, level=25_350.0)],
        traces=[trace_item("PE", "10:30", entry=25_300.0)],
    )
    nifty_notifier.check(now=now, payload=payload, send=Recorder())
    status = nifty_notifier.status()
    assert status["today"]["suppressed"]["side_filter"] == 1
    assert status["events"][0]["status"] == "suppressed"
    assert status["events"][0]["reason"] == "side_filter"


def test_state_write_failure_is_reported(notify_env, monkeypatch, caplog):
    """S2: a failed state write is logged and surfaced, not swallowed."""
    now = datetime(2026, 11, 29, 10, 36, tzinfo=IST)
    monkeypatch.setattr(nifty_notifier, "write_json", lambda path, data: False)

    with caplog.at_level(logging.WARNING, logger="services.nifty_notifier"):
        result = nifty_notifier.check(
            now=now,
            payload=live_payload(events=[trigger_event()]),
            send=Recorder(),
        )
    assert result["ok"] is False
    assert "Could not save notification state" in result["error"]
    assert "nifty_telegram_state.json" in caplog.text
