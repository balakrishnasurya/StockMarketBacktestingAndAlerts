"""Smoke-test the active app without starting the scheduler or hitting the network.

Redirects every persisted state file into a temp directory, imports the Flask
app and exercises the active routes plus a sample of deactivated ones.

Run from the repository root:

    python inactive/tools/smoke_active.py
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

tmp = Path(tempfile.mkdtemp(prefix="desk-smoke-"))

from services import nifty_levels, nifty_notifier, store, telegram, theme  # noqa: E402

store.SETTINGS_FILE = tmp / "settings.json"
theme.UI_PREFS_FILE = tmp / "ui_prefs.json"
nifty_levels.LEVELS_STORE_FILE = tmp / "nifty_levels.json"
nifty_notifier.STATE_FILE = tmp / "nifty_telegram_state.json"
telegram.LOG_FILE = tmp / "telegram_log.json"

import app as flask_app  # noqa: E402

flask_app.app.config.update(TESTING=True)
client = flask_app.app.test_client()

failures: list[str] = []


def check(method: str, path: str, expected: int, body: dict | None = None) -> None:
    response = getattr(client, method)(path, json=body) if body is not None else getattr(client, method)(path)
    status = response.status_code
    marker = "ok  " if status == expected else "FAIL"
    print(f"  {marker} {method.upper():4} {path:<32} {status} (expected {expected})")
    if status != expected:
        failures.append(f"{method.upper()} {path}: {status} != {expected}")
        return
    if path.startswith("/api/") and status != 200:
        payload = response.get_json() or {}
        if payload.get("ok") is not False:
            failures.append(f"{path}: error body is not {{'ok': false}}")


def main() -> int:
    print("Active shell:")
    check("get", "/", 200)
    check("get", "/?page=nifty", 200)
    check("get", "/?page=telegram", 200)
    check("get", "/?page=pnl", 200)  # falls back to the Nifty desk

    print("\nActive JSON API:")
    check("get", "/api/health", 200)
    check("get", "/api/settings", 200)
    check("post", "/api/settings", 200, {"nifty_level_tracks": ["auto", "curated"]})
    check("get", "/api/theme", 200)
    check("post", "/api/theme/apply", 200, {"name": "Cyber Terminal"})
    check("get", "/api/telegram/status", 200)
    check("get", "/api/nifty/replay/options", 200)
    check("get", "/api/jobs/does-not-exist", 404)

    print("\nDeactivated routes (must be JSON 404):")
    for path in (
        "/api/watchlist",
        "/api/scan",
        "/api/chart",
        "/api/backtest/context",
        "/api/journal",
        "/api/pnl",
        "/api/api-monitor",
        "/api/strategies",
        "/api/theme/export",
    ):
        check("get", path, 404)
    for path in ("/api/theme/save", "/api/theme/delete", "/api/theme/reset"):
        check("post", path, 404, {})

    print("\nShell markup:")
    html = client.get("/").data.decode("utf-8")
    for page in ("nifty", "telegram"):
        if f'id="page-{page}"' not in html:
            failures.append(f"missing page-{page}")
    for page in ("pnl", "alerts", "backtest", "journal", "api-monitor", "strategies", "theme", "command-center"):
        if f'id="page-{page}"' in html:
            failures.append(f"deactivated page-{page} still rendered")
    if "static/dashboard.js" not in html or "static/telegram.js" not in html:
        failures.append("missing script includes")

    if failures:
        print("\nFAILED:")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("\nSmoke test passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
