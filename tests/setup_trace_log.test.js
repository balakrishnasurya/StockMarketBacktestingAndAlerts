const { test } = require('node:test');
const assert = require('node:assert/strict');
const stl = require('../static/setup_trace_log.js');

function trace(overrides = {}) {
  const base = {
    id: 'auto-1',
    seq: 1,
    date: '2026-12-11',
    side: 'CE',
    variant: 'auto',
    result: 'PENDING',
    phase1: {
      level: 25646.3, tag: 'WM', kind: 'resistance', level_count: 25,
      built_at: '09:15', support: 25572.63, resistance: 25646.3,
    },
    phase2: {
      breakout: { time: '09:25', level: 25646.3, bar: 2 },
      armed: null, wick: null, trigger: null, end: null,
      events: [{ time: '09:25', kind: 'breakout', level: 25646.3, bar: 2 }],
    },
    phase3: { gate: 'NOT_REACHED', threshold: 12, source: 'none' },
    paper: null,
  };
  return {
    ...base,
    ...overrides,
    phase1: { ...base.phase1, ...(overrides.phase1 || {}) },
    phase2: { ...base.phase2, ...(overrides.phase2 || {}) },
    phase3: { ...base.phase3, ...(overrides.phase3 || {}) },
  };
}

const plan = { entry: 25672.5, stop: 25642.5, target: 25717.5, basis: 'nifty_index' };

function triggered(overrides = {}) {
  return trace({
    result: 'PASS',
    phase2: {
      breakout: { time: '09:25', level: 25646.3, bar: 2 },
      armed: { time: '09:30', pullback: 25660, trigger_level: 25670, bar: 3, position_plan: plan },
      trigger: { time: '09:40', entry: plan.entry, stop: plan.stop, target: plan.target, bar: 5 },
      events: [
        { time: '09:25', kind: 'breakout', level: 25646.3, bar: 2 },
        { time: '09:30', kind: 'armed', pullback: 25660, bar: 3 },
        { time: '09:40', kind: 'trigger', entry: plan.entry, bar: 5 },
      ],
    },
    phase3: { gate: 'PASS', diff: 27, threshold: 12, observed_at: '09:40', strike: 25650, source: 'live' },
    paper: {
      entry: plan.entry, stop: plan.stop, target: plan.target, exit: plan.target,
      r: 1.5, reason: 'target', state: 'closed', entry_time: '09:40', exit_time: '10:15',
      entry_epoch: 1000, exit_epoch: 3000, gate_applied: false,
    },
    ...overrides,
  });
}

test('setup status maps every backend result onto a KPI bucket', () => {
  assert.equal(stl.statusOf(triggered({ result: 'PASS' })), 'pass');
  assert.equal(stl.statusOf(triggered({ result: 'BLOCK', paper: null })), 'blocked');
  assert.equal(stl.statusOf(triggered({ result: 'UNKNOWN', paper: null })), 'unknown');
  assert.equal(stl.statusOf(trace({ result: 'EXPIRED', phase2: { end: { time: '10:00', kind: 'expired' } } })), 'expired');
  assert.equal(stl.statusOf(trace({ result: 'INVALIDATED', phase2: { end: { time: '10:55', kind: 'invalidated' } } })), 'expired');
  assert.equal(stl.statusOf(trace({ result: 'PENDING' })), 'pending');
  assert.equal(stl.statusOf(null), 'pending');
});

test('a frozen PASS/INVALIDATED result never outvotes the Phase-2 lifecycle', () => {
  // The persisted trace store can keep an earlier run's PASS on a setup that
  // never triggered this session; phase 2 is the truth for the row.
  const stalePass = trace({ result: 'PASS', phase2: { end: { time: '11:20', kind: 'invalidated' } } });
  assert.equal(stl.statusOf(stalePass), 'expired');
  assert.equal(stl.outcomeOf(stalePass).label, 'Invalidated');
  assert.equal(stl.gateOf(stalePass).gate, 'NOT_REACHED');
  const armedPass = trace({ result: 'PASS', phase2: { armed: { time: '12:50', pullback: 25850, trigger_level: 25864 } } });
  assert.equal(stl.statusOf(armedPass), 'pending');
  assert.equal(stl.outcomeOf(armedPass).label, 'Pending');
  assert.equal(stl.pipelineOf(armedPass)[0].state, 'pass');
  assert.equal(stl.pipelineOf(armedPass)[1].state, 'pending');
});

test('track lanes keep curated rows CURATED and auto rows on their timeframe tag', () => {
  assert.equal(stl.laneOf(trace({ variant: 'curated', phase1: { tag: 'WM' } })), 'CURATED');
  assert.equal(stl.laneOf(trace({ variant: 'auto', phase1: { tag: 'WDM' } })), 'WDM');
  assert.equal(stl.laneOf(trace({ variant: 'auto', phase1: { tag: '' } })), 'AUTO');
  assert.equal(stl.laneOf(null), 'AUTO');
});

test('rows project level/type, side labels and searchable text', () => {
  const row = stl.buildRow(trace(), null);
  assert.equal(row.setupNum, '#01');
  assert.equal(row.lane, 'WM');
  assert.equal(row.side, 'LONG CE');
  assert.equal(row.direction, 'long');
  assert.equal(row.level, 25646.3);
  assert.equal(row.levelType, 'RES');
  assert.equal(row.levels.meta, 'WM · 25 levels · built 09:15');
  assert.ok(row.searchText.includes('wm'));
  assert.ok(row.searchText.includes('25,646.30'));
  const short = stl.buildRow(trace({ side: 'PE', phase1: { kind: 'support' } }), null);
  assert.equal(short.side, 'SHORT PE');
  assert.equal(short.levelType, 'SUP');
});

test('paper outcomes carry R, index-point translation and tone', () => {
  const hit = stl.outcomeOf(triggered());
  assert.equal(hit.label, 'TP Hit');
  assert.equal(hit.detail, '+1.50R');
  assert.equal(hit.tone, 'emerald');
  assert.equal(hit.rank, 5);
  assert.equal(hit.points, 45);
  const shortHit = stl.outcomeOf(triggered({ side: 'PE', paper: { state: 'closed', reason: 'target', r: 2, entry: 100, exit: 55 } }));
  assert.equal(shortHit.points, 45);
  const stopped = stl.outcomeOf(triggered({ phase3: { gate: 'PASS' }, paper: { state: 'closed', reason: 'stop', r: -1, entry: 100, exit: 70 } }));
  assert.equal(stopped.label, 'SL Hit');
  assert.equal(stopped.tone, 'rose');
  assert.equal(stopped.detail, '-1.00R');
  const open = stl.outcomeOf(triggered({ paper: { state: 'open', reason: 'end_of_data', r: 0.4, entry: 100, exit: 112, entry_time: '10:00' } }));
  assert.equal(open.label, 'Open');
  assert.equal(open.detail, '+0.40R');
});

test('non-paper results use the outcome badge without inventing a P&L', () => {
  for (const [result, label, tone] of [
    ['PASS', 'Passed', 'emerald'],
    ['BLOCK', 'Blocked', 'rose'],
    ['UNKNOWN', 'Unknown', 'violet'],
  ]) {
    const outcome = stl.outcomeOf(triggered({ result, paper: null }));
    assert.equal(outcome.label, label);
    assert.equal(outcome.tone, tone);
    assert.equal(outcome.detail, '');
    assert.equal(outcome.pnl, null);
  }
  const invalidated = stl.outcomeOf(trace({ result: 'INVALIDATED', phase2: { end: { time: '10:55', kind: 'invalidated' } } }));
  assert.equal(invalidated.label, 'Invalidated');
  assert.equal(invalidated.tone, 'rose');
  const expired = stl.outcomeOf(trace({ result: 'EXPIRED', phase2: { end: { time: '10:00', kind: 'expired' } } }));
  assert.equal(expired.label, 'Expired');
  assert.equal(expired.tone, 'slate');
  const pending = stl.outcomeOf(trace({ result: 'PENDING' }));
  assert.equal(pending.label, 'Pending');
  assert.equal(pending.tone, 'amber');
});

test('a pending setup reads the live gate snapshot while an ended setup does not', () => {
  const pending = trace({
    result: 'PENDING',
    phase3: { gate: 'NOT_REACHED', threshold: 12 },
    phase3_current: { gate: 'PASS', diff: 14.6, threshold: 12, observed_at: '13:12', strike: 25700, source: 'live' },
  });
  const gate = stl.gateOf(pending);
  assert.equal(gate.current, true);
  assert.equal(gate.frozen, false);
  assert.equal(gate.state, 'pending');
  assert.match(gate.title, /^Watching/);
  assert.match(gate.meta, /live snapshot/);

  // The frozen breakout/armed snapshot must not resurrect a gate for a setup
  // that already expired without a trigger.
  const ended = trace({
    result: 'EXPIRED',
    phase2: { end: { time: '10:00', kind: 'expired' } },
    phase3: { gate: 'NOT_REACHED', threshold: 12 },
    phase3_armed: { gate: 'PASS', diff: 54.5, threshold: 12, observed_at: '09:55', source: 'live' },
  });
  const closed = stl.gateOf(ended);
  assert.equal(closed.gate, 'NOT_REACHED');
  assert.equal(closed.state, 'skip');
  assert.equal(closed.current, false);
});

test('an ARM-time gate snapshot is frozen, and a live observation wins over it', () => {
  const armed = trace({
    result: 'PENDING',
    phase2: { armed: { time: '09:55', pullback: 25660, trigger_level: 25670 } },
    phase3: { gate: 'NOT_REACHED', threshold: 12 },
    phase3_armed: { gate: 'PASS', diff: 14.6, threshold: 12, observed_at: '09:55', strike: 25700, source: 'live' },
  });
  const frozen = stl.gateOf(armed);
  assert.equal(frozen.current, false);
  assert.equal(frozen.frozen, true);
  assert.equal(frozen.state, 'pending');
  assert.match(frozen.title, /^Arm snapshot/);
  assert.match(frozen.meta, /arm-time snapshot/);
  // A frozen UNKNOWN is not an outcome either.
  const unknown = stl.gateOf(trace({
    result: 'PENDING',
    phase2: { armed: { time: '09:55', pullback: 25660, trigger_level: 25670 } },
    phase3_armed: { gate: 'UNKNOWN', threshold: 12, observed_at: '09:55', source: 'live' },
  }));
  assert.equal(unknown.state, 'pending');
  assert.match(unknown.title, /^Arm snapshot/);

  const live = stl.gateOf({ ...armed, phase3_current: { gate: 'PASS', diff: 18, threshold: 12, observed_at: '13:10', strike: 25700, source: 'live' } });
  assert.equal(live.current, true);
  assert.equal(live.frozen, false);
  assert.match(live.title, /^Watching/);
});

test('pipeline steps reflect phase 1/2/3 state', () => {
  const running = stl.pipelineOf(trace());
  assert.deepEqual(running.map((step) => step.state), ['pass', 'pending', 'skip']);
  const passed = stl.pipelineOf(triggered());
  assert.deepEqual(passed.map((step) => step.state), ['pass', 'pass', 'pass']);
  const expired = stl.pipelineOf(trace({ result: 'INVALIDATED', phase2: { end: { time: '10:55', kind: 'invalidated' } } }));
  assert.deepEqual(expired.map((step) => step.state), ['pass', 'fail', 'skip']);
  assert.equal(stl.pipelineOf(triggered())[2].title.includes('03 OI Gate'), true);
});

test('R:R is hidden until Phase 2 triggers, even when a plan exists', () => {
  const armed = trace({
    result: 'PENDING',
    phase2: { armed: { time: '09:30', pullback: 25660, trigger_level: 25670, position_plan: plan } },
  });
  const planned = { entry: plan.entry, stop: plan.stop, target: plan.target, rr: 1.5, planned: true };
  const pendingRow = stl.buildRow(armed, planned);
  assert.equal(pendingRow.rr, null);
  assert.equal(pendingRow.trade.entry, plan.entry);
  const triggeredRow = stl.buildRow(triggered(), { ...plan, rr: 1.5, planned: false });
  assert.equal(triggeredRow.rr, 1.5);
});

test('filters combine status, hide-no-trade, lane, side and search', () => {
  const rows = [
    stl.buildRow(triggered({ id: 'a', seq: 1, variant: 'auto', phase1: { tag: 'WM' } }), { ...plan, rr: 1.5, planned: false }),
    stl.buildRow(trace({ id: 'b', seq: 2, result: 'EXPIRED', side: 'PE', variant: 'curated', phase2: { end: { time: '10:55', kind: 'expired' } } }), null),
    stl.buildRow(trace({ id: 'c', seq: 3, result: 'PENDING', variant: 'auto', phase1: { tag: 'WDM', level: 25776.1 } }), null),
  ];
  assert.equal(stl.filterRows(rows, {}).length, 3);
  assert.equal(stl.filterRows(rows, { status: 'pass' }).length, 1);
  assert.equal(stl.filterRows(rows, { hideNoTrade: true }).length, 2);
  assert.equal(stl.filterRows(rows, { lane: 'CURATED' }).length, 1);
  assert.equal(stl.filterRows(rows, { lane: 'WDM' }).length, 1);
  assert.equal(stl.filterRows(rows, { side: 'short' }).length, 1);
  assert.equal(stl.filterRows(rows, { search: '25776' }).length, 1);
  assert.equal(stl.filterRows(rows, { search: '#02' }).length, 1);
  assert.equal(stl.filterRows(rows, { search: 'tp hit' }).length, 1);
});

test('sorting supports time, setup, level, R:R and outcome with stable ties', () => {
  const rows = [
    stl.buildRow(trace({ id: 'late', seq: 3, phase2: { breakout: { time: '13:00' } } }), null),
    stl.buildRow(trace({ id: 'early', seq: 1, phase2: { breakout: { time: '09:25' } }, phase1: { level: 25900 } }), null),
    stl.buildRow(triggered({ id: 'trade', seq: 2 }), { ...plan, rr: 1.5, planned: false }),
  ];
  assert.deepEqual(stl.sortRows(rows, 'time', 'asc').map((row) => row.uid), ['early', 'trade', 'late']);
  assert.deepEqual(stl.sortRows(rows, 'time', 'desc').map((row) => row.uid), ['late', 'early', 'trade']);
  assert.deepEqual(stl.sortRows(rows, 'level', 'desc').map((row) => row.uid)[0], 'early');
  assert.equal(stl.sortRows(rows, 'rr', 'desc')[0].uid, 'trade');
  assert.equal(stl.sortRows(rows, 'outcome', 'desc')[0].uid, 'trade');
  // Unknown sort keys fall back to chronological order.
  assert.deepEqual(stl.sortRows(rows, 'nope', 'asc').map((row) => row.uid), ['early', 'trade', 'late']);
});

test('lane options put curated last and counts bucket every status', () => {
  const rows = [
    stl.buildRow(trace({ id: '1', variant: 'curated' }), null),
    stl.buildRow(trace({ id: '2', variant: 'auto', phase1: { tag: 'WM' } }), null),
    stl.buildRow(trace({ id: '3', variant: 'auto', phase1: { tag: 'WDM' } }), null),
    stl.buildRow(trace({ id: '4', result: 'INVALIDATED', variant: 'auto', phase1: { tag: 'WM' }, phase2: { end: { time: '10:55', kind: 'invalidated' } } }), null),
  ];
  assert.deepEqual(stl.laneOptions(rows), ['WM', 'WDM', 'CURATED']);
  assert.deepEqual(stl.statusCounts(rows), { all: 4, pass: 0, pending: 3, expired: 1, unknown: 0, blocked: 0 });
});

test('timeline keeps the gate at the trigger and orders paper events', () => {
  const row = stl.buildRow(triggered(), { ...plan, rr: 1.5, planned: false });
  const messages = row.timeline.map((event) => `${event.time} ${event.message}`);
  assert.deepEqual(messages, [
    '09:15 Built 25 levels',
    '09:25 Breakout 25,646.3',
    '09:30 Armed · pullback 25,660.0',
    '09:40 Trigger 25,672.5',
    '09:40 OI gate PASS',
    '09:40 Paper entry 25,672.5',
    '10:15 Paper exit 25,717.5 · TP hit',
  ]);
});

test('paper gate_applied=false is carried into the drawer projection', () => {
  const projected = stl.buildRow(triggered(), { ...plan, rr: 1.5, planned: false });
  assert.equal(projected.paper.gateApplied, false);
  const gated = triggered({ paper: { ...triggered().paper, gate_applied: true } });
  assert.equal(stl.buildRow(gated, { ...plan, rr: 1.5, planned: false }).paper.gateApplied, true);
  // A planned (unfilled) position is not a paper trade and has no gate flag.
  const planned = stl.buildRow(trace({ result: 'PENDING', phase2: { armed: { time: '09:30', pullback: 25660, trigger_level: 25670, position_plan: plan } } }), { ...plan, rr: 1.5, planned: true });
  assert.equal(planned.paper.gateApplied, null);
});

test('projection never mutates the trace payload', () => {
  const payload = triggered();
  const before = JSON.stringify(payload);
  stl.buildRows([payload], { positionFor: () => ({ ...plan, rr: 1.5, planned: false }) });
  stl.pipelineOf(payload);
  stl.timelineOf(payload);
  assert.equal(JSON.stringify(payload), before);
});

test('CSV cells neutralise spreadsheet formulas, quotes and newlines', () => {
  assert.equal(stl.csvCell('=SUM(A1:A4)'), "'=SUM(A1:A4)");
  assert.equal(stl.csvCell('+CMD'), "'+CMD");
  assert.equal(stl.csvCell('-2+3+cmd'), "'-2+3+cmd");
  assert.equal(stl.csvCell('@x'), "'@x");
  // Signed numbers are data, not formulas: keep them numeric for Excel.
  assert.equal(stl.csvCell('-1.50'), '-1.50');
  assert.equal(stl.csvCell('-24'), '-24');
  assert.equal(stl.csvCell('plain'), 'plain');
  assert.equal(stl.csvCell('a,b'), '"a,b"');
  assert.equal(stl.csvCell('a"b'), '"a""b"');
  assert.equal(stl.csvCell('a\nb'), '"a\nb"');
  assert.equal(stl.csvCell(null), '');
});

test('CSV export carries the visible rows with their phase and gate state', () => {
  const rows = [stl.buildRow(triggered(), { ...plan, rr: 1.5, planned: false })];
  const csv = stl.csvFor(rows);
  const lines = csv.split('\n');
  assert.equal(lines.length, 2);
  assert.match(lines[0], /^setup,lane,time_ist,side,key_level/);
  const cells = lines[1].split(',');
  assert.equal(cells[0], '#01');
  assert.equal(cells[1], 'WM');
  assert.equal(cells[2], '09:25');
  assert.equal(cells[3], 'LONG CE');
  assert.equal(cells[4], '25646.30');
  assert.equal(cells[10], '1.50');
  assert.equal(cells[11], 'pass');
  assert.equal(cells[12], 'TP Hit');
  assert.equal(cells[13], '1.50');
  assert.equal(cells[14], '45.0');
  // A losing R stays a signed number instead of becoming a formula-guarded text.
  const losing = stl.buildRow(triggered({ paper: { state: 'closed', reason: 'stop', r: -1, entry: 100, exit: 70 } }), { ...plan, rr: 1.5, planned: false });
  assert.equal(stl.csvFor([losing]).split('\n')[1].split(',')[13], '-1.00');
});

test('empty and malformed payloads project safely', () => {
  assert.deepEqual(stl.buildRows(null), []);
  assert.deepEqual(stl.buildRows([null, undefined, 'nope']), []);
  assert.equal(stl.buildRow(null, null), null);
  assert.equal(stl.fmtPrice(25646.3), '25,646.30');
  assert.equal(stl.fmtShort(25646.3), '25,646.3');
  assert.equal(stl.fmtPrice(null), '—');
});

