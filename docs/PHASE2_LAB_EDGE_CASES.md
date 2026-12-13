# Phase 2 Lab boundary cases

Cases **17–26** extend the existing Lab catalog. All ten have been reviewed:
17, 18, 20, 21, 23, 24, 25 and 26 were accepted as correct; 19 and 22 asked
for changes. Suggested events describe what the current engine does, not the
review verdict. Cases 15 and 16 retain their numbers and review history.

Cases 17 and 18 were reviewed on revision 1. A later Lab save dropped their
explicit `brk_buf: 0.0` after the breakout-buffer default also became 0, which
bumped them to revision 2 and hid the revision-1 verdict. Both cases were
restored to revision 1 and rerun. The Lab now keeps an explicit setting even
when it equals today's default, so a future default change cannot repeat this.

| Cases | Question to review | Current engine result |
|---|---|---|
| 17, 20 | CE/PE breakout wick only touches the level; close stays on the original side. Zero breakout buffer isolates the level. | No breakout |
| 18, 21 | Wick crosses the breakout level, but the candle closes back on the original side. Zero breakout buffer. | No breakout |
| 19, 22 | Reviewed closes at 103 (CE) / 97 (PE) cross level 100 with the default breakout buffer now zero. | Breakout at 09:20; no entry yet. A close exactly on the level still is not a breakout. |
| 23 | Reviewed CE pullback whose wick touches the level exactly. | Pullback arms; a tight retest is not required under cases 6/23 |
| 24, 25 | CE/PE trigger crosses the pullback high/low on the **second** candle after the pullback. | Call triggers at 09:35 with `max_wait_trig = 0` (cases #24/#25 reviewed) |
| 26 | PE trigger wick only equals the pullback low. | No trigger; strict crossing is required (case #26 reviewed) |

The Lab evaluates completed 5-minute OHLC candles. A high or low shows that a
level was reached during a candle, but does not establish the order of moves
inside it or prove a live fill. These cases compare **wick reached level** with
**candle closed beyond level** using that available evidence. Cases 24 and 25
are especially useful for reviewing the stated next-candle entry rule: the
current engine allows a later trigger until another rule ends the setup.

The seven unreviewed cases formerly numbered **24–30** were removed as
duplicates: cases 24–26 retested the shallow-pullback decision from reviewed
case 6, and cases 27–30 were deep-wick variants of the old 40/50-point reclaim
tolerance. That tolerance is retired by the case #5 revision (a close through
the level invalidates; the wick may pierce it), so those deep-wick shapes are
now the boundary for the close rule. Restore them with close-based expectations
if that boundary needs direct coverage. The former cases 31–33 are now numbered
24–26; their stable IDs and run history are unchanged.

The exact fixtures and questions are in
[`tools/seed_phase2_lab_edges.py`](../tools/seed_phase2_lab_edges.py). From the
repository root, run `python tools/seed_phase2_lab_edges.py` to add any missing
cases; existing matching cases are left untouched. Edit a saved case in the Lab
when you want to test a different candle or expectation, then rerun and record
your verdict in its single reasoning field.
