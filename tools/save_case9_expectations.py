"""Save the case #9 reviewed expectation against the fresh baseline run."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab_api  # noqa: E402

run_id = Path(".backups/case9-baseline-run-id.txt").read_text().strip()

payload = {
    "case_id": "ce_invalidated",
    "revision": 1,
    "run_id": run_id,
    "note": "Case #9 revised 2026-12-11: a close through 100 invalidates at 09:25; No call.",
    "expectations": [
        {"time": "2026-11-16 09:15", "ce": "", "pe": "", "signal_ce": False, "signal_pe": False},
        {"time": "2026-11-16 09:20", "ce": "breakout", "pe": "", "signal_ce": False, "signal_pe": False},
        {"time": "2026-11-16 09:25", "ce": "invalidated", "pe": "", "signal_ce": False, "signal_pe": False},
    ],
}

result = lab_api.post("/api/phase2-lab/expectations", payload)
entry = result["expectation"]
print("saved:", entry["case_id"], entry["case_revision"], entry["run_id"])
print("fixture_hash:", entry["fixture_hash"])
print("stored rows:", json.dumps(entry["expectations"], indent=1))
