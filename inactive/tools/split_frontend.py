"""One-off deterministic splitter for the two monolithic frontend assets.

Reads the pristine copies in ``inactive/originals/`` and writes:

* the trimmed active file (``static/dashboard.js`` / ``static/style.css``),
  with one ``[inactive:<name>]`` anchor comment at every cut point;
* one fragment file per removed block, verbatim, under the owning feature's
  ``fragments/`` folder (or ``inactive/_shared/fragments/`` for blocks that
  more than one feature needs).

The split is a pure line-range cut: re-inserting every fragment at its anchor
reproduces the original byte for byte (checked by ``verify_split.py``).

Run from the repository root:

    python inactive/tools/split_frontend.py
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORIGINALS = ROOT / "inactive" / "originals"


# (start, end, anchor, fragment relative path) — 1-based, inclusive.
DASHBOARD_REMOVALS = [
    (378, 420, "engine-controls", "_shared/fragments/dashboard_engine_controls.js"),
    (1800, 1810, "command-center", "command-center/fragments/dashboard.js"),
    (1887, 2195, "alerts", "alerts/fragments/dashboard.js"),
    (2196, 2328, "pnl", "pnl/fragments/dashboard.js"),
    (2329, 2390, "journal", "journal/fragments/dashboard.js"),
    (2391, 2568, "backtest", "backtest/fragments/dashboard.js"),
    (2569, 2679, "api-monitor", "api-monitor/fragments/dashboard.js"),
    (2680, 2824, "strategies", "strategies/fragments/dashboard.js"),
    (3001, 3171, "theme-studio", "theme-studio/fragments/dashboard.js"),
]

# Single-line edits: (line number, replacement text without newline).
DASHBOARD_EDITS = {
    1813: "    // [inactive:engine-controls-call] bindSettings(); — restore with inactive/_shared/fragments/dashboard_engine_controls.js",
}

STYLE_REMOVALS = [
    (873, 910, "filter-pills", "_shared/fragments/style_filter_pills.css"),
    (1038, 1094, "command-center", "command-center/fragments/style.css"),
    (1095, 1112, "mini-charts", "_shared/fragments/style_mini_charts.css"),
    (1183, 1258, "alerts", "alerts/fragments/style.css"),
    (1259, 1332, "pnl", "pnl/fragments/style_part1.css"),
    (1337, 1351, "pnl-dossier", "pnl/fragments/style_part2.css"),
    (1352, 1356, "journal", "journal/fragments/style.css"),
    (1357, 1376, "backtest", "backtest/fragments/style.css"),
    (1377, 1383, "api-monitor", "api-monitor/fragments/style.css"),
    (1384, 1400, "strategies", "strategies/fragments/style.css"),
    (1401, 1451, "theme-studio", "theme-studio/fragments/style.css"),
    (1521, 1538, "details-misc", "_shared/fragments/style_details_misc.css"),
]

STYLE_EDITS: dict[int, str] = {}


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines(keepends=True)


def split(source: Path, target: Path, removals, edits, comment) -> None:
    lines = _read(source)
    total = len(lines)
    ordered = sorted(removals)
    out: list[str] = []
    index = 1
    removal_by_start = {item[0]: item for item in ordered}
    while index <= total:
        item = removal_by_start.get(index)
        if item is not None:
            start, end, anchor, fragment_rel = item
            fragment_path = ROOT / "inactive" / fragment_rel
            fragment_path.parent.mkdir(parents=True, exist_ok=True)
            fragment_path.write_text("".join(lines[start - 1 : end]), encoding="utf-8")
            out.append(comment(anchor, fragment_rel))
            index = end + 1
            continue
        if index in edits:
            out.append(edits[index] + "\n")
        else:
            out.append(lines[index - 1])
        index += 1
    target.write_text("".join(out), encoding="utf-8")


def js_comment(anchor: str, fragment_rel: str) -> str:
    return (
        f"  // [inactive:{anchor}] Block removed from the active app. "
        f"Restore from inactive/{fragment_rel} (see inactive/RESTORE.md).\n"
    )


def css_comment(anchor: str, fragment_rel: str) -> str:
    return (
        f"/* [inactive:{anchor}] Block removed from the active app. "
        f"Restore from inactive/{fragment_rel} (see inactive/RESTORE.md). */\n"
    )


def main() -> None:
    split(
        ORIGINALS / "static" / "dashboard.js",
        ROOT / "static" / "dashboard.js",
        DASHBOARD_REMOVALS,
        DASHBOARD_EDITS,
        js_comment,
    )
    split(
        ORIGINALS / "static" / "style.css",
        ROOT / "static" / "style.css",
        STYLE_REMOVALS,
        STYLE_EDITS,
        css_comment,
    )
    print("split complete")


if __name__ == "__main__":
    main()
