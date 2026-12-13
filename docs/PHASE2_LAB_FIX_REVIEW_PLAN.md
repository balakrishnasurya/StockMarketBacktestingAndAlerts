# Phase 2 Lab: fix, rerun, and code review plan

## Goal

For each case, save the reviewer's decision and reasoning, generate a copyable coding-agent prompt, compare the original and updated behavior on the same case, inspect the exact source change, and record which conditions were personally reviewed. A case is **Verified fixed** only after the reviewer accepts the new run and diff.

This is a development plan. It does not change the Lab or strategy code.

## What the Lab already has

- A case picker, chart playback, CE/PE decision cards, verdicts (`correct`, `change_requested`, `needs_evidence`), and saved run history.
- Each run stores its case snapshot, candle decisions, a code fingerprint, and selected code-line checks. The Lab can reopen an old run.
- A complete *current* `nifty_three_phase.py` source drawer with line navigation.
- A saved, copyable change request containing the case, candle data, expected events, review text, and selected line snippets.

The Lab does **not** currently save full source snapshots, pair runs for comparison, show a source diff, or distinguish a review verdict from verification of a fix. The current fingerprint combines `nifty_three_phase.py` and `services/nifty_notifier.py`, while the source drawer only shows the former. The Lab reads the fingerprint from disk when a run is saved, but Python may still be executing the module loaded before an edit; this must be resolved before a new run can be trusted. The Lab uses manual levels and bypasses live OI and spot filters; its result is evidence about the tested Phase 2 path, not a full live-market simulation.

## Design choices

| Decision | Options | Recommendation |
| --- | --- | --- |
| Two code versions | Maintain two executable strategy copies; use Git revisions; capture source snapshots for each run | Keep one active engine. Save immutable, content-addressed snapshots of the allowlisted strategy/notifier files and their hashes when a run is made. Store a Git commit ID if available, including whether the worktree was dirty. The old run's recorded decisions provide the before behavior; the current engine produces the after behavior. |
| Result comparison | Two full charts; one chart with old/new event markers; chat-style paired explanations | Use one chart with both event sets at the same candle and a paired **Before / Now** decision card for the selected candle. Add a compact per-candle comparison table. Two charts can be an optional wide-screen view. |
| Code comparison | Full source side by side; unified diff; both | Default to a focused unified diff with changed lines and context in the right code panel. Offer side-by-side and full-file views for thorough inspection. Show old/new line numbers, file hashes, and which case checks map to each hunk. |
| Review proof | Comments alone; line checklist alone; both | Use concise in-code comments on the relevant condition plus a saved line-by-line review checklist tied to the exact source hash. A comment explains the rule; a checklist records what was inspected. Neither should claim that a test covered a branch it did not execute. |

## Workflow and UI

1. **Review the baseline.** Run the case, inspect the chart and code check, choose Correct / Wrong / Need more data in one dropdown, and write one reasoning note. For Wrong, the note should say what happened and what should happen instead; for Correct, it should say why the condition is right. The app supplies observed run data, source lines, and case details to the prompt. An exact candle-event timeline remains an optional, separate review tool. Show older structured reviews together in the same note box without losing their content.
2. **Plan a change.** Put a **Fix status** dropdown in the case toolbar near Run case. Keep it separate from the verdict: `Not started`, `Prompt ready`, `Change detected`, `Retest passed`, `Verified fixed`, `Reopened`. A Correct case instead has `Reviewed correct` and `Documentation verified`; it is never labeled fixed. Save status changes with timestamp and the actor's label. Do not allow `Verified fixed` without a valid before/after pair and an explicit final review action.
3. **Copy the prompt.** The Lab fills the template below from the saved review and baseline run. Show a preview with the exact source snippets and expected candle timeline. The user copies it into their coding agent manually. A prompt may also be generated for a Correct case to add an explanatory comment while preserving behavior. `Need more data` produces an evidence-gathering prompt, with no fix status.
4. **Detect the new code and rerun.** When the user returns, refresh the source and compare its file hashes with the baseline. If source files changed while the Flask process is still running, show **Restart required** and block the comparison run: imported Python code may still be the old engine even though files on disk have new hashes. After restart, confirm the loaded engine identity matches the captured files, then enable **Run current code**. Pair the new run with the selected baseline only when the case revision, candles, levels, and settings match. If the fixture changed, require the reviewer to select a new baseline; do not present a misleading before/after result.
5. **Compare in the Lab.** The chart shows old and new events at each candle. Selecting a candle updates paired explanation cards: measured values, state, events, signal/no-signal, and reviewed expectation. A change summary calls out added, removed, delayed, or unchanged events. The code panel opens the corresponding source diff and comment at the relevant condition. Show other changed files separately, including notifier changes when relevant.
6. **Verify.** The reviewer inspects each relevant diff hunk and condition, ticks line or hunk review items, checks the rerun against the desired timeline, and records any regression results. **Mark verified fixed** saves baseline run ID, new run ID, source hashes, reviewed diff hunks, reviewer note, and time. A later change to relevant code or the case marks this verification **Stale** and requires a new run/review. Keep the old verification in history.

### Strategy-wide review coverage

Add a file overview that lists every current executable line and condition as `Not reviewed`, `Reviewed`, or `Stale`, with linked case IDs and the source hash reviewed. This addresses the goal of inspecting the final strategy line by line: case reviews can mark mapped lines, and the reviewer can manually inspect lines no case reaches. Keep branch/test coverage separate from human review coverage, so a reviewed line is not mistaken for an exercised branch. Put comments beside meaningful conditions or blocks; a comment on every syntactic line would make the source harder to read. Show an explicit count of unreviewed lines and unresolved branches before calling the strategy-wide review complete.

### Compact screen layout

```text
Case picker  [Verdict: Wrong] [Fix status: Change detected]  Run current code  Copy agent prompt

Chart: one candle timeline with Before ○ and Now ◆ event markers
Selected candle 09:30 IST
  Before: CE armed; no trigger       Now: CE trigger at 105.00
  Expected: CE trigger               Difference: trigger added

Right code panel:  Diff | Side by side | Full source
  nifty_three_phase.py  old hash → new hash
  - old condition ...
  + new condition ...
  + # Case ce_wick: [reviewer's approved reason]
  [ ] I reviewed this condition and nearby branch behavior
```

On a narrow screen, put the code diff in a full-screen drawer and stack the paired decision cards. Keep the selected candle synchronized between the chart, decision comparison, and code checks.

## Data and API changes

- Add content-addressed `source_snapshots` keyed by separate file hashes. Save only allowlisted source files involved in the Lab, once per unique content hash, with line-ending/encoding metadata. A run references these hashes; it already stores the case snapshot and steps. Do not rely on line numbers or Git alone to reconstruct old source from a dirty worktree.
- Record hashes of the code loaded by the Flask process at startup and compare them with disk before each run. A mismatch blocks the run with a restart instruction; never label results from an already-imported engine with a newly edited disk hash. Refresh the browser's cached source after restart as well.
- Add a `fix_records` collection rather than overloading `reviews`. Each record references `case_id`, `case_revision`, baseline run, comparison run, status, timestamps, reviewer note, and reviewed hunk or line IDs. Use a schema migration from the current version 1 JSON file, preserving all existing runs and reviews.
- Store `reviewed_expectations` separately from starter suggested events. A match with starter suggestions is not, by itself, acceptance. Capture per-candle CE/PE expected events and expected signal/no-signal; compare the rerun against this saved reviewer-approved expectation.
- Create read endpoints for a source snapshot, a run pair comparison, and a generated prompt. Save the verdict and one reasoning note, with optional exact event expectations and fix status/verification stored separately. Validate that both runs belong to the same case and matching fixture, and that verification refers to the exact current source hashes.
- Retain old line checks, but mark them as **snippet only** when a full snapshot is unavailable. Never show current source as if it were the old version. When a source anchor moves or disappears, show an unresolved mapping that requires human review.
- Include status, pair IDs, source hashes, reviewer notes, and review checklist in the Excel export. Keep the existing decision and run history sheets.
- Bound snapshot storage and record retention deliberately. The current run list is capped at 250; a verified comparison must not lose its referenced run when old runs are trimmed. Keep a pinned evidence record or archive it before pruning.

## Coding-agent prompt template

Store this as a server-side template and fill it only from a **saved** verdict and its one reasoning note, plus the baseline run. Escape user text as data and label any missing value explicitly. The prompt should be previewed before copying. Branch on `{{REVIEW_VERDICT}}` without asking the reviewer to repeat their note in other fields.

~~~~text
Task: Address my Phase 2 Lab review for test case #{{CASE_NUMBER}} (ID {{CASE_ID}}, revision {{CASE_REVISION}}).

Review verdict: {{REVIEW_VERDICT}}                 # correct | change_requested
Case title: {{CASE_TITLE}}
Question being tested: {{CASE_QUESTION}}
Side / rule: {{SIDE}} / {{RULE}}
Manual levels: {{LEVELS}}
Case settings: {{CASE_SETTINGS_JSON}}
Baseline run: {{BASELINE_RUN_ID}} at {{BASELINE_RUN_TIME_IST}}
Baseline source files and SHA-256 hashes: {{BASELINE_FILE_HASHES}}
Current source files and SHA-256 hashes when prompt was generated: {{CURRENT_FILE_HASHES}}

My review and reasoning:
{{REVIEW_TEXT}}
Change goal: {{REVIEW_GOAL}}

Use this format for an in-code comment beside each reviewed condition you change or confirm:
# TestCase#{{CASE_NUMBER}} ({{CASE_ID}}): <my reason for this condition>
Replace the placeholder with a concise version of the reason from my review; never leave the placeholder in code. Keep the exact TestCase#<number> spelling and stable ID together so I can search for the comment. Repeat the full tag for every case in a grouped reference; never abbreviate a list or range.

Baseline engine result: {{BASELINE_ACTUAL_SUMMARY}}
Reviewed expected event timeline and signal/no-signal result:
{{REVIEWED_EXPECTED_TIMELINE}}
Baseline actual event timeline:
{{BASELINE_ACTUAL_TIMELINE}}

Relevant source checks captured with the baseline run (file, line, key, source text):
{{BASELINE_CODE_CHECKS}}
Current source checks (file, line, key, source text):
{{CURRENT_CODE_CHECKS}}

Exact reproducible case fixture:
```json
{{CASE_FIXTURE_JSON}}
```

Instructions:
1. Inspect the current repository and confirm the file hashes. If they differ from the prompt, identify the changed condition before editing. Treat line numbers as navigation hints; find the condition by function, rule key, and source text.
2. If verdict is change_requested: use my reasoning and any reviewer-approved expected timeline to make the smallest strategy change for this exact fixture. The starter timeline alone is only a suggestion. If my note does not specify the desired outcome clearly, ask before changing code. Add the case-numbered comment beside the changed condition using my stated reason. Check adjacent branches, CE/PE symmetry when applicable, session, cooldown, and notifier behavior touched by the edit.
3. If verdict is correct: preserve the condition and behavior. Add the case-numbered comment beside the accepted condition using my stated reason. Do not invent reasoning or claim that this single case proves all market behavior. If an existing comment already says this clearly, add the case number and ID there instead of duplicating it.
4. Add or update a focused regression test that exercises the reviewed condition and asserts the relevant event timeline and signal/no-signal outcome. Run the Phase 2 tests and any other affected tests. Do not send test alerts or modify live notification settings.
5. Return the exact files and conditions changed, a unified diff, tests and results, any behavior outside this fixture that changed, and any unresolved uncertainty. I will rerun the case and inspect the before/after comparison in the Lab before marking it verified.
~~~~

For a Correct case, the generated comment should say what the condition does and why the reviewer accepts it **for this scenario**, with the case number and stable ID. For example: `# TestCase#3 (ce_wick): a wick crossing the pullback high triggers CE; the close is not a trigger confirmation.` The generated text should be based on the user's saved reasoning, not invented from a test's current output.

## Delivery order and acceptance

1. **Evidence foundation:** migrate state, save source snapshots and separate file hashes, preserve baseline runs, and expose a run-pair comparison. Verify old runs remain readable and incomplete snapshots are labeled honestly.
2. **Review and prompt:** show one verdict dropdown and one reasoning box, plus prompt preview/copy for Wrong and Correct. Keep the exact event timeline optional. Verify rendered prompts include the user's note once, the case fixture, and current and baseline source context.
3. **Comparison UI:** paired candle explanations, event markers and outcome table, synchronized source diff, and narrow-screen layout. Verify a changed outcome, an unchanged outcome, and a shifted source line all display correctly.
4. **Verification trail:** reviewed line/hunk checklist, final manual verification action, stale detection, export, and retention of paired evidence. Verify that a new case revision or relevant code change cannot retain a current `Verified fixed` badge.
5. **Whole-strategy audit:** show current-line review coverage, missing case links, and branch/test coverage as separate measures. Verify that every executable line has an honest reviewed/unreviewed state and that edits make affected reviews stale.

The Lab's test excludes historical OI and real intrabar ordering. Before relying on a rule in live alerts, separately test the affected notifier path and representative replay/live paper observations. A verified Lab case records the reviewed scenario and exact code version; it is not a blanket live-market guarantee.
