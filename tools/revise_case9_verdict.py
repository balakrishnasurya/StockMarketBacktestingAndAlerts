"""Remove the superseded case #9 (ce_invalidated) verdict from the Phase 2 Lab log.

The reviewer re-reviewed case #9 on 2026-12-11 and accepted the close rule that
case #5 had already implemented: a close through the broken level invalidates
the CE idea at that candle.  The old verdict (raise the pre-arm buffer to 50
points) must be deleted, not authored into history.  Run with the Flask app
stopped so no request can rewrite the log mid-edit.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.common import read_json, write_json

OLD_REVIEW_ID = "fa070bcb4a91421f"
OLD_RUN_ID = "5f91760e4d1c4d5d"
CASE_ID = "ce_invalidated"
NEW_BASELINE_ID = "44877204812a49bd"
PATH = Path("state/phase2_lab.json")

data = read_json(PATH, {}, strict=True)
removed = [r for r in data["reviews"] if r.get("case_id") == CASE_ID]
assert len(removed) == 1, [r.get("id") for r in removed]
assert removed[0]["id"] == OLD_REVIEW_ID, removed[0]["id"]
assert removed[0]["run_id"] == OLD_RUN_ID, removed[0]["run_id"]
assert removed[0]["verdict"] == "change_requested", removed[0]["verdict"]
assert not [r for r in data["fix_records"] if r.get("case_id") == CASE_ID], "unexpected fix record"
# The freshly saved revision-1 expectation belongs to the new baseline run.
expectation = data.get("reviewed_expectations", {}).get(f"{CASE_ID}:1")
assert expectation, "missing the new reviewed expectation"
assert expectation.get("run_id") == NEW_BASELINE_ID, expectation.get("run_id")

data["reviews"] = [r for r in data["reviews"] if r.get("case_id") != CASE_ID]
assert write_json(PATH, data), "state write failed"
print(f"removed review {OLD_REVIEW_ID}; reviews now {len(data['reviews'])}")
