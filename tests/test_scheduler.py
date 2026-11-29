"""Offline tests for the notification scheduler (thread not started)."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from config import IST  # noqa: E402
from services import nifty_notifier, scheduler, telegram  # noqa: E402
from test_nifty_notifier import Recorder, live_payload, trigger_event  # noqa: E402


def now_at(hour=10, minute=36) -> datetime:
    return datetime(2026, 11, 29, hour, minute, tzinfo=IST)


@pytest.fixture
def sched_env(monkeypatch, tmp_path, isolated_state):
    monkeypatch.setattr(scheduler, "_LAST_TICK", None)
    monkeypatch.setattr(scheduler, "_LAST_RESULT", None)
    monkeypatch.setattr(
        scheduler,
        "load_settings",
        lambda: {
            "nifty_telegram_enabled": True,
            "nifty_notify_basis": "intrabar",
            "nifty_notify_interval_minutes": 1,
        },
    )
    monkeypatch.setattr(scheduler, "market_is_open", lambda now=None: True)
    monkeypatch.setattr(scheduler, "token_status", lambda: "found")
    monkeypatch.setattr(
        telegram,
        "telegram_status",
        lambda: {"configured": True, "missing": [], "enabled": True},
    )
    monkeypatch.setattr(nifty_notifier, "STATE_FILE", tmp_path / "nifty_telegram_state.json")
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


def test_market_closed_skips(sched_env, monkeypatch):
    monkeypatch.setattr(scheduler, "market_is_open", lambda now=None: False)
    result = scheduler.tick(now=now_at(), payload=live_payload(events=[trigger_event()]), send=Recorder())
    assert result["skipped"] == "market_closed"
    assert result["notified"] is None


def test_missing_token_skips(sched_env, monkeypatch):
    monkeypatch.setattr(scheduler, "token_status", lambda: "missing")
    result = scheduler.tick(now=now_at(), payload=live_payload(events=[trigger_event()]), send=Recorder())
    assert result["skipped"] == "no_token"


def test_disabled_skips(sched_env, monkeypatch):
    monkeypatch.setattr(
        scheduler,
        "load_settings",
        lambda: {
            "nifty_telegram_enabled": False,
            "nifty_notify_basis": "intrabar",
            "nifty_notify_interval_minutes": 1,
        },
    )
    result = scheduler.tick(now=now_at(), payload=live_payload(events=[trigger_event()]), send=Recorder())
    assert result["skipped"] == "disabled"


def test_tick_sends_and_respects_interval(sched_env):
    recorder = Recorder()
    payload = live_payload(events=[trigger_event("CE", "10:30")])

    first = scheduler.tick(now=now_at(10, 36), payload=payload, send=recorder)
    assert first["ok"] is True
    assert first["notified"]["sent"] == 1

    too_soon = scheduler.tick(
        now=now_at(10, 36) + timedelta(seconds=20), payload=payload, send=recorder
    )
    assert too_soon["skipped"] == "not_due"

    later_payload = live_payload(events=[trigger_event("PE", "10:35", price=25_300.0)])
    later = scheduler.tick(
        now=now_at(10, 40), payload=later_payload, send=recorder
    )
    assert later["notified"]["sent"] == 1
    assert len(recorder.sent) == 2


def test_force_bypasses_market_and_interval(sched_env, monkeypatch):
    monkeypatch.setattr(scheduler, "market_is_open", lambda now=None: False)
    recorder = Recorder()
    payload = live_payload(events=[trigger_event()])
    result = scheduler.tick(now=now_at(), payload=payload, send=recorder, force=True)
    assert result["notified"]["sent"] == 1


def test_status_shape(sched_env):
    status = scheduler.status()
    assert set(["running", "tick_seconds", "market_open", "interval_minutes", "last_tick"]).issubset(status)
    assert status["running"] is False
    assert status["interval_minutes"] == 1
