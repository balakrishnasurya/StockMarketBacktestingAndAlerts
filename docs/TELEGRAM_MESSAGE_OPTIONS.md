# Telegram Alert Messages — Design Options

Status: **Option C1 implemented.** The sender now uses the C1 ticket with the OI gate block.
C2 and C3 below are kept as alternatives; switching is a small formatter change.

Revision: added `OI gate`, `Strike` and `Diff (min …)` rows to the ticket.

---

## 1. What is wrong with the current message

Current example:

```text
🔴 NIFTY PE TRIGGER · CURATED
Entry 24,746.98 · Level 24,771.34
DM · support
OI gate UNKNOWN · min 12.00L
Paper entry 24,746.98 · stop 24,764.01 · target 24,721.45 · closed +1.50R
Spot 24,695.10 · -0.33% · PCR 0.98 · VIX 12.5
Bar 14:25 IST · Intrabar
NIFTY Live Desk · alert only, no auto-order.
```

Problems:

1. **The first line is not the alert.** A phone notification only shows the first 1–2 lines, and
   currently those lines are "PE TRIGGER · CURATED" + a duplicate level line. The entry price — the
   one number a trader needs — is buried.
2. **Entry is printed twice** (`Entry` and `Paper entry`).
3. **Simulation language leaks in.** `Paper … closed +1.50R` is a hypothetical outcome. At alert
   time the trade has just opened, so showing a result is confusing.
4. **Internal shorthand.** `DM · support`, `UNKNOWN · min 12.00L`, `Bar … · Intrabar` are desk
   internals, not message content.
5. **Context noise.** Spot, change %, PCR, VIX and basis are repeated on every alert even when
   nothing changed.
6. **Weak hierarchy.** Eight lines, five separators, no clear "entry / stop / target" block.
7. **Track in the title.** `CURATED` is useful but should be a small tag, not part of the headline.

Goal: **one glance = side + entry + stop + target + time**, with everything else optional.

---

## 2. Information hierarchy

### Must show
- **Side** — NIFTY CE (bullish) or PE (bearish)
- **Entry** — the trigger level
- **Stop** — invalidation
- **Target** — 1.5R plan
- **Time** — 5-minute bar label (14:25) to match the desk

### Small tag (one short line)
- **R:R** (`1:1.5`)
- **OI gate** — PASS / BLOCK only; hide UNKNOWN and "min 12.00L"
- **Track** — `Curated` / `Auto`, shown only when both tracks are enabled

### Optional (one style only)
- **Why** — "Broke support 24,771.34"
- **Market context** — spot, PCR, VIX

### Drop by default
- `Paper … closed +xR` (simulation outcome)
- Level tags (`DM`, `W`, `D`)
- Basis (`Intrabar` / `Bar close`) — it is a setting, not per-alert news
- Duplicate entry, raw gate internals, "min 12.00L"
- Long disclaimer; replace with a short `No auto-order.` line

**Example values used below:** NIFTY PE · entry 24,746.98 · stop 24,764.01 · target 24,721.45 ·
risk 17.03 pts · R:R 1:1.5 · gate PASS · track Curated · bar 14:25 IST.

> Time convention: the desk labels an event with the bar's **start** time (14:25). The trigger is
> confirmed at the bar close (14:30). All mockups below use **14:25** to match the desk. Say the word
> if you prefer the confirmation time (14:30) instead.

---

## Option A — Pulse (shortest)

```text
🔴 NIFTY PE · 24,746.98
SL 24,764.01 · TP 24,721.45 · 1:1.5
14:25 IST · OI PASS
```

- **3 lines, no disclaimer.**
- Best for: experienced users who only want the numbers; lock-screen speed.
- Trade-off: no "trigger" wording, no track, no safety footer.

Optional 4th line if you want the disclaimer: `No auto-order.`

---

## Option B — Signal card (recommended)

```text
🔴 NIFTY PE TRIGGER · Entry 24,746.98
SL 24,764.01 · TP 24,721.45 · 1:1.5
14:25 IST · Curated · OI gate PASS
Alert only — no auto-order.
```

- **4 lines.**
- First line already answers *what + where* in the notification preview.
- One plan line; one metadata line; one short safety line.
- Track included only when both Auto and Curated are enabled.
- Gate shown as `PASS` / `BLOCK`; omitted if unknown.
- Best for: everyday use — clean, complete, still short.

This is the recommendation.

---

## Option C — Order ticket + OI gate (selected)

The plan rows stay exactly as before; the gate detail gets its own block under a second separator.

### C1 — Gate block, one row per value (recommended)

```text
🔴 NIFTY PE · TRIGGER
──────────────────
Entry    25,632.10
Stop     25,649.45
Target   25,606.08
Risk     17.35 pts
R:R      1:1.5
──────────────────
OI gate  BLOCK
Strike   25,650
Diff     3.41L  (min 12.00L)
──────────────────
14:25 IST · Curated
```

- **12 lines.** Plan and gate are visually separate, so the blocked status cannot be missed.
- `Strike` is the gate's reference OI strike; `Diff` is the call/put OI difference in lakh
  contracts, with the configured threshold in parentheses.
- **PASS** renders the same way with `PASS` and the passing diff:
  `OI gate  PASS` / `Strike   25,650` / `Diff     12.36L  (min 12.00L)`.
- **UNKNOWN / NOT_REACHED / no ladder** hides the whole gate block (header + rows), leaving the
  clean plan ticket. This removes today's `UNKNOWN · min 12.00L` noise.
- If `strike` or `diff` is missing, drop only that row.
- Best for: disciplined ticket format; blocked setups are explicit.

### C2 — Compact gate, two rows

```text
🔴 NIFTY PE · TRIGGER
──────────────────
Entry    25,632.10
Stop     25,649.45
Target   25,606.08
Risk     17.35 pts
R:R      1:1.5
──────────────────
OI gate  BLOCK · strike 25,650
Diff     3.41L  (min 12.00L)
──────────────────
14:25 IST · Curated
```

- **11 lines.** Saves one row; still keeps `BLOCK` on the gate line.
- Best for: slightly shorter, but less column-uniform than C1.

### C3 — Literal single gate line

```text
🔴 NIFTY PE · TRIGGER
──────────────────
Entry    25,632.10
Stop     25,649.45
Target   25,606.08
Risk     17.35 pts
R:R      1:1.5
──────────────────
OI gate BLOCK · strike 25,650 · diff 3.41L (min 12.00L)
──────────────────
14:25 IST · Curated
```

- **Exact wording you gave**, on one line.
- Best for: literal/full-sentence gate detail.
- Trade-off: the gate line is ~60 characters, so on a phone it wraps inside the ticket and breaks
  the clean column look. C1/C2 are safer for mobile.

Both C1 and C2 use a coherent example: PE entry 25,632.10, stop 25,649.45 (17.35 pts risk),
target 25,606.08 (1.5R = 26.02 pts), OI reference strike 25,650, diff 3.41L vs 12.00L threshold.
The desk time and track stay on the last line to match the existing event log.

---

## Option D — Signal + reason (context)

```text
🔴 NIFTY PE TRIGGER
Entry 24,746.98 · 14:25 IST
SL 24,764.01 · TP 24,721.45 · 1:1.5
Broke support 24,771.34 · Curated · OI PASS
NIFTY 24,695.10 (-0.33%) · PCR 0.98
Alert only — no auto-order.
```

- **6 lines.**
- Adds *why* (the broken Phase-1 level) and one line of market context.
- Best for: discretionary review; understanding the setup after the fact.
- Trade-off: the extra lines add noise on repeat alerts; spot/PCR/VIX rarely change the decision.

---

## 5. Comparison

| | A · Pulse | B · Card | C · Ticket | D · Reason |
|---|---|---|---|---|
| Lines | 3 | 4 | 12 / 11 | 6 |
| Entry / SL / TP / R:R | ✓ | ✓ | ✓ | ✓ |
| Time | ✓ | ✓ | ✓ | ✓ |
| Track + OI gate | gate only | ✓ | ✓ | ✓ |
| Why / market context | – | – | – | ✓ |
| Safety footer | – | ✓ | optional | ✓ |
| Best for | speed | everyday | precision | review |

---

## 6. Implementation notes for the revised C

1. **Use the track's signal plan** (`tracks.<variant>.signals`, matched by side + time) for
   stop/target/risk. Fall back to the trace's paper levels, then omit the plan rows if neither exists.
2. **Compute R:R** from stop/target (`1:1.5`), rounded to one decimal.
3. **Gate fields** come from `traces.items[].phase3`: `gate`, `strike`, `diff`, `threshold`.
   Use `payload["oi_gate"]["threshold"]` as a fallback for the parentheses value.
4. **Gate visibility**: show the gate block only for `PASS` / `BLOCK`. Hide `UNKNOWN`,
   `NOT_REACHED`, and missing ladders entirely.
5. **Format**: `Diff  3.41L  (min 12.00L)` — two spaces before the parenthesis keeps the column
   readable in the monospace block. Values are already rounded by the desk.
6. **Ticket rendering**: send the table lines inside Telegram `<pre>` so column alignment survives.
   The headline and footer stay normal HTML text.
7. **Track**: keep `· Curated` / `· Auto` on the footer line. Drop it only if you prefer the shortest
   possible footer when a single track is enabled.
8. **No paper outcome, tags, basis, spot/PCR/VIX** in this style.
9. **Missing data**: drop the affected row rather than printing `—` / `UNKNOWN`.
10. **Optional disclaimer**: append one italic line `Alert only — no auto-order.` below the ticket
    if you want it on every alert. It is not in the mockups above.

### Optional extra

Add a **style selector** in the NIFTY Telegram strip (`Pulse / Card / Ticket / Reason`), stored as
`nifty_notify_style`. The **Send test** button would then send a sample trigger in the selected style
so each option can be checked on the phone before going live. This makes the choice reversible without
a restart.

### One behaviour question

When both **Auto** and **Curated** tracks are enabled, the same bar can fire twice and currently
sends **two messages** (one per track). Choose one:

- **a)** Keep both messages, distinguished by a small `Auto` / `Curated` tag (current behaviour).
- **b) Prefer Curated**: send the curated trigger; fall back to Auto only if curated has no trigger
  on that bar. *(Recommended — fewer duplicates.)*
- **c)** Merge both tracks into one message that lists the tracks.

---

## 7. Implemented / remaining decisions

**Implemented in `services/nifty_notifier.py`:**
- C1 gate block (three aligned rows), shown only for `PASS` / `BLOCK`.
- Plan rows from `tracks.<variant>.signals`, falling back to the trace paper levels.
- Track name (`Auto` / `Curated`) on the footer; no paper outcome, tags, basis, spot/PCR/VIX.
- Missing `strike` / `diff` rows are dropped individually.

**Still open (behavioural, not layout):**
1. **Time convention** — bar label `14:25` (current, matches the event log) or confirmation time
   `14:30`.
2. **Auto + Curated duplicate** behaviour when both tracks are enabled (a / b / c above). Current
   behaviour is **(a) two messages**, one per track.
3. Optional — append the `Alert only — no auto-order.` line under the ticket.
4. Optional — make **Send test** emit a sample ticket in the current format instead of only the
   connectivity message.

C2 (compact gate) and C3 (literal one-line gate) remain one-line formatter alternatives if the C1
column look is not what you want on the phone.
