"""Record the reviewer's corrected case #9 verdict and render the agent prompt."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab_api  # noqa: E402

run_id = Path(".backups/case9-baseline-run-id.txt").read_text().strip()

review_payload = {
    "run_id": run_id,
    "verdict": "correct",
    "observed": (
        "At 09:25 the candle closes at 50.00, 50 points below the broken 100.00 level. "
        "The engine invalidates the CE setup at that candle and makes no call."
    ),
    "reason": (
        "The idea is invalid at 09:25 because it closed below 100. A close through the "
        "broken level invalidates the setup at that candle; the wick may pierce the level, "
        "but the close may not cross it. The old 50-point pre-arm buffer is retired."
    ),
    "comment_intent": (
        "Replace the case-#9 're-review pending' placeholder comments with the accepted "
        "rule: a close through the broken level invalidates the CE idea at that candle "
        "(PE mirrored); the wick may pierce the level."
    ),
}
review = lab_api.post("/api/phase2-lab/reviews", review_payload)
saved = review["review"]
print("REVIEW_ID", saved["id"])
print("verdict:", saved["verdict"], "| run:", saved["run_id"], "| case:", saved["case_id"])
print("fix status:", review["fix"]["status"], "| allowed:", review["fix"]["allowed"])
print("expectation stale:", (review.get("expectation") or {}).get("stale"))

prompt = lab_api.get(f"/api/phase2-lab/runs/{run_id}/prompt")
Path("case9_ce_invalidated_prompt.md").write_text(prompt["prompt"], encoding="utf-8", newline="\n")
print("prompt written; review_id:", prompt["review_id"])
print("baseline hashes:", prompt["baseline_hashes"])
print("current hashes:", prompt["current_hashes"])

Path(".backups/case9-review.json").write_text(json.dumps(review, indent=1), encoding="utf-8")
Path(".backups/case9-review-id.txt").write_text(saved["id"])
