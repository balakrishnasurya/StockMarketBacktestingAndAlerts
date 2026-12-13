"""Flask app smoke tests: the server-rendered page shell and JSON API."""
from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = ["nifty", "phase2_lab", "phase3_lab", "telegram"]
# Page ids that must no longer be part of the active shell.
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


def test_app_compiles_and_has_no_duplicate_functions():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    names = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]
    duplicates = {name: count for name, count in Counter(names).items() if count > 1}
    assert not duplicates, duplicates
    compile(source, "app.py", "exec")


def test_index_renders_every_active_section(client):
    response = client.get("/")
    assert response.status_code == 200
    html = response.data.decode("utf-8")
    for page in PAGES:
        assert f'id="page-{page}"' in html, page
    for page in INACTIVE_PAGES:
        assert f'id="page-{page}"' not in html, page
    assert "static/dashboard.js" in html
    assert "static/style.css" in html
    assert "Live Desk" in html
    assert "Telegram Alerts" in html
    assert "<title>NSE Strategy Desk" in html


def test_static_assets_are_versioned_so_caches_cannot_go_stale(client):
    """New message HTML must never render against a stale cached stylesheet."""
    html = client.get("/").data.decode("utf-8")
    assets = re.findall(r'(?:href|src)="([^"]*static/[^"]+)"', html)
    assert assets
    unversioned = [url for url in assets if "?v=" not in url]
    assert not unversioned, unversioned


def test_each_page_is_active_on_direct_load(client):
    for page in PAGES:
        response = client.get(f"/?page={page}")
        assert response.status_code == 200, page
        html = response.data.decode("utf-8")
        marker = rf'class="page[^"]*is-active[^"]*"\s+id="page-{page}"'
        assert re.search(marker, html), f"{page} did not render as the active section"


def test_inactive_pages_fall_back_to_nifty(client):
    for page in INACTIVE_PAGES:
        response = client.get(f"/?page={page}")
        assert response.status_code == 200, page
        html = response.data.decode("utf-8")
        marker = r'class="page[^"]*is-active[^"]*"\s+id="page-nifty"'
        assert re.search(marker, html), f"{page} did not fall back to the Nifty desk"


def test_health_api(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert "market" in payload and "token" in payload


def test_unknown_api_is_json_404(client):
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.get_json()["ok"] is False


def test_no_streamlit_dependency_in_app_code():
    for path in list(ROOT.glob("*.py")) + list((ROOT / "services").glob("*.py")):
        if path.name.startswith("test_"):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        assert "import streamlit" not in text, path
        assert "from streamlit" not in text, path


def test_no_order_placement_references():
    forbidden = ["place_order", "modify_order", "cancel_order", "trade_api"]
    violations = []
    for path in ROOT.rglob("*.py"):
        text_path = str(path).lower()
        if any(
            part in text_path
            for part in ("inactive", ".venv", "venv", "site-packages", "__pycache__")
        ):
            continue
        if path.name.startswith("test_"):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        for pattern in forbidden:
            if pattern in text:
                violations.append(f"{path.name}: {pattern}")
    assert not violations, violations
