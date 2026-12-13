"""Refresh the case #5 (pe_reclaim) verification after the comment-only edit."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab_api  # noqa: E402

BASELINE = "0b48225f22c84d51"
COMPARISON = "511d73a0552e4d56"
NOTE = (
    "Comment-only change for the case #9 revision; the case #5 close rule and the "
    "PE arm/pre-arm invalidation behavior are unchanged."
)

common = {
    "case_id": "pe_reclaim",
    "case_revision": 1,
    "baseline_run_id": BASELINE,
    "comparison_run_id": COMPARISON,
    "note": NOTE,
}

for status in ("change_detected", "retest_passed"):
    result = lab_api.post("/api/phase2-lab/fix-status", {**common, "status": status})
    print(status, "->", result["fix"]["status"], "stale:", result["fix"]["stale"])

verified = lab_api.post("/api/phase2-lab/fix-status", {
    **common,
    "status": "verified_fixed",
    "final_review": True,
    "reviewed_lines": [
        {"file": "nifty_three_phase.py", "line": 1739},
        {"file": "nifty_three_phase.py", "line": 1745},
    ],
    "regressions": (
        ".\\venv\\Scripts\\python.exe -m pytest tests/test_nifty_three_phase.py "
        "tests/test_phase2_lab.py tests/test_phase2_lab_review.py -q -> 133 passed"
    ),
})
fix = verified["fix"]
print("verified_fixed ->", fix["status"], "stale:", fix["stale"], "reason:", fix["stale_reason"])
record = verified["record"]
print("record:", record["id"], "source_fingerprint:", record["source_fingerprint"])
print("verification hashes:", json.dumps((record.get("verification") or {}).get("source_hashes"), indent=1))
Path(".backups/case5-refresh-fix-record.json").write_text(json.dumps(verified, indent=1), encoding="utf-8")
