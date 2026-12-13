"""Inspect the Lab compare payloads for the case #9 revision."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab_api  # noqa: E402

pairs = [
    ("c9_reviewed_vs_current", "44877204812a49bd", "619930942d874a4f"),
    ("case9_pre_change_vs_current", "f082af125d2f4d3e", "619930942d874a4f"),
    ("case5_full_rule", "0b48225f22c84d51", "511d73a0552e4d56"),
]
for label, baseline, comparison in pairs:
    data = lab_api.get(f"/api/phase2-lab/runs/{baseline}/compare/{comparison}")
    Path(f".backups/{label}.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    print(f"== {label}: {baseline} -> {comparison} ==")
    print("keys:", sorted(data.keys()))
    for item in data.get("files") or []:
        print(" file:", item.get("file"), "status:", item.get("status"),
              "hunks:", len(item.get("hunks") or []),
              "changed_lines:", item.get("changed_lines"))
        for hunk in item.get("hunks") or []:
            removed = [line for line in hunk.get("lines") or [] if line.get("kind") == "-"]
            added = [line for line in hunk.get("lines") or [] if line.get("kind") == "+"]
            if removed or added:
                print("   @", hunk.get("old_start"), "->", hunk.get("new_start"))
                for line in removed + added:
                    print("    ", line.get("kind"), line.get("text", "")[:100])
    print("behavior:", {k: data.get(k) for k in ("identical", "changed", "unchanged", "changed_files", "summary") if k in data})
