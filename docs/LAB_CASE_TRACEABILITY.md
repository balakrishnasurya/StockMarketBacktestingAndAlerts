# Lab case traceability

This file records which Lab case drove each rule/test change, so a later reader
can trace a condition or regression test back to its originating review.

## Originating reviewed cases

| Lab case | Case ID | Rev | Title | Review | Baseline run | Latest current run |
|---|---|---|---|---|---|---|
| **3** | `ce_wick` | 1 | CE: wick without close | `change_requested`, 2026-12-06, review `d88af49a213c42af` | `438e9e6d7b4f40e1` (No call) | `2aae95cec3c24eb2` (new rule) |
| **4** | `pe_wick` | 1 | PE: wick without close | `change_requested`, 2026-12-06, review `62fa08a47f2849b6` | `8faa3ee222144ff6` (No call) | `afd895c0ad3d4fef` — **predates the fill-rule change; rerun before comparing** |
| **5** | `pe_reclaim` | 1 | PE: pullback closes above the broken level | `change_requested`, 2026-12-11, review `320054eb2bc847c6` | `0b48225f22c84d51` (PE trigger at 09:30) | `1332a76f7aa34ca1` (No call; invalidated at 09:25) — **verified fixed** |
| **6** | `ce_retest` | 1 | CE: required retest is missed | `change_requested`, 2026-12-06, review `56d380cca29548ce` | `fcc68bf221df4b3d` (No call) | `35dbc383216e4426` (arms CE at 09:25; no call) — compared with the baseline |
| **7** | `ce_rearm` | 1 | CE: lower pullback high | `correct`, 2026-12-06, review `b774ffb3586b44bf` | `13eef0a31d6a43a3` (CE trigger at 09:35) | `1a821d68743641a7` (CE trigger at 09:35; accepted unchanged) |
| **8** | `ce_expiry` | 1 | CE: pullback never arrives | `correct`, 2026-12-06, review `eaed185f9d974656` | `53d83733fa874cf3` (No call) | — (rerun pending) |
| **9** | `ce_invalidated` | 1 | CE: failed breakout | `correct`, 2026-12-11, review `2e8bf35f12f541a4` | `44877204812a49bd` (No call; invalidated at 09:25) | `619930942d874a4f` (No call; invalidated at 09:25) — comment-only revision, behavior unchanged |
| **10** | `ce_exact_buffer` | 1 | CE: break above the pullback high | `change_requested`, 2026-12-08, review `75ea468d228f467d` | `cfa0a69c4c22454f` (No call) | `9ce25080138548c2` (CE trigger at 09:30) — compared with the baseline |
| **11** | `ce_outside_session` | 1 | CE: late-session trigger | `change_requested`, 2026-12-08, review `bce69f4cee214315` | `e272106e146948a1` (No call) | — (rerun pending) |
| **12** | `ce_two_levels` | 1 | CE: two crossed levels | `correct`, 2026-12-08, review `108c463b820c4543` | `4988d83e8d9a4cc3` (CE trigger at 09:30) | — (rerun pending) |
| **13** | `ce_cooldown` | 1 | CE: same-level cooldown | `correct`, 2026-12-06, review `a0bfa9bac73a43be` | `b6af290cc1de4be1` (CE trigger at 09:30) | — (rerun pending) |
| **14** | `pe_other_level_cooldown` | 2 | PE: other level stays eligible | `correct`, 2026-12-11, review `561d2f39012042af` (earlier revision-1 verdict `57c19446030e47f7`, 2026-12-06, kept in history) | `b5dbae9dd048472b` (revision 1 accepted: PE trigger at 09:35 + 10:00) | `3bbef33cfadf4677` (PE trigger at 09:35 + 10:00). Revision 1 was restored to its reviewed fixture (09:55 close 25,653.30): under the case-#5 close rule it invalidates at 09:55 and yields one call (evidence run `4695c22796be495c`: PE trigger at 09:35; would be `change_requested` as fixtured). Revision 2 rebuilds the 09:55 close to 25,640.00 (high 25,661.30) and restores the accepted two-call timeline. |
| **15** | `6b828d493ecb` | 2 | Decision B · CE wick, trigger-level fill | `change_requested`, 2026-12-09, review `162849192d554c02` | `ee5a4e6b5bec43db` (entry 105.0, structural stop) | `fc7e4c17a6e54170` (entry 104.0, stop 74.0, target 149.0) |
| **16** | `b4ac290657d9` | 2 | Decision B · PE wick, trigger-level fill | `change_requested`, 2026-12-09, review `a03deda7f1c54019` | `5647082d2a764288` (entry 95.2, structural stop) | `57405995734c4d23` (entry 96.2, stop 126.2, target 51.2) |
| **17** | `7d45d13a8b0d` | 1 | Edge: CE wick touches breakout level | `correct`, 2026-12-10, review `5c4a4fcf8a924af1` | `4e0c954994814eb6` (No call) | `f3f8f77616bf4d47` (No call; compared with the baseline) |
| **18** | `e15e4f2c695a` | 1 | Edge: CE wick crosses breakout level, close stays below | `correct`, 2026-12-10, review `98d46ad3440045f2` | `ff8e983a59fe4696` (No call) | `8d523ab0920d4d49` (No call; compared with the baseline) |
| **19** | `1d72a4d759a6` | 1 | Edge: CE close equals buffered breakout threshold | `change_requested`, 2026-12-10, review `00102aecefa24f3d` | `be0e3bff97e1485b` (No call) | — (rerun pending; now CE breakout at 09:20) |
| **20** | `b6990bcbb2c0` | 1 | Edge: PE wick touches breakout level | `correct`, 2026-12-10, review `e3ea9ff97cb94145` | `e6d65828b45e41a7` (No call) | `708320c0dc964484` (No call; accepted unchanged) |
| **21** | `213d1743acb5` | 1 | Edge: PE wick crosses breakout level, close stays above | `correct`, 2026-12-10, review `66f07f85bbb94270` | `fd362df4f7b347cd` (No call) | `f71dd150a9db4716` (No call; accepted unchanged) |
| **22** | `eb2276445ab2` | 1 | Edge: PE close equals buffered breakout threshold | `change_requested`, 2026-12-10, review `251d5525ec154ee2` | `bca8643c4e7e4c50` (No call) | — (rerun pending; now PE breakout at 09:20) |
| **23** | `0a25640921e6` | 1 | Edge: CE pullback retest touches level | `correct`, 2026-12-10, review `c164986851fb4c02` | `4e27eb030cdd46ba` (No call) | `db728f752b8a430e` (No call; accepted unchanged) |
| **24** | `3060d781efb1` | 1 | Edge: CE trigger arrives one candle late | `correct`, 2026-12-10, review `a3c6e5c0b0204081` | `eccda2a48e864804` (CE trigger at 09:35) | `cf3b5d574f774ace` (CE trigger at 09:35; accepted unchanged) |
| **25** | `db5308a5423b` | 1 | Edge: PE trigger arrives one candle late | `correct`, 2026-12-10, review `5027e58ebba74185` | `66c42349263843e4` (PE trigger at 09:35) | `66c42349263843e4` (PE trigger at 09:35; accepted unchanged) |
| **26** | `0c4ed35e0d82` | 1 | Edge: PE trigger wick equals pullback low | `correct`, 2026-12-10, review `08cb49176c6c4f88` | `06f79a6616e34a9f` (No call) | — (rerun pending; accepted unchanged) |

Review wording:

- Cases 3/4 asked for the wick to be the trigger without a confirming close.
- Case 5 was revised on 2026-12-11: a PE pullback may wick above the broken
  level but must not close above it; a close back above the level invalidates
  the idea at 09:25 (CE mirrored). This retired the earlier 40→50-point reclaim
  tolerance.
- Case 6 asked that a shallow pullback above the level still arm CE: a tight
  1-point retest is not required, so the retest gate was removed (PE mirrored).
- Case 23 confirmed the removed retest gate for an exact-touch pullback: with
  the legacy `require_retest`/`retest_dist` settings the red pullback whose low
  touches the level still arms (settings retained only for older saved cases; no
  code change; comment and regression test only).
- Cases 24/25 accepted the delayed trigger (CE/PE): the first post-pullback
  candle may not cross the pullback high/low, and a later wick cross still
  triggers while `max_wait_trig = 0` (no code change; comment and regression
  test only).
- Case 26 accepted the trigger strictness: a wick that only equals the pullback
  low is not a PE trigger — the wick must move strictly beyond the pullback
  high/low (no code change; comment and regression test only).
- Case 7 accepted the existing re-arm rule: a second lower-high red pullback
  trails the trigger line down to its high while the setup stays the same
  breakout (no code change; comment and regression test only).
- Case 8 accepted the existing pullback-wait expiry: a breakout with no
  qualifying pullback expires after `max_wait_pb` bars and makes no call
  (no code change; comment and regression test only).
- Case 9 originally asked for the pre-arm invalidation buffer to rise from 5 to
  at least 50 points. It was re-reviewed on 2026-12-11 and accepted the close
  rule: the idea is invalid at 09:25 because it closed below 100; a close
  through the broken level invalidates before arming (PE mirrored). Comment and
  documentation only; behavior unchanged.
- Case 10 asked for no +1 trigger buffer: the CE call should be valid as soon
  as price breaks above the pullback candle's high. That rule was already in
  effect from the cases 15/16 decision (`trig_buf = 0`, wick trigger); the
  starter case was restored to its reviewed revision-1 fixture so the Lab rerun
  can pair with its baseline and show the trigger being added.
- Case 11 asked to extend the active session to 09:20–15:15 IST so a 15:05
  trigger still produces the call (a 15:15 trigger remains outside; PE mirrors
  the same window).
- Case 12 accepted the existing multi-level selection: when one candle closes
  beyond several eligible levels, the highest (latest) CE level owns the setup
  (no code change; comment and regression test only).
- Case 13 accepted the existing 5-bar per-level cooldown: after a confirmed CE
  call the level ignores a fresh breakout for five bars, then scans again
  (no code change; comment and regression test only).
- Case 14 accepted the existing per-level cooldown independence: the 25,776.55
  PE call's five-bar cooldown does not block the 25,646 setup at 09:50
  (no code change; comment and strengthened regression test only). Revision 1
  was restored to its reviewed fixture (09:55 close 25,653.30); under the
  case #5 close rule that close invalidates the second setup and makes one call
  (run `4695c22796be495c`; would be change_requested as fixtured). Revision 2
  (2026-12-11, review `561d2f39012042af`) rebuilds the 09:55 close to 25,640.00
  (high 25,661.30) and restores the accepted two-call timeline; the earlier
  revision-1 verdict `57c19446030e47f7` stays in history.
- Cases 15/16 asked to enter at the crossing price with no trigger buffer, a
  fixed 30-point stop and a fixed 45-point target; that decision also removed
  the Intrabar / Bar close choice globally. The 2026-12-10 replays of cases
  15/16's change requests confirmed the rule is already in effect (CE entry
  104.00 / stop 74.00 / target 149.00; PE entry 96.20 / stop 126.20 / target
  51.20 on the reviewed fixtures); no further code change was needed, only the
  stable-ID comments and regression coverage below.
- Case 17 accepted the breakout strictness: a wick that only touches the level
  is not a breakout — the candle must close strictly above `level + brk_buf`
  (Lab edge case; no code change; comment and regression test only).
- Case 18 confirmed the same strictness for a wick that crosses the level but
  closes below it: only a strictly-above close is a breakout (no code change;
  comment and regression test only).
- Case 19 removed the default 3-point breakout buffer (`brk_buf` 3.0 → 0.0):
  a directional close strictly above (CE) / below (PE) the level is a breakout,
  while equality at the level still is not (PE mirrored).
- Case 20 accepted the PE breakout strictness: a wick that only touches the
  level is not a breakdown — the candle must close strictly below
  `level - brk_buf` (no code change; comment and regression test only).
- Case 21 confirmed the same strictness for a wick that crosses the level but
  closes above it: only a strictly-below close is a PE breakout (no code change;
  comment and regression test only).
- Case 22 requested the same no-buffer rule on the PE side: a clear close below
  the level (97.00 vs 100.00) is a breakdown. The default `brk_buf = 0.0` from
  case 19 already implements it, so only the PE comment, regression tests and
  traceability were added.

## Change → Lab case → tests

The 2026-12-11 follow-up to cases 5/9 also applies the broken-level close
boundary after arming. The old `inval_buf` allowance no longer permits a close
through the broken level while waiting for a trigger; it still applies to the
separate pullback-extreme check. Equality and unrestricted wicks remain valid.
`test_armed_setup_invalidates_on_any_close_through_the_level` covers CE/PE
invalid closes followed by a would-be trigger, including nondefault buffers;
`test_armed_pullback_keeps_equality_and_unrestricted_wicks` covers the valid
re-arm boundaries. Cases 19/22 keep their reviewed 103/97 OHLC fixtures and
verdicts; their current suggested events and questions now reflect the approved
zero-buffer breakout rule, with historical run snapshots left intact.

| Change | Case(s) | Production location | Regression tests |
|---|---|---|---|
| Wick is the trigger; no close confirmation | 3 (CE), 4 (PE mirror) | `nifty_three_phase.py` CE/PE trigger blocks | `test_ce_wick_review_case_triggers_at_crossing_price`, `test_pe_wick_review_case_triggers_at_crossing_price`, `test_wick_break_triggers_at_crossing_price`, `test_wick_breach_logged_when_colour_filter_rejects`, `test_wick_breach_kept_when_same_bar_expires` |
| No trigger buffer (`trig_buf` 1.0 → 0.0; trigger is pullback high/low) | 15 (CE), 16 (PE) | `Nifty3PConfig.trig_buf`, `trigger_level` in both trigger blocks | same wick tests above; `test_wick_cases_trigger_at_the_crossing_price` (Lab) |
| Pullback close rule: wick depth unrestricted, close must stay on the broken side; a close through the level invalidates (retires `pb_tol`/`pb_close_tol`) | 5 (PE, revised 2026-12-11; CE mirrored) | CE/PE pullback arm, pre-arm invalidation and re-arm branches in `simulate_patterns`; `Nifty3PConfig.pb_tol` / `pre_arm_inval_buf` deprecated; Lab `RULES`, anchors, `_explain` and starter #5/#9/#14 | `test_pe_pullback_closing_above_the_level_invalidates`, `test_pe_reclaim_review_case_rejects_a_close_back_above_the_level`, `test_pullback_wick_depth_is_unrestricted_but_the_close_is_not`, `test_pullback_close_boundary_at_the_level`; `test_pe_reclaim_case_timeline_invalidates_on_the_close` (Lab) |
| Pullback retest gate removed (`require_retest`/`retest_dist` become legacy no-ops) | 6 (CE reviewed) and 23 (exact-touch pullback) | CE/PE pullback arm blocks in `simulate_patterns`; `Nifty3PConfig.require_retest` / `retest_dist` deprecated; Lab `LEGACY_PARAMETERS`, anchors and code checks | `test_ce_retest_review_case_arms_without_a_tight_retest`, `test_retest_setting_no_longer_gates_ce_or_pe_arming`, `test_ce_pullback_retest_edge_case_arms_on_an_exact_level_touch`; `test_ce_retest_case_arms_a_shallow_pullback_without_a_retest`, `test_edge_ce_retest_touch_case_arms_on_an_exact_level_touch` (Lab) |
| Accepted CE re-arm behavior (no code change): a second lower-high red pullback trails the trigger line | 7 (CE only; PE mirror untouched and not reviewed) | CE state-2 re-arm branch in `simulate_patterns`; a case-numbered comment only | `test_ce_rearm_review_case_trails_trigger_to_the_lower_high`; `test_ce_rearm_case_trails_the_trigger_line_to_the_lower_high` (Lab) |
| Accepted CE expiry behavior (no code change): a breakout expires after `max_wait_pb` bars without a qualifying pullback | 8 (CE only; PE mirror untouched and not reviewed) | CE state-1 `wait_pullback` branch in `simulate_patterns`; a case-numbered comment only | `test_ce_expiry_review_case_expires_after_the_pullback_wait`; `test_ce_expiry_case_expires_after_the_pullback_wait` (Lab) |
| Accepted delayed trigger (no code change): with `max_wait_trig = 0` the first post-pullback candle may not cross, and a later wick cross still triggers | 24 (CE) and 25 (PE mirror) | `Nifty3PConfig.max_wait_trig = 0`; `ce_in_trig_window` / `pe_in_trig_window` in `simulate_patterns`; a case-numbered comment only | `test_ce_trigger_edge_case_late_cross_triggers_with_unlimited_wait`, `test_pe_trigger_edge_case_late_cross_triggers_with_unlimited_wait`; `test_edge_ce_trigger_late_case_triggers_on_the_next_cross`, `test_edge_pe_trigger_late_case_triggers_on_the_next_cross` (Lab) |
| Accepted trigger strictness (no code change): a wick that only equals the pullback high/low is not a trigger — it must move strictly beyond | 26 (PE reviewed; CE mirrors the strict-greater-than check) | CE/PE trigger blocks in `simulate_patterns` (`wick_break = bar_high > trigger_level` / `bar_low < trigger_level`); a case-numbered comment only | `test_pe_trigger_edge_case_exact_touch_does_not_trigger`; `test_edge_pe_trigger_touch_case_does_not_trigger` (Lab) |
| Pre-arm invalidation: any close through the broken level invalidates; the 50-point buffer is retired (case #9 revised 2026-12-11: correct) | 9 (CE reviewed; PE mirrored; buffer retired by case #5) | CE/PE state-1 invalidation branches in `simulate_patterns`; `Nifty3PConfig.pre_arm_inval_buf` deprecated; Lab anchors and settings | `test_ce_invalidated_review_case_invalidates_on_a_close_through_the_level`, `test_breakout_invalidation`; `test_ce_invalidated_case_invalidates_at_the_close` (Lab) |
| Wick above the pullback high triggers with **no +1 buffer** (already in effect from cases 15/16; case 10 confirmed it and the starter fixture was restored to the reviewed one) | 10 (CE reviewed; PE mirror already covered by case 16) | `Nifty3PConfig.trig_buf = 0.0`; `wick_break = bar_high > trigger_level` in the CE trigger block; Lab starter case #10 bars/expectation | `test_ce_exact_buffer_review_case_triggers_above_the_pullback_high`; `test_ce_exact_buffer_case_triggers_above_the_pullback_high` (Lab) |
| Active session extended to 09:20–15:15 IST (`trade_session` 0920-1500 → 0920-1515); a 15:05 trigger fires, 15:15 stays outside | 11 (CE reviewed; PE mirrors the same window) | `Nifty3PConfig.trade_session`; trigger `session_ok` gate in `simulate_patterns`; Lab starter case #11 expectation | `test_ce_outside_session_review_case_triggers_inside_the_extended_window`; `test_ce_outside_session_case_triggers_inside_the_extended_window` (Lab) |
| Accepted CE multi-level selection (no code change): one candle closing beyond several eligible levels arms the highest level | 12 (CE only; the PE mirror selects the lowest level and was not reviewed) | `_find_break_up` selection in `simulate_patterns`; a case-numbered comment only | `test_ce_two_levels_review_case_selects_the_highest_level`; `test_ce_two_levels_case_selects_the_highest_level` (Lab) |
| Accepted 5-bar per-level cooldown (no code change): a confirmed call makes that level ignore a fresh breakout for five bars, then it scans again | 13 (CE reviewed; PE shares the same per-level cooldown code) | `Nifty3PConfig.cooldown_bars = 5`; mark/eligible/scan in `simulate_patterns`; the existing cooldown comment now cites case #13 | `test_ce_cooldown_review_case_keeps_the_five_bar_level_cooldown`; `test_ce_cooldown_case_keeps_the_five_bar_level_cooldown` (Lab) |
| Accepted per-level cooldown independence (no code change): a 5-bar cooldown on one level does not block a new setup on another level | 14 (PE reviewed; CE shares the same per-level cooldown code) | `Nifty3PConfig.cooldown_bars = 5`; `_eligible_levels` / `ce_cool` / `pe_cool` in `simulate_patterns`; the existing cooldown comment now cites case #14; revision 1 restored to its reviewed fixture and the case moved to revision 2 with the 09:55 close 25,640.00, re-reviewed `correct` on 2026-12-11 | `test_per_level_cooldown_keeps_a_second_level_alive`; `test_pe_other_level_cooldown_case_revision_1_shows_the_close_rule`, `test_pe_other_level_cooldown_case_revision_2_restores_both_calls` (Lab) |
| Accepted CE breakout strictness (no code change): a wick touching or crossing the level does not start a breakout — the close must be strictly above `level + brk_buf` | 17, 18 (CE edge; the PE mirror uses the same strict-cross logic) | `_find_break_up` cross condition in `simulate_patterns`; a case-numbered comment only | `test_ce_breakout_edge_case_requires_a_close_beyond_the_level`, `test_ce_breakout_edge_case_wick_cross_with_close_below_does_not_break_out`; `test_edge_ce_wick_touch_case_does_not_break_out`, `test_edge_ce_wick_cross_case_does_not_break_out` (Lab) |
| Default breakout buffer removed (`brk_buf` 3.0 → 0.0): a directional close strictly beyond the level starts the breakout; equality at the level is still excluded; explicit overrides honored | 19 (CE) and 22 (PE mirror) | `Nifty3PConfig.brk_buf`; `_find_break_up` / `_find_break_down` cross conditions; Lab settings default + JS fallback; seed edge cases 19/22 updated | `test_ce_breakout_edge_case_default_buffer_is_zero`, `test_pe_breakout_edge_case_default_buffer_is_zero`; `test_edge_ce_buffered_threshold_case_breaks_out_with_zero_buffer`, `test_edge_pe_buffered_threshold_case_breaks_out_with_zero_buffer` (Lab) |
| Accepted PE breakout strictness (no code change): a wick touching or crossing the level does not start a breakdown — the close must be strictly below `level - brk_buf` | 20, 21 (PE edge; the CE mirror is covered by cases 17/18) | `_find_break_down` cross condition in `simulate_patterns`; a case-numbered comment only | `test_pe_breakout_edge_case_requires_a_close_below_the_level`, `test_pe_breakout_edge_case_wick_cross_with_close_above_does_not_break_out`; `test_edge_pe_wick_touch_case_does_not_break_out`, `test_edge_pe_wick_cross_case_does_not_break_out` (Lab) |
| Explicit settings equal to today's default are preserved across saves (cases 17/18 repair) | 17, 18 (also protects 20, 21, 24, 25) | `collectCase` in `static/phase2_lab.js`; carry-forward in `save_case` (`services/phase2_lab.py`) | `test_saving_case_keeps_an_explicit_setting_equal_to_the_current_default` |
| Stale Lab tab cannot overwrite a changed starter case and hide its verdict | case 9 repair; applies to all cases | `_case_content_hash` and save check in `services/phase2_lab.py`; save-route base-hash requirement in `app.py`; `base_hash` round-trip in `static/phase2_lab.js` | `test_save_case_rejects_a_stale_page_hash`, `test_save_route_requires_the_current_page_hash_for_an_existing_case` |
| Entry = crossing price; close-fill deleted | 15, 16 | `entry = trigger_level`; `Signal.entry_timing` removed | `test_wick_break_triggers_at_crossing_price`, both reviewed-case tests, `test_wick_cases_trigger_at_the_crossing_price` |
| Fixed 30-point stop / 45-point target (1.5R) | 15, 16 | `Nifty3PConfig.stop_pts`, `rr_target`; stop/target in both trigger blocks | `test_ce_pattern_signal_and_target`, `test_pe_pattern_signal_and_target`, both reviewed-case tests |
| Remove Intrabar / Bar close selector, `entry_timing`, `nifty_notify_basis`, API/trace fields | 15, 16 decision | `services/nifty_desk.py`, `services/nifty_notifier.py`, `app.py`, `services/store.py`, `services/telegram_service.py`, `services/nifty_trace.py`, `static/dashboard.js`, `static/telegram.js`, templates | `test_replay_honours_the_oi_threshold`, `test_live_payload_has_no_fill_basis_selector`, preview tests, trace migration tests, route/UI/settings tests |
| Lab case `basis` field/editor/prompt removal; source anchors now wick/entry/stop/target | 15, 16 decision | `services/phase2_lab.py`, `static/phase2_lab.js`, `templates/partials/phase2_lab.html` | `test_wick_cases_trigger_at_the_crossing_price`, `test_review_log_maps_case_candles_to_source_lines`, source-drawer test |
| Restore cases 15/16 for verification | 15, 16 | Lab state only (not code) | `cases_15_16_before_after.md`, `case15_before_after.png`, `case16_before_after.png` |

## Key regression tests by file

- `tests/test_nifty_three_phase.py`
  - `test_wick_break_triggers_at_crossing_price` — cases 4/16 (PE fill).
  - `test_ce_wick_review_case_triggers_at_crossing_price` — cases 3/15.
  - `test_pe_wick_review_case_triggers_at_crossing_price` — cases 4/16.
  - `test_wick_breach_logged_when_colour_filter_rejects`, `test_wick_breach_kept_when_same_bar_expires` — case 3/15.
  - `test_ce_pattern_signal_and_target`, `test_pe_pattern_signal_and_target` — fill rule from cases 15/16.
  - `test_pe_pullback_closing_above_the_level_invalidates` — case 5 (PE): a close above the level rejects the pullback.
  - `test_pe_reclaim_review_case_rejects_a_close_back_above_the_level` — case 5 reviewed fixture: invalidated at 09:25, fresh breakout at 09:30, no call.
  - `test_pullback_wick_depth_is_unrestricted_but_the_close_is_not` — case 5 boundary, CE/PE mirrors.
  - `test_pullback_close_boundary_at_the_level` — case 5 equality boundary: a close exactly at the level still arms.
  - `test_ce_retest_review_case_arms_without_a_tight_retest` — case 6 (CE).
  - `test_retest_setting_no_longer_gates_ce_or_pe_arming` — case 6 boundary, CE/PE mirrors.
  - `test_ce_pullback_retest_edge_case_arms_on_an_exact_level_touch` — case 23 (CE): an exact-touch pullback arms even with legacy retest settings.
  - `test_ce_trigger_edge_case_late_cross_triggers_with_unlimited_wait` — case 24 (CE): a later cross still triggers with `max_wait_trig = 0`.
  - `test_pe_trigger_edge_case_late_cross_triggers_with_unlimited_wait` — case 25 (PE): a later cross still triggers with `max_wait_trig = 0`.
  - `test_pe_trigger_edge_case_exact_touch_does_not_trigger` — case 26 (PE): an exact touch of the pullback low is not a trigger; one tick below is.
  - `test_ce_rearm_review_case_trails_trigger_to_the_lower_high` — case 7 (CE), accepted re-arm.
  - `test_ce_expiry_review_case_expires_after_the_pullback_wait` — case 8 (CE), accepted expiry.
  - `test_ce_invalidated_review_case_invalidates_on_a_close_through_the_level` — case 9 (CE): a close through the level invalidates; the retired buffer is inert; `test_breakout_invalidation` — pre-arm invalidation on a deep close.
  - `test_ce_exact_buffer_review_case_triggers_above_the_pullback_high` — case 10 (CE): no +1 buffer, strict break above the pullback high.
  - `test_ce_outside_session_review_case_triggers_inside_the_extended_window` — case 11 (CE): session ends 15:15, 15:15 boundary excluded.
  - `test_ce_two_levels_review_case_selects_the_highest_level` — case 12 (CE): highest crossed level wins.
  - `test_ce_cooldown_review_case_keeps_the_five_bar_level_cooldown` — case 13 (CE): five-bar per-level cooldown, then a fresh breakout.
  - `test_per_level_cooldown_keeps_a_second_level_alive` — case 14 (PE): one level's cooldown does not block another level's setup; the accepted revision-2 fixture keeps the 09:55 close 25,640.00.
  - `test_ce_breakout_edge_case_requires_a_close_beyond_the_level` — case 17 (CE): a wick touch or an exact close is not a breakout; a strict close is.
  - `test_ce_breakout_edge_case_wick_cross_with_close_below_does_not_break_out` — case 18 (CE): a crossing wick with a close below the level is not a breakout.
  - `test_ce_breakout_edge_case_default_buffer_is_zero` — case 19 (CE): a 103.00 close over level 100.00 breaks out with the zero default buffer; equality at the level does not.
  - `test_pe_breakout_edge_case_requires_a_close_below_the_level` — case 20 (PE): a wick touch or an exact close is not a breakdown; a strict close below the level is.
  - `test_pe_breakout_edge_case_wick_cross_with_close_above_does_not_break_out` — case 21 (PE): a crossing wick with a close above the level is not a breakdown.
  - `test_pe_breakout_edge_case_default_buffer_is_zero` — case 22 (PE): a 97.00 close under level 100.00 breaks out with the zero default buffer; equality at the level does not.
- `tests/test_phase2_lab.py`
  - `test_wick_cases_trigger_at_the_crossing_price` — cases 3, 4, 15, 16.
  - `test_decisions_b_ce_case_15_books_the_crossing_price_ticket` — case 15 rev 2: reviewed fixture books entry 104.00 / stop 74.00 / target 149.00 with its source checks.
  - `test_decisions_b_pe_case_16_books_the_crossing_price_ticket` — case 16 rev 2: reviewed fixture books entry 96.20 / stop 126.20 / target 51.20 with its source checks.
  - `test_review_log_maps_case_candles_to_source_lines` — cases 3/4 source checks.
  - `test_pe_reclaim_case_timeline_invalidates_on_the_close` — case 5 timeline: close above the level invalidates at 09:25, no call, retired defaults absent.
  - `test_ce_retest_case_arms_a_shallow_pullback_without_a_retest` — case 6 timeline and legacy settings.
  - `test_edge_ce_retest_touch_case_arms_on_an_exact_level_touch` — case 23 timeline: exact-touch pullback arms, legacy retest settings inert.
  - `test_edge_ce_trigger_late_case_triggers_on_the_next_cross` — case 24 timeline: delayed cross triggers at 09:35 with `max_wait_trig = 0`.
  - `test_edge_pe_trigger_late_case_triggers_on_the_next_cross` — case 25 timeline: delayed PE cross triggers at 09:35 with `max_wait_trig = 0`.
  - `test_edge_pe_trigger_touch_case_does_not_trigger` — case 26 timeline: exact touch leaves the setup armed, no call.
  - `test_saving_case_preserves_hidden_legacy_settings_without_a_revision_bump` — case 6 repair: a save that omits the hidden legacy settings must keep revision 1 and its review/baseline pair.
  - `test_ce_rearm_case_trails_the_trigger_line_to_the_lower_high` — case 7 timeline and accepted re-arm.
  - `test_ce_expiry_case_expires_after_the_pullback_wait` — case 8 timeline and accepted expiry.
  - `test_ce_invalidated_case_invalidates_at_the_close` — case 9 timeline, 09:25 invalidation and before_arm source check.
  - `test_ce_exact_buffer_case_triggers_above_the_pullback_high` — case 10 timeline, trigger signal and source checks.
  - `test_ce_outside_session_case_triggers_inside_the_extended_window` — case 11 timeline, 15:05 call and session source checks.
  - `test_ce_two_levels_case_selects_the_highest_level` — case 12 timeline, level-105 setup and multi-level source checks.
  - `test_ce_cooldown_case_keeps_the_five_bar_level_cooldown` — case 13 timeline, single call and cooldown source checks.
  - `test_pe_other_level_cooldown_case_revision_1_shows_the_close_rule` — case 14 revision 1 restored fixture: the 09:55 close 25,653.30 invalidates the second setup, one PE call and cooldown source checks.
  - `test_pe_other_level_cooldown_case_revision_2_restores_both_calls` — case 14 revision 2: the rebuilt 09:55 close 25,640.00 arms and triggers the second PE setup; both calls and cooldown source checks.
  - `test_edge_ce_wick_touch_case_does_not_break_out` — case 17 timeline, no call and breakout source checks.
  - `test_edge_ce_buffered_threshold_case_breaks_out_with_zero_buffer` — case 19 timeline: the reviewed 103.00 close books the breakout with the zero default buffer.
  - `test_edge_pe_wick_touch_case_does_not_break_out` — case 20 timeline, no call and PE breakout source checks.
  - `test_edge_pe_wick_cross_case_does_not_break_out` — case 21 timeline, no call and PE breakout source checks.
  - `test_edge_pe_buffered_threshold_case_breaks_out_with_zero_buffer` — case 22 timeline: the reviewed 97.00 close books the PE breakdown with the zero default buffer.
  - `test_edge_ce_wick_cross_case_does_not_break_out` — case 18 timeline, no call and breakout source checks.
  - `test_saving_case_keeps_an_explicit_setting_equal_to_the_current_default` — cases 17/18 repair: explicit default-equal settings survive a save without a revision bump.
- `tests/test_nifty_desk.py`
  - `test_live_payload_has_no_fill_basis_selector`, `test_replay_honours_the_oi_threshold`, preview tests — cases 15/16 decision.
- `tests/test_nifty_notifier.py`, `tests/test_nifty_routes.py`, `tests/test_nifty_ui.py`, `tests/test_nifty_trace.py`, `tests/test_telegram_api.py`, `tests/test_scheduler.py` — global selector/settings removal from cases 15/16.

`tests/test_fill_basis_candidates.py` was the temporary decision test for cases
15/16; it was removed when the rule was implemented.

## Baseline source availability

Reviewed baselines saved before schema-v2 snapshots had no source bytes. For
the strategy fingerprints `20c4f89800b9` and `6dd08fa8d172`, the exact
`nifty_three_phase.py` blob is recoverable from commit `add29f98` (sha256
`8071f9b9...`). Every such baseline was replayed against its stored events,
signals, and recorded source line checks before the snapshot was attached, so
the reviewed cases now show full strategy diffs. `services/nifty_notifier.py`
was not uniquely recoverable; its comparison remains snippet-only.

## How to inspect the origin in the Lab

1. Open Phase 2 Lab and choose the case number above.
2. For cases 15/16 choose baseline `ee5a4e6b5bec43db` / `5647082d2a764288`
   and the current run shown above; click **Compare selected baseline**.
3. Select `nifty_three_phase.py` in the Diff panel.
4. The comparison table does not compare fills: read the **Signal ticket** for
   entry/stop/target, or use `cases_15_16_before_after.md`.

Source hashes: old rule `5083225c` / `05aa17c5`; current `4d9ca980` / `03ee9761`.
