"""Read-only inspection of case #5 verification and run snapshots."""
import json
from pathlib import Path

d = json.loads(Path("state/phase2_lab.json").read_text(encoding="utf-8"))

print("== pe_reclaim reviews ==")
for r in d["reviews"]:
    if r.get("case_id") == "pe_reclaim":
        print(json.dumps({k: r.get(k) for k in ("id", "run_id", "verdict", "at", "observed", "reason")}, ensure_ascii=False, indent=1))

print("\n== pe_reclaim fix records ==")
for f in d["fix_records"]:
    if f.get("case_id") == "pe_reclaim":
        v = f.get("verification") or {}
        print(json.dumps({k: f.get(k) for k in ("id", "status", "at", "baseline_run_id", "comparison_run_id", "review_id")}, ensure_ascii=False),
              "verif_hashes=", json.dumps(v.get("source_hashes"), ensure_ascii=False),
              "lines=", [l.get("line") for l in (f.get("reviewed_lines") or [])])

print("\n== run hashes/snapshot presence ==")
snaps = d.get("source_snapshots", {})
for run_id in ("0b48225f22c84d51", "1332a76f7aa34ca1", "f082af125d2f4d3e", "5f91760e4d1c4d5d"):
    run = next((r for r in d["runs"] if r.get("id") == run_id), None)
    if not run:
        print(run_id, "MISSING RUN")
        continue
    src = run.get("source") or {}
    print(run_id, run.get("case_id"), "at=", run.get("at"), "status=", src.get("status"),
          "files=", [(f.get("file"), f.get("sha256")[:12]) for f in src.get("files") or []],
          "snapshot_keys_present=", [f.get("sha256") in snaps for f in src.get("files") or []])
    print("   summary=", run.get("actual_summary"), "matches=", run.get("suggestion_matches"))

print("\n== expectation pe_reclaim:1 ==")
print(json.dumps(d["reviewed_expectations"].get("pe_reclaim:1"), ensure_ascii=False, indent=1))
