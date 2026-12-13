"""Create case #14 revision 2 (rebuilt 09:55 close) and record the re-review.

Case #14 (pe_other_level_cooldown) was accepted on 2026-12-06 with the 09:55
pullback closing 25,640.00, below the broken 25,646.00 level, so the second
per-level cooldown setup arms and triggers at 10:00.  Case #5's close rule then
made the starter fixture inconsistent: revision 1 was re-based to 25,653.30,
which invalidates the second setup instead of arming it.

This script restores nothing in code (that is a source edit); it starts from the
restored revision-1 starter (09:55 close 25,653.30) and saves revision 2 with
the rebuilt 09:55 close 25,640.00, the two-call expected timeline, the reviewed
expectation, and the "correct" verdict.  Run with the Flask app stopped so no
request can rewrite the log mid-edit; a fresh process passes the engine guard.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services import phase2_lab as lab  # noqa: E402

CASE_ID = "pe_other_level_cooldown"

cat = lab.catalog()
case = next(c for c in cat["cases"] if c["id"] == CASE_ID)
assert case["revision"] == 1, case["revision"]
assert case["bars"][8]["close"] == 25653.30, case["bars"][8]

bars = [dict(b) for b in case["bars"]]
bars[8]["close"] = 25640.00                      # rebuilt 09:55 candle; high stays 25661.30
for bar in bars:
    bar["expected_ce"] = ""
    bar["expected_pe"] = ""
for index, kind in {1: "breakout", 2: "armed", 4: "trigger",
                    7: "breakout", 8: "armed", 9: "trigger"}.items():
    bars[index]["expected_pe"] = kind

payload = {
    "id": CASE_ID, "revision": case["revision"], "base_hash": case["content_hash"],
    "title": case["title"], "question": case["question"], "rule": case["rule"],
    "side": case["side"], "levels": case["levels"], "settings": case["settings"],
    "bars": bars,
}
saved = lab.save_case(payload)
assert saved["case"]["revision"] == 2, saved

run = lab.run_case(CASE_ID)["run"]
assert run["case_revision"] == 2
assert run["suggestion_matches"] and len(run["signals"]) == 2, run["actual_summary"]

exp = {
    "case_id": CASE_ID, "revision": 2, "run_id": run["id"],
    "note": "Case #14 revision 2 (2026-12-11): the rebuilt 09:55 close 25,640.00 restores the two-call cooldown timeline.",
    "expectations": [
        {"time": "2026-12-03 09:15", "ce": "", "pe": "",           "signal_ce": False, "signal_pe": False},
        {"time": "2026-12-03 09:20", "ce": "", "pe": "breakout",   "signal_ce": False, "signal_pe": False},
        {"time": "2026-12-03 09:25", "ce": "", "pe": "armed",      "signal_ce": False, "signal_pe": False},
        {"time": "2026-12-03 09:30", "ce": "", "pe": "",           "signal_ce": False, "signal_pe": False},
        {"time": "2026-12-03 09:35", "ce": "", "pe": "trigger",    "signal_ce": False, "signal_pe": True},
        {"time": "2026-12-03 09:40", "ce": "", "pe": "",           "signal_ce": False, "signal_pe": False},
        {"time": "2026-12-03 09:45", "ce": "", "pe": "",           "signal_ce": False, "signal_pe": False},
        {"time": "2026-12-03 09:50", "ce": "", "pe": "breakout",   "signal_ce": False, "signal_pe": False},
        {"time": "2026-12-03 09:55", "ce": "", "pe": "armed",      "signal_ce": False, "signal_pe": False},
        {"time": "2026-12-03 10:00", "ce": "", "pe": "trigger",    "signal_ce": False, "signal_pe": True},
    ],
}
lab.save_expectations(exp)

review = lab.review_run(run["id"], {
    "verdict": "correct",
    "observed": "The rebuilt 09:55 pullback closes at 25,640.00, below the broken 25,646.00 level, so the second PE setup arms and triggers at 10:00 (entry 25,622.20) while the 25,776.55 level is still cooling. Both calls appear: 09:35 and 10:00.",
    "reason": "Keep correct for the per-level cooldown rule itself: one level's five-bar cooldown must not block a separate setup on another level. The 09:55 rebuild keeps the pullback close on the correct side of the level (the wick may stay above 25,646) and restores the accepted timeline 09:20 breakout / 09:25 armed / 09:35 trigger / 09:50 breakout / 09:55 armed / 10:00 trigger. As fixtured at revision 1 today the close rule yields one call, so this is a fixture revision, not a strategy change.",
    "comment_intent": "No strategy-code comment change: the case #14 per-level cooldown comments already describe the accepted rule; revision 2 only rebuilds the 09:55 candle.",
})

result = {
    "case_id": CASE_ID,
    "saved_revision": saved["case"]["revision"],
    "saved_content_hash": saved["case"]["content_hash"],
    "run_id": run["id"],
    "run_revision": run["case_revision"],
    "actual_summary": run["actual_summary"],
    "signals": [(signal["side"], signal["time"], signal["level"],
                 signal["entry"], signal["stop"], signal["target"]) for signal in run["signals"]],
    "review_id": review["review"]["id"],
    "verdict": review["review"]["verdict"],
    "fix_status": (review.get("fix") or {}).get("status"),
    "fix_stale": (review.get("fix") or {}).get("stale"),
}
Path(".backups/case14-rev2-result.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
Path(".backups/case14-rev2-run-id.txt").write_text(run["id"])
Path(".backups/case14-rev2-review-id.txt").write_text(review["review"]["id"])

print("saved:", saved["case"]["revision"], "run:", run["id"], review["review"]["verdict"])
print("run:", run["actual_summary"], "| signals:", len(run["signals"]))
print("review:", review["review"]["id"], "| fix:", (review.get("fix") or {}).get("status"),
      "| stale:", (review.get("fix") or {}).get("stale"))
