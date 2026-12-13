"""Run the case #9 / case #5 comparison runs on the current engine."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab_api  # noqa: E402

results = {}
for case_id, label in (("ce_invalidated", "case9"), ("pe_reclaim", "case5")):
    response = lab_api.post("/api/phase2-lab/run", {"case_id": case_id})
    run = response["run"]
    results[label] = run
    print(f"== {case_id} ==")
    print("id:", run["id"], "at:", run["at"])
    print("summary:", run["actual_summary"], "matches:", run["suggestion_matches"])
    print("hashes:", {f["file"]: f["sha256"] for f in run["source"]["files"]})
    for step in run["steps"]:
        print(" ", step["bar"]["time"], "CE", [e["kind"] for e in step["events"]["ce"]],
              "PE", [e["kind"] for e in step["events"]["pe"]])
    print("signals:", [(s["side"], s["time"]) for s in run["signals"]])
    Path(f".backups/{label}-comparison-run.json").write_text(json.dumps(run, indent=1), encoding="utf-8")
    Path(f".backups/{label}-comparison-run-id.txt").write_text(run["id"])

print(json.dumps({k: v["id"] for k, v in results.items()}))
