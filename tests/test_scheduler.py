"""Offline tests for the notification scheduler (thread not started)."""
from __future__ import annotations

import logging
import sys
import threading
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

THREAD_NAME = "dsh-nifty-telegram-scheduler"


def now_at(hour=10, minute=36) -> datetime:
    return datetime(2026, 11, 29, hour, minute, tzinfo=IST)


def _scheduler_threads() -> list[threading.Thread]:
    return [
        thread
        for thread in threading.enumerate()
        if thread.name == THREAD_NAME and thread.is_alive()
    ]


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


def test_window_closed_skips(sched_env, monkeypatch):
    monkeypatch.setattr(
        scheduler,
        "load_settings",
        lambda: {
            "nifty_telegram_enabled": True,
            "nifty_notify_basis": "intrabar",
            "nifty_notify_interval_minutes": 1,
            "nifty_notify_window_start": "09:20",
            "nifty_notify_window_end": "10:00",
        },
    )
    result = scheduler.tick(
        now=now_at(10, 36), payload=live_payload(events=[trigger_event()]), send=Recorder()
    )
    assert result["skipped"] == "window_closed"


def test_paused_skips(sched_env, monkeypatch):
    monkeypatch.setattr(
        scheduler,
        "load_settings",
        lambda: {
            "nifty_telegram_enabled": True,
            "nifty_notify_basis": "intrabar",
            "nifty_notify_interval_minutes": 1,
            "nifty_notify_paused_until": "2026-11-29T11:00:00+05:30",
        },
    )
    result = scheduler.tick(
        now=now_at(10, 36), payload=live_payload(events=[trigger_event()]), send=Recorder()
    )
    assert result["skipped"] == "paused"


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


def test_bar_close_check_bypasses_normal_interval(sched_env):
    scheduler._LAST_TICK = datetime(2026, 11, 29, 10, 34, 58, tzinfo=IST)
    recorder = Recorder()
    payload = live_payload(events=[trigger_event("CE", "10:30")])
    result = scheduler.tick(
        now=datetime(2026, 11, 29, 10, 35, 5, tzinfo=IST),
        payload=payload,
        send=recorder,
    )
    assert result["notified"]["sent"] == 1
    assert len(recorder.sent) == 1


def test_bar_close_check_does_not_force_mid_bar(sched_env):
    scheduler._LAST_TICK = datetime(2026, 11, 29, 10, 36, 30, tzinfo=IST)
    result = scheduler.tick(
        now=datetime(2026, 11, 29, 10, 37, 5, tzinfo=IST),
        payload=live_payload(events=[trigger_event("CE", "10:30")]),
        send=Recorder(),
    )
    assert result["skipped"] == "not_due"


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


# ── S8: the persisted last_check drives the external --once guard ─────────


def test_quiet_check_drives_external_once_interval_guard(sched_env):
    """S8: a quiet check persists last_check, so ``--once`` is not always due."""
    at = now_at(10, 36)
    result = nifty_notifier.check(
        now=at, payload=live_payload(events=[]), send=Recorder()
    )
    assert result["ok"] is True
    assert result["triggers"] == 0

    # An external `--once` process has no in-memory _LAST_TICK: it starts from
    # the persisted last_check, so a recent quiet check must not re-run.
    too_soon = scheduler.tick(
        now=at + timedelta(seconds=20),
        payload=live_payload(events=[]),
        send=Recorder(),
    )
    assert too_soon["skipped"] == "not_due"
    assert too_soon["notified"] is None

    later = scheduler.tick(
        now=at + timedelta(seconds=61),
        payload=live_payload(events=[]),
        send=Recorder(),
    )
    assert later["skipped"] == ""
    assert later["notified"]["triggers"] == 0


# ── S11: NIFTY_SCHEDULER env switch ──────────────────────────────────────


@pytest.fixture
def scheduler_threads(monkeypatch):
    """Isolate the module-level thread state and drain any leftover thread."""
    monkeypatch.setattr(scheduler, "_THREAD", None)
    monkeypatch.setattr(scheduler, "_STARTED", False)
    monkeypatch.setattr(scheduler, "_STOP", threading.Event())
    yield
    scheduler.stop(timeout=5.0)


def _fast_tick(monkeypatch):
    monkeypatch.setattr(
        scheduler,
        "tick",
        lambda **kwargs: {"ok": True, "skipped": "", "at": None, "notified": None},
    )


@pytest.mark.parametrize("value", ["off", "OFF", " off ", "0", "false", "no"])
def test_env_switch_disables_inproc_scheduler(
    scheduler_threads, monkeypatch, caplog, value
):
    _fast_tick(monkeypatch)
    monkeypatch.setenv("NIFTY_SCHEDULER", value)

    with caplog.at_level(logging.WARNING):
        started = scheduler.start()

    assert started is False
    assert _scheduler_threads() == []
    assert scheduler.status()["running"] is False
    assert scheduler.status()["mode"] == "off"
    assert "in-process scheduler disabled" in caplog.text


def test_env_switch_defaults_to_inproc(scheduler_threads, monkeypatch):
    _fast_tick(monkeypatch)
    monkeypatch.delenv("NIFTY_SCHEDULER", raising=False)

    assert scheduler.start() is True
    assert scheduler.status()["running"] is True
    assert scheduler.status()["mode"] == "inproc"
    assert scheduler.start() is False  # idempotent while the loop is alive
    assert len(_scheduler_threads()) == 1
    assert scheduler.stop(timeout=5.0) is True


def test_unknown_env_value_falls_back_to_inproc(
    scheduler_threads, monkeypatch, caplog
):
    _fast_tick(monkeypatch)
    monkeypatch.setenv("NIFTY_SCHEDULER", "sometimes")

    with caplog.at_level(logging.WARNING):
        assert scheduler.start() is True
    assert "Unknown NIFTY_SCHEDULER" in caplog.text
    assert scheduler.stop(timeout=5.0) is True


# ── S12: stop() timeout + start() must not resurrect the old loop ─────────


def test_timed_out_stop_does_not_resurrect_the_loop(
    scheduler_threads, monkeypatch
):
    """S12: a failed stop keeps the old loop; start() must not add a second."""
    monkeypatch.setattr(scheduler, "TICK_SECONDS", 0.05)
    monkeypatch.setattr(scheduler, "RESTART_JOIN_SECONDS", 0.2)
    entered = threading.Event()
    release = threading.Event()

    def slow_tick(**kwargs):
        entered.set()
        release.wait(5.0)
        return {"ok": True, "skipped": "", "at": None, "notified": None}

    monkeypatch.setattr(scheduler, "tick", slow_tick)
    assert scheduler.start() is True
    assert entered.wait(2.0)
    assert len(_scheduler_threads()) == 1

    try:
        assert scheduler.stop(timeout=0.01) is False
        # The old loop is still inside its tick: do not spawn a second one.
        assert scheduler.start() is False
        assert len(_scheduler_threads()) == 1
    finally:
        release.set()

    # Once the old loop has exited, start() is single again.
    assert scheduler.stop(timeout=5.0) is True
    assert scheduler.start() is True
    assert len(_scheduler_threads()) == 1
    assert scheduler.stop(timeout=5.0) is True


def test_stop_then_start_keeps_one_thread(scheduler_threads, monkeypatch):
    monkeypatch.setattr(scheduler, "TICK_SECONDS", 0.05)
    _fast_tick(monkeypatch)

    assert scheduler.start() is True
    assert scheduler.stop(timeout=5.0) is True
    assert scheduler.start() is True
    assert len(_scheduler_threads()) == 1
    assert scheduler.stop(timeout=5.0) is True
    assert scheduler.stop(timeout=5.0) is True  # idempotent
