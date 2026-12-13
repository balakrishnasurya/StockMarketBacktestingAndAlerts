Task: Address my Phase 2 Lab review for test case #9 (ID ce_invalidated, revision 1).

Review verdict: correct                 # correct | change_requested
Case title: CE: failed breakout
Question being tested: The 09:25 candle closes 50 points below the broken level. Does the close invalidate the CE idea?
Side / rule: CE / invalidation
Manual levels: 100.0
Case settings: {}
Baseline run: 44877204812a49bd at 2026-12-11 15:19:59 IST
Baseline source files and SHA-256 hashes: 
- nifty_three_phase.py: be1f940315aaa1ce9ca626fa13e57298e303ea2438bb86323488ce364454d7bd
- services/nifty_notifier.py: 8b066411d2ca8f12728a5ac46459b1e34e20c113075791d18abb6febf9973e05
Current source files and SHA-256 hashes when prompt was generated: 
- nifty_three_phase.py: be1f940315aaa1ce9ca626fa13e57298e303ea2438bb86323488ce364454d7bd
- services/nifty_notifier.py: 8b066411d2ca8f12728a5ac46459b1e34e20c113075791d18abb6febf9973e05

My review and reasoning:
Observed: At 09:25 the candle closes at 50.00, 50 points below the broken 100.00 level. The engine invalidates the CE setup at that candle and makes no call.
Reason: The idea is invalid at 09:25 because it closed below 100. A close through the broken level invalidates the setup at that candle; the wick may pierce the level, but the close may not cross it. The old 50-point pre-arm buffer is retired.
Code comment: Replace the case-#9 're-review pending' placeholder comments with the accepted rule: a close through the broken level invalidates the CE idea at that candle (PE mirrored); the wick may pierce the level.
Change goal: not applicable: preserve the accepted behavior

Use this format for an in-code comment beside each reviewed condition you change or confirm:
# Phase 2 Lab case #9 (ce_invalidated): <my reason for this condition>
Replace the placeholder with a concise version of the reason from my review; never leave the placeholder in code. Keep the case number and stable ID together so I can trace the comment back to this test case.

Baseline engine result: No call
Reviewed expected event timeline and signal/no-signal result:
- 2026-11-16 09:15 — CE: none; PE: none · signal CE: no; PE: no
- 2026-11-16 09:20 — CE: breakout; PE: none · signal CE: no; PE: no
- 2026-11-16 09:25 — CE: invalidated; PE: none · signal CE: no; PE: no
Baseline actual event timeline:
- 2026-11-16 09:15 — CE: none; PE: none · signal CE: no; PE: no
- 2026-11-16 09:20 — CE: breakout; PE: none · signal CE: no; PE: no
- 2026-11-16 09:25 — CE: invalidated; PE: none · signal CE: no; PE: no

Relevant source checks captured with the baseline run (file, line, key, source text):

- CE · nifty_three_phase.py:1245 · breakout/cross — and close > level + float(cfg.brk_buf)
- CE · nifty_three_phase.py:1640 · invalidation/before_arm — elif bar_close < ce_level:
Current source checks (file, line, key, source text):

- CE · nifty_three_phase.py:1245 · breakout/cross — and close > level + float(cfg.brk_buf)
- CE · nifty_three_phase.py:1640 · invalidation/before_arm — elif bar_close < ce_level:

Exact reproducible case fixture:
```json
{
  "case": {
    "id": "ce_invalidated",
    "revision": 1,
    "title": "CE: failed breakout",
    "question": "The 09:25 candle closes 50 points below the broken level. Does the close invalidate the CE idea?",
    "rule": "invalidation",
    "side": "CE",
    "levels": [
      100.0
    ],
    "settings": {},
    "bars": [
      {
        "time": "2026-11-16 09:15",
        "open": 99.0,
        "high": 100.0,
        "low": 98.0,
        "close": 99.5,
        "expected_ce": "",
        "expected_pe": ""
      },
      {
        "time": "2026-11-16 09:20",
        "open": 99.5,
        "high": 104.0,
        "low": 99.0,
        "close": 103.5,
        "expected_ce": "breakout",
        "expected_pe": ""
      },
      {
        "time": "2026-11-16 09:25",
        "open": 103.5,
        "high": 104.0,
        "low": 49.0,
        "close": 50.0,
        "expected_ce": "invalidated",
        "expected_pe": ""
      }
    ],
    "review_status": "unreviewed",
    "origin": "starter"
  },
  "expected_signals": [],
  "expected_signal_source": "reviewed",
  "reviewed_expectations": [
    {
      "time": "2026-11-16 09:15",
      "ce": "",
      "pe": "",
      "signal_ce": false,
      "signal_pe": false
    },
    {
      "time": "2026-11-16 09:20",
      "ce": "breakout",
      "pe": "",
      "signal_ce": false,
      "signal_pe": false
    },
    {
      "time": "2026-11-16 09:25",
      "ce": "invalidated",
      "pe": "",
      "signal_ce": false,
      "signal_pe": false
    }
  ]
}
```

Instructions:
1. Inspect the current repository and confirm the file hashes. If they differ from the prompt, identify the changed condition before editing. Treat line numbers as navigation hints; find the condition by function, rule key, and source text.
2. If verdict is change_requested: use my reasoning and any reviewer-approved expected timeline to make the smallest strategy change for this exact fixture. The starter timeline alone is only a suggestion. If my note does not specify the desired outcome clearly, ask before changing code. Add the case-numbered comment beside the changed condition using my stated reason. Check adjacent branches, CE/PE symmetry when applicable, session, cooldown, and notifier behavior touched by the edit.
3. If verdict is correct: preserve the condition and behavior. Add the case-numbered comment beside the accepted condition using my stated reason. Do not invent reasoning or claim that this single case proves all market behavior. If an existing comment already says this clearly, add the case number and ID there instead of duplicating it.
4. Add or update a focused regression test that exercises the reviewed condition and asserts the relevant event timeline and signal/no-signal outcome. Run the Phase 2 tests and any other affected tests. Do not send test alerts or modify live notification settings.
5. Return the exact files and conditions changed, a unified diff, tests and results, any behavior outside this fixture that changed, and any unresolved uncertainty. I will rerun the case and inspect the before/after comparison in the Lab before marking it verified.
