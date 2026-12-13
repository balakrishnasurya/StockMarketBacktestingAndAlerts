# Cases 15/16 before/after — Intrabar/Bar close removal

Generated: 2026-12-09T16:41:27.877406+05:30

Rule now: wick through the pullback high/low, entry at the crossing price, fixed **30-point stop** and **45-point target**. There is no Intrabar / Bar close selector.

## How to verify in the Lab

- **Case 15** (Decision B · CE wick, trigger-level fill): baseline ee5a4e6b5bec43db (old rule) → current fc7e4c17a6e54170 (new rule). Open the pair, select **nifty_three_phase.py** in the Diff panel, and inspect the Signal ticket for the fill change.
- **Case 16** (Decision B · PE wick, trigger-level fill): baseline 5647082d2a764288 (old rule) → current 57405995734c4d23 (new rule). Open the pair, select **nifty_three_phase.py** in the Diff panel, and inspect the Signal ticket for the fill change.

The Lab comparison table compares events and signal presence, not entry/stop/target, so it will say “no change”. The actual rule change is in the Signal ticket and the source diff.

Verified in the real Lab UI: both pairs show **Compared**, the code diff reports `5083225c → 4d9ca980` with 9 hunks, and the current Signal tickets show the new fills below. Screenshots: `case15_before_after.png`, `case16_before_after.png`.

## Case 15 — Decision B · CE wick, trigger-level fill

- Reviewer verdict: **change_requested** (restored from the decision review)
- Baseline run ee5a4e6b5bec43db at 2026-12-09T14:59:30.126680+05:30 — CE trigger at 09:30
- Current run fc7e4c17a6e54170 at 2026-12-09T16:48:42.027174+05:30 — CE trigger at 09:30
- Pair compatible: **True**

| Signal field | Baseline (old rule) | Current (new rule) |
|---|---:|---:|
| side / time | CE 09:30 | CE 09:30 |
| entry | 105.0 | **104.0** |
| stop | 96.0 | **74.0** |
| target | 118.5 | **149.0** |
| risk | 9.0 | **30.0** |

Event timeline: 09:15 CE none / 09:20 CE breakout / 09:25 CE armed / 09:30 CE trigger

Comparison summary: {"added": [], "removed": [], "signal_added": [], "signal_removed": [], "changed_candles": 0}

Source diff: 5083225c → 4d9ca980, 9 hunks (snapshot available).

## Case 16 — Decision B · PE wick, trigger-level fill

- Reviewer verdict: **change_requested** (restored from the decision review)
- Baseline run 5647082d2a764288 at 2026-12-09T15:33:30.931072+05:30 — PE trigger at 09:30
- Current run 57405995734c4d23 at 2026-12-09T16:48:01.994035+05:30 — PE trigger at 09:30
- Pair compatible: **True**

| Signal field | Baseline (old rule) | Current (new rule) |
|---|---:|---:|
| side / time | PE 09:30 | PE 09:30 |
| entry | 95.2 | **96.2** |
| stop | 104.0 | **126.2** |
| target | 82.0 | **51.2** |
| risk | 8.8 | **30.0** |

Event timeline: 09:15 PE none / 09:20 PE breakout / 09:25 PE armed / 09:30 PE trigger

Comparison summary: {"added": [], "removed": [], "signal_added": [], "signal_removed": [], "changed_candles": 0}

Source diff: 5083225c → 4d9ca980, 9 hunks (snapshot available).

## Rule summary

- `trig_buf` 1.0 → **0.0**: trigger is the pullback high/low itself.
- entry = trigger level (no close fill, no waiting).
- stop = entry ∓ **30**; target = entry ± **45** (1.5R).
- entry_timing and every Intrabar/Bar close selector/setting were removed.

Full code diff: phase2_fill_rule_removal.diff. The exact old-source → current-source diff for these two case pairs (old snapshots 5083225c/05aa17c5 → current) is in cases_15_16_rule.diff.

Case-number traceability (which change/test came from which Lab case) is in `docs/LAB_CASE_TRACEABILITY.md`.
