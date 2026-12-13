# Phase 3 Lab — frontend contract

Status: backend + page shell + CSS + `static/phase3_lab.js` are in place. This document is
the served API/UI contract after the strike-evidence inspector and the optional
expected-strike/expected-gate answer were removed.

The page is registered in `app.py` (NAV entry `phase3_lab`), `templates/index.html` includes
the partial/stylesheet/script, and `static/dashboard.js` calls `window.Phase3Lab?.init()` /
`.refresh()`.

## Non-negotiables

- **Evidence only.** No order language, never claim a contract was bought, never invent an
  OI value. `null`/missing must render as `—`, `unknown` or `missing`, never `0`.
- **Keep the recorded result visible** when the reviewer changes the practice rule or opens a
  frozen run.
- **Server decides; UI displays.** The production gate always runs on the *complete* captured
  ladder server-side.
- Plain vanilla JS IIFE, `'use strict'`, no build step, no new libraries.
  `window.LightweightCharts` v4 is loaded globally by `index.html`.
  Expose exactly:
  ```js
  window.Phase3Lab = { async init() {…}, async refresh() {…} };
  ```
  `init()` runs once when the page is first shown; `refresh()` runs when the user returns to
  the page. Guard against double init with an `initialized` flag.

## Files

1. `templates/partials/phase3_lab.html` — the element IDs the script drives.
2. `static/phase3_lab.css` — page-specific classes (`p3-*`, plus shared `lab-*`).
3. `static/phase2_lab.js` — patterns for the case picker, chart mounting, `unixTime`,
   `chartTime`, `ResizeObserver`, `escapeHtml`, the `show` toast and the
   `window.Phase2Lab` registration.
4. `services/phase3_lab.py` — the API implementation (the source of truth).

## API

All responses are JSON with `ok: true` (or an error envelope
`{ "ok": false, "error": "…" }` with HTTP 400/409/500). Use `fetch(..., {cache:'no-store'})`.

| Method | URL | Body / query | Response |
| --- | --- | --- | --- |
| GET | `/api/phase3-lab` | — | catalog |
| GET | `/api/phase3-lab/cases/<case_id>` | — | case detail (case, summary, history, review) |
| POST | `/api/phase3-lab/runs` | `{case_id, anchor?:"entry_price"\|"broken_level", view?:"bar_close"\|"intrabar"}` (`entry_price` is the current-rule default; `broken_level` replays the captured evidence) | `{ok, run, detail, engine, case}` |
| GET | `/api/phase3-lab/runs/<run_id>` | — | `{ok, run, detail, case, current_case, review, engine}` |
| POST | `/api/phase3-lab/reviews` | `{run_id, verdict:"correct"\|"change_requested"\|"needs_evidence", notes}` | `{ok, review, run}` |
| GET | `/api/phase3-lab/runs/<run_id>/prompt` | `?review_id=<id>` optional (defaults to the latest review on the run) | `{ok, prompt, run_id, review_id, case_id, case_revision, verdict, verdict_label, strategy_fingerprint, current_hashes, line_hints, generated_at, engine}` |
| GET | `/api/phase3-lab/compare` | `?baseline=<run_id>&comparison=<run_id>` | comparison payload |
| POST | `/api/phase3-lab/cases` | `{case_id, revision, settings:{…}, ladder:[{strike, put_lakh, call_lakh}, …]}` | `{ok, case, revision, changed}` |

`GET …/cases/<id>/evidence` and `POST …/expectations` no longer exist and return 404.

### Catalog (`GET /api/phase3-lab`)

```json
{
  "ok": true,
  "cases": [
    {
      "id": "real-2026-12-11-ce-25776",
      "kind": "recorded",              // "recorded" | "synthetic"
      "title": "Recorded CE: which strike did Phase 3 actually use?",
      "side": "CE", "session": "2026-12-11", "expiry": null,
      "revision": 1, "frozen": true, "editable": false,
      "anchors": {"level": 25776.1, "level_label": "Broken Phase 1 level · 25,776.10",
                   "entry": 25864.55, "entry_label": "Phase 2 index entry · 25,864.55",
                   "entry_atm": 25850.0},
      "phase3": {"reached": true, "status": "PASS", "reason": "passed"},
      "recorded": {"gate": "PASS", "ref_strike": 25800.0, "diff": 45.73,
                    "threshold": 12.0, "pcr": 1.198, "observed_at": "13:00",
                    "source": "live", "note": "…"},
      "latest_run": { …run summary… } | null,
      "run_count": 2, "review_status": "unreviewed", "review": {…} | null,
      "content_hash": "…"
    }
  ],
  "engine": {"strategy_fingerprint":"…","disk_fingerprint":"…","restart_required":false,
             "changed_files":[…],"note":"…"},
  "defaults": {"oi_threshold":12.0,"oi_strike_step":50,"oi_strike_offset":0,
                "oi_require_near":true,"pcr_min_ce":0.0,"pcr_max_pe":999.0},
  "threshold_defaults": {"oi_threshold":12.0,"oi_strike_step":50,"…":"…"},
  "verdicts": {"correct":"Correct","change_requested":"Wrong — change requested",
                "needs_evidence":"Need more data"}
}
```

### Case detail (`GET /api/phase3-lab/cases/<id>`)

Top-level keys: `ok, case, summary, history, runs, review, engine`.

`case` (the frozen case definition; fields used by the UI):

```json
{
  "id":"…", "kind":"recorded", "revision":1, "origin":"seed",
  "frozen":true, "editable":false,
  "title":"…", "question":"…", "setup_id":"CUR-2026-12-11-CE-1230-06-25776",
  "side":"CE", "track":"curated", "session":"2026-12-11",
  "expiry":null, "expiry_source":"not captured in the setup-trace archive",
  "anchors":{"level":25776.1,"level_label":"…","entry":25864.55,"entry_label":"…",
              "entry_basis":"trace.phase2.trigger.entry"},
  "focus":{"bar_index":44,"reason":"trigger candle 12:55"},
  "events":[{"kind":"breakout","label":"Breakout","time":"12:30","bar_index":39,
              "text":"Breakout at 12:30 IST","level":25776.1,"price":null},
             {"kind":"armed","label":"Pullback armed","time":"12:50","bar_index":43,…},
             {"kind":"trigger","label":"Trigger","time":"12:55","bar_index":44,…}],
  "trigger":{"time":"12:55","close_time":"13:00","bar_index":44,
              "note":"The candle shows the index crossed the entry, but the exact second of that crossing is unknown."},
  "settings":{"oi_threshold":12.0,"oi_strike_step":50,"oi_strike_offset":0,
               "oi_require_near":true,"pcr_min_ce":0.0,"pcr_max_pe":999.0},
  "bars":[{"time":"2026-12-11 09:15","clock":"09:15","open":25590.35,"high":25646.1,
            "low":25549.9,"close":25637.55,"volume":0}, … 77 bars …],
  "observations":[
    {"id":"entry_gate@13:00","role":"entry_gate","role_label":"Entry gate",
     "observed_at":"13:00","session":"2026-12-11","expiry":null,
     "source":"recorded","source_ref":"live","late":false,"bar_index":45,
     "rows":[{"strike":25800.0,"put_raw":12930215,"call_raw":8358000,
              "put_lakh":129.30215,"call_lakh":83.58,
              "missing":{"put":false,"call":false},"source":"recorded_summary"}],
     "ladder_source":"recorded_summary_reconstruction","reconstruction_exact":true,
     "recorded":{"gate":"PASS","passed":true,"available":true,"strike":25800.0,
                  "diff":45.73,"threshold":12.0,"put_oi":129.3,"call_oi":83.58,
                  "pcr":1.198,"reason":"passed","source":"live","observed_at":"13:00"},
     "note":""}, … breakout gate 12:35, armed gate 12:55 …
  ],
  "recorded":{"gate":"PASS","passed":true,"ref_strike":25800.0,"diff":45.73,
               "threshold":12.0,"put_oi":129.3,"call_oi":83.58,"pcr":1.198,
               "reason":"passed","source":"live","observed_at":"13:00",
               "observation_id":"entry_gate@13:00","ladder_archived":false,
               "note":"The trace archived the gate summary and the reference strike's OI, …"},
  "phase3":{"reached":true,"status":"PASS","reason":"passed"},
  "data_sources":{"index":{…},"oi":{…},"trace":{…}},
  "notes":["…"]
}
```

`summary` = catalog row shape for this case. `history` = newest-last list of run
summaries (each also has `review_status`). `review` is the saved verdict for the
**current revision** or `null`. The page renders the chart, quick facts and the chart's OI
marker from `case.bars`, `case.events`, `case.observations` and `case.trigger`; it computes
the visible observation locally (observations at or before the selected candle close, capped
at the trigger close) and never requests an evidence packet.

### Run summary / detail

`POST /api/phase3-lab/runs` returns `{ok, run, detail, engine, case}`.
`run` (also the history row shape) is the compact summary:

```json
{
  "id":"…","case_id":"…","case_revision":1,"at":"2026-12-11T18:30:00+05:30",
  "reached":true,"status":"BLOCK",                         // PASS|BLOCK|UNKNOWN|NOT_REACHED
  "anchor":{"key":"entry_price","label":"Current rule · strike nearest the Phase-2 entry",
             "short":"current rule","level":25864.55,"role":"current rule"},
  "view":{"key":"bar_close","label":"Bar-close evidence","cutoff":"13:00","note":"…"},
  "gate":{"passed":false,"available":true,"near_ok":false,
           "reason":"nearest strike 25850 not found in OI ladder",
           "ref_strike":25850.0,"diff":null,"threshold":12.0,"target_strike":25850.0},
  "reference_strike":null,"target_strike":25850.0,"used_row":false,
  "available":true,"reason":"…",
  "evidence":{"observation_id":"entry_gate@13:00","observed_at":"13:00",
               "role":"entry_gate","role_label":"Entry gate","source":"recorded",
               "late":false,"cutoff":"13:00"},
  "input_hash":"…","case_hash":"…","strategy_fingerprint":"…",
  "settings":{…},"candidate_strikes":[25800.0,25850.0,25900.0],
  "recorded_comparison":{                    // only for the broken-level + bar-close captured replay
    "matches_recorded":true,
    "checks":[{"label":"Gate result","recorded":"PASS","computed":"PASS","matches":true}, …],
    "recorded":{…},"computed":{…},"pcr_note":"…"},
  "notes":["…"],
  "review_status":"unreviewed"
}
```

`detail` is the full stored run: `id, case_id, case_revision, at, reached, status,
anchor, view, settings, strategy_fingerprint, strategy_file, case_hash, input_hash,
case_snapshot, gate, target_strike, reference_strike, used_row, available, reason,
evidence, candidate_strikes, recorded_comparison, data_sources, notes`.
`detail.gate.rows` lists the rows the production gate received (roles:
`target` / `reference` / `ladder_row` / `pcr_input`).
`detail.case_snapshot` has the same shape as `case` — use it to render an old run.

`GET /api/phase3-lab/runs/<id>` returns the stored run plus the frozen
`case` snapshot (use it when a history row is opened), the `review`, and `current_case`
(current revision summary).

### Review save

`POST {run_id, verdict, notes}`. `change_requested` and `needs_evidence` require a reason of
at least three characters; `correct` accepts an empty reason. The returned review has
`id, run_id, case_id, case_revision, at, verdict, verdict_label, notes, run_input_hash,
strategy_fingerprint, anchor, view, gate`. Render it and update the run row's verdict.
Reopening a case/run shows the same saved review (`case_detail.review`, run `detail.review`).

The frontend loads or creates the current-rule run automatically on case load
(`POST /api/phase3-lab/runs` with `anchor:"entry_price"`, `view:"bar_close"` when no run
exists for the current revision), so the verdict form is immediately usable.
`GET /api/phase3-lab/runs/<id>` returns `review: null` until a verdict is saved.

### Coding-agent prompt (Phase 2 parity)

`GET /api/phase3-lab/runs/<run_id>/prompt?review_id=<id>` renders a copy/paste task from a
**saved verdict**. Without a saved review it is a 400 ("Save a verdict for this run before
generating a coding-agent prompt."). The prompt is built only from the saved review, the frozen
run snapshot (`detail.case_snapshot`) and the captured evidence, and contains: case identity
and settings, the pinned recorded gate and observations, the complete gate ladder with roles,
the candidate strikes (unknown OI stays unknown), the captured-anchor comparison, the
reviewer's verdict/reason, baseline + current source hashes,
`evaluate_oi_gate`/`_nearest_strike` navigation hints, the comment format
`# Phase 3 Lab <case_id> r<revision> (<run_id>) · #P3TestCase<number> · review verdict:
<verdict> — <reason>`, guardrails (smallest change, honest provenance, no orders, regression
tests) and the frozen case fixture as JSON. `needs_evidence` verdicts produce an
evidence-gathering prompt instead of a code-change prompt.

Response fields:

```json
{"ok":true,"prompt":"Task: Address my Phase 3 Lab review …",
 "run_id":"…","review_id":"…","case_id":"real-2026-12-11-ce-25776","case_revision":1,
 "verdict":"change_requested","verdict_label":"Wrong — change requested",
 "strategy_fingerprint":"…",
 "current_hashes":{"nifty_three_phase.py":"…","services/phase3_lab.py":"…"},
 "line_hints":{"evaluate_oi_gate":979,"nearest_strike":963,"exact_match":1024,
                "fallback":1038,"threshold":1051,"pcr":1049,"convention":59},
 "generated_at":"…","engine":{…}}
```

The UI keeps this lazy and follows the Phase 2 Lab: `#p3PromptPreview` is enabled whenever the
case revision has a saved verdict (the verdict saved on the loaded run is preferred, otherwise
the latest saved verdict for the case revision is used), then fetches the prompt from that
verdict's own run and shows it in `#p3PromptPanel` (readonly `#p3PromptText`, `#p3PromptCopy`,
`#p3PromptStatus`). The panel is reset when the case or run changes.

### Compare

```json
{"ok":true,"baseline":{…run summary…},"comparison":{…run summary…},
 "same_case":true,"same_revision":true,"same_inputs":false,
 "settings_changed":[{"key":"oi_threshold","before":12.0,"after":10.0}],
 "anchor_changed":true,"view_changed":false,
 "result":{"changed":true,"baseline_gate":"PASS","comparison_gate":"BLOCK"},
 "reference":{"baseline":25800.0,"comparison":null,"changed":true},
 "candidate_sets":{"baseline":[25800.0,25850.0,25900.0],"comparison":[…],
                    "added":[],"removed":[]},
 "evidence":{"baseline":"entry_gate@13:00","comparison":"entry_gate@13:00"},
 "reviews":{"baseline":"unreviewed","comparison":"unreviewed"},
 "notes":["…"]}
```

### Case edit (`POST /api/phase3-lab/cases`)

Only the synthetic case is editable (`frozen:false`). Body:
`{case_id, revision, settings:{oi_threshold, oi_strike_step, oi_strike_offset,
oi_require_near, pcr_min_ce}, ladder:[{strike, put_lakh, call_lakh}]}`.
Empty legs (`null`/`""`) are allowed to mark a missing leg. Success stores a **new
revision** and returns `{ok, case:<catalog summary>, revision:<new>, changed:true}`;
reload the case detail afterwards. Editing a recorded case is a 400.

## Element ID contract (use these; they exist in the partial)

Header/engine: `p3EngineBanner` `p3EngineTitle` `p3EngineText` `p3EngineRefresh`
`p3EditToggle` `p3ExplainToggle` `p3ExplainPanel`.
Case + recorded: `p3RecordedSource` `p3RecordedGate` `p3RecordedRef`
`p3RecordedDiff` `p3RecordedThreshold` `p3RecordedObs` `p3RecordedEntryAtm`
`p3RecordedNote` `p3CaseStatus` `p3CaseChip` `p3CaseSelectedNumber`
`p3CaseSelectedTitle` `p3CaseSelectedRevision` `p3CasePicker` `p3CaseSearch`
`p3CaseCount` `p3CaseOptions` `p3CaseQuestion` `p3CaseAssumption`
`p3CaseChallenge` `p3CaseFocus` `p3CaseTimeline` `p3RunSummary` `p3SnapshotBack`.
Chart/cursor: `p3Chart` `p3ChartLegend` `p3Prev` `p3Play` `p3Next`
`p3ReplaySpeed` `p3Scrub` `p3Position`.
Primary review card: `p3ReviewSection` `p3VerdictTitle` `p3QuickFacts`
`p3ReviewContext` `p3ReviewStatus` `p3Verdict` `p3ReviewNotes` `p3SaveReview`
`p3ReviewHint` `p3SavedReview` `p3PromptPreview` `p3PromptPanel` `p3PromptMeta`
`p3PromptText` `p3PromptCopy` `p3PromptClose` `p3PromptStatus`.
Editor: `p3EditorPanel` `p3EditorClose` `p3EditorFrozen` `p3Threshold`
`p3StrikeStep` `p3StrikeOffset` `p3RequireNear` `p3PcrMin` `p3AddLadderRow`
`p3LadderRows` `p3SaveCase` `p3EditHint`.
Collapsed sections: `p3HistorySection` `p3ExplainPanel` (the history table and comparison
live inside `p3HistorySection`).
History/compare: `p3HistoryCount` `p3HistoryRows` `p3BaselineSelect`
`p3CompareRun` `p3CompareBadge` `p3ComparePanel` `p3CompareSummary`
`p3CompareCards` `p3CompareNotes` `p3CompareClose`.

## Behaviour requirements (acceptance)

1. **Case picker** — choose any of the three seeded cases; render title, kind chip,
   revision, Phase 3 status. Selecting a case reloads everything.
2. **Recorded strip** — the recorded gate/ref/diff/threshold/observed time and the
   current-rule (entry) strike stay visible while the reviewer opens a frozen run. For the
   no-trigger case show `Phase 3 not reached`. The page exposes no manual run buttons.
3. **Chart** — NIFTY candles up to the cursor, earlier candles hollow/greyed like
   Phase 2 Lab (`setData` with `{time}` only for future bars). Price lines for the
   broken level and Phase 2 entry. Markers for `case.events` (B/P/T) and, once the
   cursor reaches the observation's time, an `OI` marker for the latest visible
   observation (client-side filter capped at the trigger close).
4. **Stepping / scrubbing / play** — previous/next/play/scrub behave like Phase 2
   Lab, capped at the session ends. Moving back before an observation removes it
   from the chart markers; moving forward restores it.
5. **Quick facts + verdict** — the card comes directly after the chart and is always
   usable: the current-rule run is loaded (or created once) automatically, so no run button
   press is needed. Show the captured gate, the current-rule target and its run result, and
   the question to judge. POST verdict+notes, render the saved review and set the run-row
   verdict. The no-trigger case is included: its one outcome run (status `NOT_REACHED`,
   no gate) is created automatically so its verdict and agent prompt work too.
6. **Practice editor** — the frozen recorded cases cannot be edited; editing the synthetic
   case saves a new revision and reloads the case (fresh run, old runs keep snapshots).
7. **Agent prompt** — Phase-2 parity: `#p3PromptPreview` is enabled whenever the case
   revision has a saved verdict. Prefer the verdict saved on the loaded run, otherwise use
   the latest saved verdict for the case revision, and fetch
   `/runs/<review.run_id>/prompt?review_id=<review.id>` so the prompt always matches the
   reviewed run. Show it in the collapsed `#p3PromptPanel`; copy via the Clipboard API with a
   select-and-copy fallback. Reset the panel whenever the case or run changes. Never generate
   a prompt from an unsaved review.
8. **History + compare** — newest-first run table; `Open` loads
   `GET /runs/<id>` and renders the frozen snapshot (chart from
   `run.case.bars`, evidence meta, notes, saved review). Baseline select + compare renders
   `result`, `reference`, `candidate_sets`, `settings_changed`, `notes` in `#p3ComparePanel`.
9. **Simple layout** — after the chart the visible flow is quick facts → verdict + reason.
   `#p3HistorySection` and `#p3ExplainPanel` are closed `<details>` by default; do not
   re-introduce the removed evidence inspector or expected-answer form.
10. **No invented data** — missing OI, missing evidence or a missing strike render as
    `—` / `unknown` / `not captured` with the stored reason; never as a fabricated number.

## Removed surface (do not re-add without a design review)

- `GET /api/phase3-lab/cases/<id>/evidence` and the cursor chain inspector: the chart now
  filters `case.observations` locally and the run stores the exact evidence packet.
- `POST /api/phase3-lab/expectations`, the expected-strike/expected-gate form, the
  expectation comparison and the "Correct verdict checked against a saved expectation" rule.
- The contract-premium chart and the synthetic option-premium fixtures.
- The anchor/timing toolbar on the page. The run API still supports `anchor` and `view` for
  stored history and API clients; the page only creates the current-rule, bar-close run.
