"""Remove the superseded case #5 (pe_reclaim) verdict from the Phase 2 Lab log.

The reviewer revised case #5 on 2026-12-11: a PE pullback that closes above the
broken level invalidates the idea at 09:25.  The old verdict (raise the reclaim
tolerance from 40 to 50 points) must be deleted, not authored into history.
Run with the Flask app stopped.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.common import read_json, write_json

OLD_REVIEW_ID = "f6684ca1fb604fc0"
OLD_RUN_ID = "d13d45ab66504f2b"
CASE_ID = "pe_reclaim"
PATH = Path("state/phase2_lab.json")

data = read_json(PATH, {}, strict=True)
removed = [r for r in data["reviews"] if r.get("case_id") == CASE_ID]
assert len(removed) == 1, [r.get("id") for r in removed]
assert removed[0]["id"] == OLD_REVIEW_ID, removed[0]["id"]
assert removed[0]["run_id"] == OLD_RUN_ID, removed[0]["run_id"]
assert not [r for r in data["fix_records"] if r.get("case_id") == CASE_ID], "unexpected fix record"
assert f"{CASE_ID}:1" not in data.get("reviewed_expectations", {})

data["reviews"] = [r for r in data["reviews"] if r.get("case_id") != CASE_ID]
assert write_json(PATH, data), "state write failed"
print(f"removed review {OLD_REVIEW_ID}; reviews now {len(data['reviews'])}")
