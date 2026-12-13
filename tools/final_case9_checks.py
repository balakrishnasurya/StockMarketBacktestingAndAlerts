"""Final definition-of-done checks for the case #9 revision."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab_api  # noqa: E402

C9_RUN = "44877204812a49bd"
C9_CMP = "619930942d874a4f"
C5_BASE = "0b48225f22c84d51"
C5_CMP = "511d73a0552e4d56"
C9_REVIEW = "2e8bf35f12f541a4"

catalog = lab_api.get("/api/phase2-lab")
cases = {item["id"]: item for item in catalog["cases"]}

print("== case #9 catalog ==")
c9 = cases["ce_invalidated"]
print("question:", c9["question"])
print("review_status:", c9["review_status"])
print("latest_run:", c9.get("latest_run", {}).get("id") if isinstance(c9.get("latest_run"), dict) else c9.get("latest_run"))
print("fix:", json.dumps(c9.get("fix"), indent=1)[:500])

print("\n== case #5 catalog ==")
c5 = cases["pe_reclaim"]
print("review_status:", c5["review_status"])
print("fix status:", (c5.get("fix") or {}).get("status"), "stale:", (c5.get("fix") or {}).get("stale"))

print("\n== case #9 reviewed run detail ==")
detail = lab_api.get(f"/api/phase2-lab/runs/{C9_RUN}")
print("run summary:", detail["run"]["actual_summary"], "matches:", detail["run"]["suggestion_matches"])
print("review:", detail["review"]["id"], detail["review"]["verdict"])
print("fix:", detail["fix"]["status"], "stale:", detail["fix"]["stale"])
print("expectation rows:", json.dumps((detail.get("expectation") or {}).get("expectations"), ensure_ascii=False))

print("\n== compare C9 reviewed -> current ==")
compare = lab_api.get(f"/api/phase2-lab/runs/{C9_RUN}/compare/{C9_CMP}")
print("summary:", json.dumps(compare["summary"], ensure_ascii=False))
for item in compare["diff"]["files"]:
    print(" file:", item["file"], "hunks:", len(item.get("hunks") or []))
    for hunk in item.get("hunks") or []:
        for line in hunk["lines"]:
            if line.get("type") == "remove" and "re-review pending" in line.get("text", ""):
                print("   removed:", line["text"].strip())
            if line.get("type") == "add" and "case #9 (ce_invalidated" in line.get("text", ""):
                print("   added:", line["text"].strip())

print("\n== compare pre-change f082 -> current ==")
full = lab_api.get(f"/api/phase2-lab/runs/f082af125d2f4d3e/compare/{C9_CMP}")
for item in full["diff"]["files"]:
    print(" file:", item["file"], "hunks:", len(item.get("hunks") or []))

state = json.loads(Path("state/phase2_lab.json").read_text(encoding="utf-8"))
reviews9 = [r for r in state["reviews"] if r.get("case_id") == "ce_invalidated"]
print("\nstate case9 reviews:", [(r["id"], r["verdict"], r["run_id"]) for r in reviews9])
print("state case9 fix records:", [(f["id"], f["status"]) for f in state["fix_records"] if f.get("case_id") == "ce_invalidated"])
print("state expectation keys:", list(state["reviewed_expectations"].keys()))

print("\n== artifact / hash ==")
import hashlib
for name in ("nifty_three_phase.py", "services/phase2_lab.py", "ce_invalidated_review_fix.diff"):
    data = Path(name).read_bytes()
    print(name, hashlib.sha256(data).hexdigest(), len(data), "bytes")
