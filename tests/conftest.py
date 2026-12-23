"""Shared fixtures for the Flask-era test suite.

All tests are offline: network fetchers and the instrument resolver are
monkeypatched, and persistent state is redirected into ``tmp_path``.

Fixtures for the deactivated features (``synthetic_journal`` and
``weekday_range``) moved to ``inactive/_shared/fragments/conftest_fixtures.py``
— see ``inactive/RESTORE.md``.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import nifty_notifier, store, telegram  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_historical_oi(tmp_path, monkeypatch):
    """OI tests cannot touch a user's recordings/cache or call Upstox."""
    from types import SimpleNamespace
    import requests
    from services import nifty_historical_oi, nifty_option_archive

    def no_network(*args, **kwargs):
        raise requests.RequestException("network disabled in tests")

    monkeypatch.setattr(nifty_historical_oi, "CACHE_FILE", tmp_path / "historical_oi.sqlite3")
    monkeypatch.setattr(nifty_option_archive, "ARCHIVE_FILE", tmp_path / "recorded_oi.sqlite3")
    monkeypatch.setattr(nifty_historical_oi, "requests", SimpleNamespace(get=no_network, RequestException=requests.RequestException))
    nifty_historical_oi._FAILURES.clear()


@pytest.fixture
def client():
    import app as flask_app

    flask_app.app.config.update(TESTING=True)
    return flask_app.app.test_client()


@pytest.fixture
def isolated_state(tmp_path, monkeypatch):
    """Point every persisted state file at a temp directory."""
    paths = {
        "SETTINGS_FILE": tmp_path / "settings.json",
    }
    for attr, path in paths.items():
        monkeypatch.setattr(store, attr, path)
    from services import nifty_levels

    monkeypatch.setattr(nifty_levels, "LEVELS_STORE_FILE", tmp_path / "nifty_levels.json")
    monkeypatch.setattr(nifty_notifier, "STATE_FILE", tmp_path / "nifty_telegram_state.json")
    monkeypatch.setattr(telegram, "LOG_FILE", tmp_path / "telegram_log.json")
    from services import phase2_lab, phase3_lab

    monkeypatch.setattr(phase2_lab, "STORE_FILE", tmp_path / "phase2_lab.json")
    monkeypatch.setattr(phase3_lab, "STORE_FILE", tmp_path / "phase3_lab.json")
    return paths


# [inactive:fixtures] synthetic_journal / weekday_range moved to
# inactive/_shared/fragments/conftest_fixtures.py — see inactive/RESTORE.md.
