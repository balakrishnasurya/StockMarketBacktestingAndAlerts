Task: Address my Phase 2 Lab review for test case #5 (ID pe_reclaim, revision 1).

Review verdict: change_requested                 # correct | change_requested
Case title: PE: pullback closes above the broken level
Question being tested: The 09:25 green pullback closes at 108.50, back above the broken 100.00 level. Should the PE setup still arm, or does the close invalidate the idea?
Side / rule: PE / pullback
Manual levels: 100.0
Case settings: {}
Baseline run: 0b48225f22c84d51 at 2026-12-11 13:52:25 IST
Baseline source files and SHA-256 hashes: 
- nifty_three_phase.py: 431a60adb7082568ca6f8040fca1b8b3912b7050011fee0e2f8c106848b23e99
- services/nifty_notifier.py: 8b066411d2ca8f12728a5ac46459b1e34e20c113075791d18abb6febf9973e05
Current source files and SHA-256 hashes when prompt was generated: 
- nifty_three_phase.py: be1f940315aaa1ce9ca626fa13e57298e303ea2438bb86323488ce364454d7bd
- services/nifty_notifier.py: 8b066411d2ca8f12728a5ac46459b1e34e20c113075791d18abb6febf9973e05

My review and reasoning:
Observed: At 09:25 the green pullback closes at 108.50, 8.50 points above the broken 100.00 level. The engine arms the PE setup and books the 09:30 trigger at 96.20.
Reason: No — a PE pullback that closes above 100 invalidates the idea at 09:25. A PE pullback may wick above the broken level as far as it likes, but it must never close above it; a close back above the level means the breakdown failed. The 50-point reclaim tolerance is not the rule.
What should happen: No call. Invalidate the PE setup at 09:25, the candle that closes above 100.00: 09:20 breakout -> 09:25 invalidated -> 09:30 fresh breakout; no signal.
Code comment: Replace the case-5 50-point reclaim-tolerance comment with the close rule: a PE pullback may wick above the broken level but must not close above it; a close above the level invalidates the setup.
Change goal: Apply the desired rule in my reasoning and any reviewer-approved expected timeline.

Use this format for an in-code comment beside each reviewed condition you change or confirm:
# Phase 2 Lab case #5 (pe_reclaim): <my reason for this condition>
Replace the placeholder with a concise version of the reason from my review; never leave the placeholder in code. Keep the case number and stable ID together so I can trace the comment back to this test case.

Baseline engine result: PE trigger at 09:30
Reviewed expected event timeline and signal/no-signal result:
- 2026-11-16 09:15 — CE: none; PE: none · signal CE: no; PE: no
- 2026-11-16 09:20 — CE: none; PE: breakout · signal CE: no; PE: no
- 2026-11-16 09:25 — CE: none; PE: invalidated · signal CE: no; PE: no
- 2026-11-16 09:30 — CE: none; PE: breakout · signal CE: no; PE: no
Baseline actual event timeline:
- 2026-11-16 09:15 — CE: none; PE: none · signal CE: no; PE: no
- 2026-11-16 09:20 — CE: none; PE: breakout · signal CE: no; PE: no
- 2026-11-16 09:25 — CE: none; PE: armed · signal CE: no; PE: no
- 2026-11-16 09:30 — CE: none; PE: trigger · signal CE: no; PE: yes

Relevant source checks captured with the baseline run (file, line, key, source text):

- PE · nifty_three_phase.py:1270 · breakout/cross — and close < level - float(cfg.brk_buf)
- PE · nifty_three_phase.py:1739 · pullback/tolerance — and bar_high <= pe_level + float(cfg.pb_tol)
Current source checks (file, line, key, source text):

- PE · nifty_three_phase.py:1271 · breakout/cross — and close < level - float(cfg.brk_buf)
- PE · nifty_three_phase.py:1744 · pullback/tolerance — and bar_close <= pe_level
- PE · nifty_three_phase.py:1760 · invalidation/before_arm — elif bar_close > pe_level:

Exact reproducible case fixture:
```json
{
  "case": {
    "id": "pe_reclaim",
    "revision": 1,
    "title": "PE: pullback closes above the broken level",
    "question": "The 09:25 green pullback closes at 108.50, back above the broken 100.00 level. Should the PE setup still arm, or does the close invalidate the idea?",
    "rule": "pullback",
    "side": "PE",
    "levels": [
      100.0
    ],
    "settings": {},
    "bars": [
      {
        "time": "2026-11-16 09:15",
        "open": 101.0,
        "high": 102.0,
        "low": 100.0,
        "close": 100.5,
        "expected_ce": "",
        "expected_pe": ""
      },
      {
        "time": "2026-11-16 09:20",
        "open": 100.5,
        "high": 101.0,
        "low": 96.0,
        "close": 96.5,
        "expected_ce": "",
        "expected_pe": "breakout"
      },
      {
        "time": "2026-11-16 09:25",
        "open": 96.5,
        "high": 109.0,
        "low": 96.2,
        "close": 108.5,
        "expected_ce": "",
        "expected_pe": "invalidated"
      },
      {
        "time": "2026-11-16 09:30",
        "open": 108.5,
        "high": 108.8,
        "low": 92.5,
        "close": 93.0,
        "expected_ce": "",
        "expected_pe": "breakout"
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
      "ce": "",
      "pe": "breakout",
      "signal_ce": false,
      "signal_pe": false
    },
    {
      "time": "2026-11-16 09:25",
      "ce": "",
      "pe": "invalidated",
      "signal_ce": false,
      "signal_pe": false
    },
    {
      "time": "2026-11-16 09:30",
      "ce": "",
      "pe": "breakout",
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

