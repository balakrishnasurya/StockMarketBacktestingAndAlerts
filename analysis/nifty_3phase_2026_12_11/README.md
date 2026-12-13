# 2026-12-11 (Friday) 12:55 CE — reproduction pack

Analysis of the recorded Friday CE trigger: why the entry (25,864.55) printed on
top of the next Phase-1 level (25,864.00), what the production rule actually
does, and what the Phase-3 OI gate used as its strike anchor.

| File | What it is |
| --- | --- |
| `replay_2026_12_11.py` | Rebuilds the frozen curated ladder, replays the bar chain (breakout 12:30 -> armed 12:50 -> trigger 12:55), the trade (+1.5R, target at 14:00) and the single-session what-ifs. Also replays the Phase-3 Lab gate with the recorded anchor (broken level -> 25,800) and the current anchor (entry -> 25,850). |
| `make_chart.py` | Renders `friday_1255_ce.png`. |
| `history_chase.py` | Full 5-min replay (current rule) and the CE performance split by "chase past the broken level" and "distance from the entry to the nearest Phase-1 level". |
| `curated_track.py` | Replays every stored curated level session (Nov 30 - Dec 11) and flags entries that landed within 10 pts of a level. |
| `half_gap_rule.py` | Tests the requested "no fresh setup above 50% of the gap to the next level" rule: prices it over the full replay, on 2026-12-11 (curated + auto ladders), shows the two re-anchor variants that would create the expected 13:20 setup, and verifies why no setup appears later that day. |
| `half_gap_rule_replacement.py` | Measures the two changes separately: how much R the 50% rule removes, and how often a refused setup actually gets a re-anchored replacement (shadow, post-hoc). |
| `friday_1255_ce.png` | Chart of the session with the level set, breakout / pullback / trigger and the trade plan. |

Run from the repo root:

```bash
python analysis/nifty_3phase_2026_12_11/replay_2026_12_11.py
python analysis/nifty_3phase_2026_12_11/make_chart.py
python analysis/nifty_3phase_2026_12_11/history_chase.py
python analysis/nifty_3phase_2026_12_11/curated_track.py
python analysis/nifty_3phase_2026_12_11/half_gap_rule.py
```

All scripts are read-only against `state/` and `data/`: no network, no order
calls, no writes outside this folder.

## Key numbers

* Phase 2: breakout bar 12:30 (close 25,790.95 > level 25,776.10), first red
  candle 12:50 (high 25,864.55) sets the trigger line, 12:55 wick 25,891.30
  triggers the CE. Entry 25,864.55, stop 25,834.55, target 25,909.55 ->
  target at 14:00, +1.5R, MAE 11.7 pts.
* The entry is 0.55 pts above the manual level 25,864.00; the 12:55 bar also
  closed above that level (25,866.50) - the first 5-min close above it.
* Phase 3, recorded run: strike nearest the broken level -> 25,800, gate PASS
  (+45.73L vs 12L). Current rule: strike nearest the entry -> 25,850; the
  captured ladder has no 25,850 row, so the gate blocks on the missing row.
  On the synthetic practice ladder 25,800 is +11L (BLOCK) and 25,850 is +16L
  (PASS) at the same 12L threshold.

## Implemented rule (2026-12-13, `#ManualReview`)

The review outcome is in the strategy and **on by default**:

* `Nifty3PConfig.gap_progress_rule = True` / `gap_progress_max = 0.75` — a fresh
  trigger is refused when the entry has covered **>= 75%** of the broken
  Phase-1 level -> next Phase-1 level gap (CE nearest above, PE nearest below).
* `Nifty3PConfig.re_anchor_on_refuse = True` — design A: the refused bar becomes
  the breakout bar of the highest level it freshly closed beyond (PE: lowest
  closed below, kept on the entry side of the refused entry), so the next
  pullback can arm the replacement setup.
* Source comments carry the `#ManualReview 2026-12-13` tag; regression tests in
  `tests/test_nifty_three_phase.py` are
  `test_gap_progress_rule_refuses_a_late_ce_entry`,
  `test_gap_progress_refusal_reanchors_the_ce_setup_to_the_next_level`,
  `test_gap_progress_refusal_reanchors_the_pe_setup_to_the_next_level`.

Post-change 2026-12-11 curated replay (`replay_2026_12_11.py`): the 12:55 CE is
refused and the replacement CE triggers at **13:05** on 25,864.00 (entry
25,877.65, stop 25,847.65, target 25,922.65 -> +1.5R at 14:05).

The numbers in the sections above are the **pre-change review evidence** (they
are what justified the rule); the scripts still run, but a replay now applies
the new defaults, so their signals and "current rule" lines describe the new
behaviour.

