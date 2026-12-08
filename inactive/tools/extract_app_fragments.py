"""Extract the app.py / template / sidebar code fragments for the restore docs.

Reads the pristine copies in ``inactive/originals/`` and writes one fragment
file per deactivated block, so each feature's RESTORE.md can say exactly what
to paste back and where.

Run from the repository root:

    python inactive/tools/extract_app_fragments.py
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORIG = ROOT / "inactive" / "originals"


def take(path: Path, start: int, end: int) -> str:
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    return "".join(lines[start - 1 : end])


def write(rel: str, header: str, text: str) -> None:
    path = ROOT / "inactive" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(header.rstrip() + "\n\n" + text, encoding="utf-8")


def main() -> None:
    app = ORIG / "app.py"
    index = ORIG / "templates" / "index.html"
    sidebar = ORIG / "templates" / "partials" / "_sidebar.html"

    write(
        "_shared/fragments/app_imports.py",
        "# Reference: the import block app.py had before the split (original lines 18-49).\n"
        "# Restore only the lines a feature needs at the [inactive:imports] anchor.\n"
        "# Note: charts/backtest_service/strategies_service/labels pull in the equity\n"
        "# strategy stack — restore inactive/_shared/equity first.",
        take(app, 18, 49),
    )
    write(
        "_shared/fragments/app_render_index_original.py",
        "# Reference: the original _render_index()/ _alert_context() (lines 149-203).\n"
        "# Merge the context keys a restored page needs into the trimmed\n"
        "# _render_index() at the [inactive:index-context] anchor.",
        take(app, 149, 203),
    )
    write(
        "_shared/fragments/app_nav_entries.py",
        "# NAV entries for the deactivated workspaces (original app.py lines 66-77).\n"
        "# Add the entry for the feature being restored at the [inactive:nav] anchor;\n"
        "# nifty must stay first so unknown pages still fall back to the desk.",
        take(app, 66, 77),
    )
    write(
        "_shared/fragments/app_chart_route.py",
        "# /api/chart — shared by the deactivated alerts/backtest/journal/pnl chart\n"
        "# modals. Paste at the [inactive:chart] anchor. Needs services/charts.py\n"
        "# (inactive/_shared/services/charts.py) and the equity strategy stack.",
        take(app, 540, 578),
    )
    write(
        "_shared/fragments/index_includes.html",
        "{# Page includes removed from templates/index.html (original lines 71-80).\n"
        "   Paste the ones for the restored features at the [inactive:pages] anchor. #}",
        take(index, 71, 80),
    )
    write(
        "_shared/fragments/index_boot_keys.html",
        "{# Extra __BOOT__ keys removed from templates/index.html (original lines 25-27).\n"
        "   Restore the ones a page needs at the [inactive:boot] marker in the BOOT\n"
        "   object. BOOT.backtest is dereferenced by the template, so a restored\n"
        "   backtest page needs both the server context and this key. #}",
        take(index, 25, 27),
    )
    write(
        "_shared/fragments/index_topbar_pills.html",
        "{# Topbar pills removed from templates/index.html (original lines 54-60):\n"
        "   timeframe, engine count and last-scan pills. #}",
        take(index, 54, 60),
    )
    write(
        "alerts/fragments/app_routes.py",
        "# Watchlist / Chartink / scan / alert-history routes (original app.py lines\n"
        "# 359-537). Paste at the [inactive:alerts] anchor; restore the imports and\n"
        "# the store helpers listed in inactive/alerts/RESTORE.md first.",
        take(app, 359, 537),
    )
    write(
        "alerts/fragments/app_alert_context.py",
        "# _alert_context() (original app.py lines 149-171) built the Alerts/Command\n"
        "# Center template context. Paste at the [inactive:index-context] anchor and\n"
        "# call it from _render_index(); needs the watchlist store helpers.",
        take(app, 149, 171),
    )
    write(
        "alerts/fragments/sidebar_engine_card.html",
        "{# Engine & timeframe card removed from templates/partials/_sidebar.html\n"
        "   (original lines 39-82). Paste at the [inactive:engine-card] anchor; the\n"
        "   scanner settings API and the bindSettings() JS must be restored too. #}",
        take(sidebar, 39, 82),
    )
    write(
        "alerts/fragments/sidebar_nav_badge.html",
        "{# Alerts nav badge removed from _sidebar.html (original lines 30-32).\n"
        "   Paste back inside the nav loop at the [inactive:nav-badge] anchor. #}",
        take(sidebar, 30, 32),
    )
    write(
        "backtest/fragments/app_routes.py",
        "# Backtest routes (original app.py lines 581-596). Paste at the\n"
        "# [inactive:backtest] anchor; restore inactive/_shared/equity and\n"
        "# inactive/backtest/backtest/ first.",
        take(app, 581, 596),
    )
    write(
        "journal/fragments/app_routes.py",
        "# Trade-journal routes (original app.py lines 599-637). Paste at the\n"
        "# [inactive:journal] anchor; restore journal.py + inactive/_shared/equity first.",
        take(app, 599, 637),
    )
    write(
        "pnl/fragments/app_routes.py",
        "# Today's P&L routes (original app.py lines 640-667). Paste at the\n"
        "# [inactive:pnl] anchor; the P&L service reads the journal.",
        take(app, 640, 667),
    )
    write(
        "api-monitor/fragments/app_routes.py",
        "# API-calls-and-data monitor routes (original app.py lines 670-703). Paste at\n"
        "# the [inactive:api-monitor] anchor; api_tracker.py stays active.",
        take(app, 670, 703),
    )
    write(
        "strategies/fragments/app_routes.py",
        "# Strategy-manager routes (original app.py lines 704-731). Paste at the\n"
        "# [inactive:strategies] anchor; restore inactive/_shared/equity first.",
        take(app, 704, 731),
    )
    write(
        "theme-studio/fragments/app_theme_set.py",
        "# POST /api/theme — custom palette + appearance toggles (original app.py\n"
        "# lines 755-762). Paste at the [inactive:theme-studio] anchor; restore\n"
        "# theme_mutations.py first.",
        take(app, 755, 762),
    )
    write(
        "theme-studio/fragments/app_theme_admin.py",
        "# POST /api/theme/save|delete|reset and GET /api/theme/export (original\n"
        "# app.py lines 773-800). Paste at the [inactive:theme-studio-admin] anchor.",
        take(app, 773, 800),
    )
    write(
        "theme-studio/fragments/sidebar_theme_link.html",
        "{# Appearance link removed from _sidebar.html (original lines 84-95). Paste\n"
        "   at the [inactive:theme-mini] anchor once the Theme Studio page is back. #}",
        take(sidebar, 84, 95),
    )
    print("fragments extracted")


if __name__ == "__main__":
    main()
