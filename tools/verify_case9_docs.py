"""Mark the case #9 comment-only revision as documentation verified."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab_api  # noqa: E402

BASELINE = "44877204812a49bd"
COMPARISON = "619930942d874a4f"

payload = {
    "case_id": "ce_invalidated",
    "case_revision": 1,
    "status": "documentation_verified",
    "baseline_run_id": BASELINE,
    "comparison_run_id": COMPARISON,
    "final_review": True,
    "reviewed_lines": [
        {"file": "nifty_three_phase.py", "line": 1638},
        {"file": "nifty_three_phase.py", "line": 1758},
    ],
    "note": (
        "Comment/documentation-only revision for case #9: the close-through rule was already "
        "implemented and verified under case #5, so behavior is unchanged (No call; 09:20 "
        "breakout, 09:25 invalidated)."
    ),
    "regressions": (
        ".\\venv\\Scripts\\python.exe -m pytest tests/test_nifty_three_phase.py "
        "tests/test_phase2_lab.py tests/test_phase2_lab_review.py -q -> 133 passed"
    ),
}

result = lab_api.post("/api/phase2-lab/fix-status", payload)
fix = result["fix"]
print("status:", fix["status"], "| stale:", fix["stale"], "| stale_reason:", fix["stale_reason"])
record = result["record"]
print("record:", record["id"], record["status"])
print("verification:", json.dumps(record.get("verification"), indent=1))
Path(".backups/case9-fix-record.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
