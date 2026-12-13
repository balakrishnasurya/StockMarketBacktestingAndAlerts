"""Read-only inspection helper for the case #9 revision."""
import json
from pathlib import Path

d = json.loads(Path("state/phase2_lab.json").read_text(encoding="utf-8"))

print("== case in state ==")
case = d["cases"].get("ce_invalidated")
if case is None:
    print("ce_invalidated NOT persisted in state (comes from STARTERS)")
else:
    print(json.dumps(case, ensure_ascii=False, indent=1))

print("\n== reviews for ce_invalidated ==")
for r in d["reviews"]:
    if r.get("case_id") == "ce_invalidated":
        print(json.dumps(r, ensure_ascii=False, indent=1))

print("\n== fix records for ce_invalidated ==")
for f in d["fix_records"]:
    if f.get("case_id") == "ce_invalidated":
        print(json.dumps(f, ensure_ascii=False, indent=1))

print("\n== fix records summary ==")
for f in d["fix_records"]:
    print(f.get("id"), f.get("case_id"), f.get("case_revision"), f.get("status"),
          "stale=", f.get("stale"), "final=", f.get("final_review"))

print("\n== reviewed expectations keys ==")
print(list(d["reviewed_expectations"].keys()))
for k, v in d["reviewed_expectations"].items():
    print(k, json.dumps(v, ensure_ascii=False)[:600])

print("\n== interesting runs ==")
for run_id in ("1332a76f7aa34ca1", "a8ef6a1ec8f74b1b", "f082af125d2f4d3e",
               "5f91760e4d1c4d5d", "0b48225f22c84d51"):
    run = next((r for r in d["runs"] if r.get("id") == run_id), None)
    if run is None:
        print(run_id, "MISSING")
        continue
    print(run_id, run.get("case_id"), run.get("created_at"), run.get("source", {}).get("fingerprint"),
          "call=", (run.get("result") or {}).get("call"))

print("\n== last 10 runs ==")
for r in d["runs"][-10:]:
    print(r.get("id"), r.get("case_id"), r.get("created_at"), "call=", (r.get("result") or {}).get("call"))

print("\n== case summary keys present ==")
print(sorted(case.keys()) if case else None)
