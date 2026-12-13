"""Remove the seven unreviewed edge cases superseded by Lab reviews 5 and 6.

Run from the repository root: ``python tools/remove_phase2_lab_duplicate_edges.py``.
The script checks exact case IDs, titles, numbers, and absence of reviews before
writing. It saves a complete state backup in the same directory first.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import phase2_lab as lab  # noqa: E402


REMOVED = (
    (24, "b42def8494d9", "Edge: CE pullback retest misses by 0.01"),
    (25, "375c40c4b63f", "Edge: PE pullback retest touches level"),
    (26, "5bd3470606da", "Edge: PE pullback retest misses by 0.01"),
    (27, "f3497d84d9a0", "Edge: CE pullback wick equals reclaim limit"),
    (28, "7236e1f060fd", "Edge: CE pullback wick exceeds reclaim limit"),
    (29, "112cae6075bb", "Edge: PE pullback wick equals reclaim limit"),
    (30, "296c2b1969bd", "Edge: PE pullback wick exceeds reclaim limit"),
)


def remove_duplicates() -> tuple[Path | None, int]:
    with lab._LOCK:
        data = lab._load()
        ids = {case_id for _, case_id, _ in REMOVED}
        present = ids & data["cases"].keys()
        if not present:
            return None, 0
        if present != ids:
            raise RuntimeError("Only some duplicate cases remain; refusing a partial cleanup.")

        catalog_ids = list(lab._catalog(data))
        for number, case_id, title in REMOVED:
            case = data["cases"][case_id]
            if case["title"] != title or catalog_ids.index(case_id) + 1 != number:
                raise RuntimeError(f"Case {number} changed; refusing to remove {case_id}.")
        for field in ("reviews", "deliveries", "fix_records", "coverage_reviews"):
            if any(item.get("case_id") in ids for item in data[field]):
                raise RuntimeError(f"A target case has {field}; refusing to remove reviewed work.")
        if any(key in ids or (isinstance(value, dict) and value.get("case_id") in ids)
               for key, value in data["reviewed_expectations"].items()):
            raise RuntimeError("A target case has a reviewed expectation.")

        backup = lab.STORE_FILE.with_name(
            f"phase2_lab.before-remove-24-30-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}.json"
        )
        with lab.STORE_FILE.open("rb") as source, backup.open("xb") as destination:
            shutil.copyfileobj(source, destination)

        data["cases"] = {key: case for key, case in data["cases"].items() if key not in ids}
        removed_runs = sum(run["case_id"] in ids for run in data["runs"])
        data["runs"] = [run for run in data["runs"] if run["case_id"] not in ids]
        lab._write(data)
        return backup, removed_runs


if __name__ == "__main__":
    backup, run_count = remove_duplicates()
    if backup:
        print(f"Removed 7 duplicate cases and {run_count} runs. Backup: {backup}")
    else:
        print("Duplicate cases already removed; no changes made.")
