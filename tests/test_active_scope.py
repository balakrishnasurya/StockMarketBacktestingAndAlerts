"""Guards that keep the active project scoped to NIFTY and its three labs/desks.

If one of these fails, either a deactivated feature leaked back into the active
tree or the restore procedure in ``inactive/RESTORE.md`` was applied only
partially.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INACTIVE = ROOT / "inactive"

ACTIVE_PAGES = ["nifty", "phase2_lab", "phase3_lab", "telegram"]
INACTIVE_PAGES = [
    "command-center",
    "pnl",
    "alerts",
    "backtest",
    "journal",
    "api-monitor",
    "strategies",
    "theme",
]
MOVED_MODULES = {
    "strategies",
    "backtest",
    "scanner",
    "selection",
    "strategy_core",
    "indicators",
    "journal",
    "journal_sync",
    "pnl_basis",
    "chartink",
    "chartink_sync",
    "instruments",
    "hybrid_engine",
    "hybrid_h1_pyramid",
    "hybrid_h2_confirmation_extension",
    "hybrid_h3_aplus_confluence",
    "hybrid_h4_trend_runner",
    "hybrid_h5_adaptive_master",
    "three_candle_bullish",
    "vwap_bullish",
    "run_all",
    "run_backtest",
}
MOVED_SERVICES = {
    "dashboard_service",
    "scan",
    "charts",
    "backtest_service",
    "journal_service",
    "pnl_service",
    "api_monitor_service",
    "strategies_service",
    "labels",
}
REMOVED_ENDPOINTS = [
    "/api/watchlist",
    "/api/scan",
    "/api/alerts",
    "/api/chart",
    "/api/backtest",
    "/api/journal",
    "/api/pnl",
    "/api/api-monitor",
    "/api/strategies",
]


def _active_python_files() -> list[Path]:
    return [
        path
        for path in ROOT.rglob("*.py")
        if not path.is_relative_to(INACTIVE)
        and not path.is_relative_to(ROOT / "venv")
        and "__pycache__" not in path.parts
    ]


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module.split(".")[0])
            if node.module == "services":
                for alias in node.names:
                    found.add("services." + alias.name)
    return found


def test_nav_is_just_the_active_pages(client):
    import app as flask_app

    assert [item["id"] for item in flask_app.NAV] == ACTIVE_PAGES
    assert flask_app.NAV_IDS == set(ACTIVE_PAGES)


def test_active_modules_do_not_import_deactivated_modules():
    violations = []
    for path in _active_python_files():
        if path.name.startswith("test_") or path.parent == ROOT / "tests":
            continue
        for name in _imports(path):
            top = name.split(".")[-1] if name.startswith("services.") else name
            if name in MOVED_MODULES or top in MOVED_MODULES:
                violations.append(f"{path.name}: {name}")
            if name.startswith("services.") and top in MOVED_SERVICES:
                violations.append(f"{path.name}: {name}")
    assert not violations, violations


def test_removed_api_prefixes_return_json_404(client):
    for prefix in REMOVED_ENDPOINTS:
        response = client.get(prefix)
        assert response.status_code == 404, prefix
        assert response.get_json()["ok"] is False, prefix


def test_dashboard_js_has_no_deactivated_page_code():
    script = (ROOT / "static" / "dashboard.js").read_text(encoding="utf-8")
    for snippet in (
        "/api/scan",
        "/api/backtest",
        "/api/journal",
        "/api/pnl",
        "/api/api-monitor",
        "/api/strategies",
        "/api/watchlist",
        "/api/theme/save",
        "/api/theme/delete",
        "/api/theme/reset",
    ):
        assert snippet not in script, snippet
    for page in INACTIVE_PAGES:
        assert f"pageInit.{page}" not in script, page
        assert f"pageInit['{page}']" not in script, page


def test_kept_pages_have_their_shared_css():
    style = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
    nifty = (ROOT / "static" / "nifty.css").read_text(encoding="utf-8")
    for selector in (
        ".chart-stage",
        ".chart-loading",
        ".chart-hint",
        ".seg-btn",
        ".data-table",
        ".field",
        ".form-grid",
        ".switch-row",
        ".job-spinner",
    ):
        assert selector in style, f"style.css lost {selector}"
    for selector in (".soft-pill", ".segmented", ".nifty-chart-host", ".trace-row"):
        assert selector in nifty, f"nifty.css lost {selector}"


def test_inactive_manifest_is_complete():
    manifest_path = INACTIVE / "manifest.json"
    assert manifest_path.is_file(), "inactive/manifest.json is missing"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["active_pages"] == ACTIVE_PAGES
    assert set(manifest["features"]) == {
        "command-center",
        "alerts",
        "pnl",
        "backtest",
        "journal",
        "api-monitor",
        "strategies",
        "theme-studio",
    }
    missing = []
    for name, feature in manifest["features"].items():
        assert feature.get("description"), name
        for entry in feature.get("files", []) + feature.get("fragments", []):
            assert (INACTIVE / entry["from"]).is_file(), f"{name}: {entry['from']}"
        for entry in feature.get("tests", []):
            assert (INACTIVE / entry["from"]).is_file(), f"{name}: {entry['from']}"
        for entry in feature.get("state", []):
            # State files are runtime data and stay git-ignored (see .gitignore
            # "state/"); they exist on the machine that performed the split but
            # not in a fresh clone, so only the manifest shape is checked here.
            assert entry.get("from") and entry.get("to"), f"{name}: bad state entry"
    assert not missing, missing
    assert (INACTIVE / "RESTORE.md").is_file()
    for name in manifest["features"]:
        assert (INACTIVE / name / "RESTORE.md").is_file(), name
