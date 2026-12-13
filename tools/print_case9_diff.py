"""Print the diff hunks from the saved compare payloads."""
import json
import sys
from pathlib import Path

for label in ("c9_reviewed_vs_current", "case9_pre_change_vs_current", "case5_full_rule"):
    data = json.loads(Path(f".backups/{label}.json").read_text(encoding="utf-8"))
    print(f"\n===== {label} =====")
    diff = data["diff"]
    print("available:", diff.get("available"), "note:", diff.get("note"), "snippet_only:", diff.get("snippet_only"))
    for item in diff.get("files") or []:
        hunks = item.get("hunks") or []
        print(f"-- {item['file']}: {len(hunks)} hunk(s), baseline_lines={item.get('baseline_lines')} current_lines={item.get('current_lines')}")
        for hunk in hunks:
            print("  ", hunk.get("header"))
            for line in hunk.get("lines") or []:
                kind = line.get("type")
                if kind in ("add", "del"):
                    prefix = "+" if kind == "add" else "-"
                    print(f"    {prefix} {line.get('text','')[:110]}")
