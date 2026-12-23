/* Setup Trace Log v2 — the live and replay desks' expandable setup-trace table.
 *
 * The Phase-1 → 2 → 3 trace payload from /api/nifty/live already carries every
 * field the card needs (phase1 level/tag, phase2 breakout/armed/trigger/end,
 * phase3 gate, paper outcome). This module projects that payload into one
 * table row per setup, keeps the card's filter/sort/expand state in one place,
 * and renders the markup. The pure projection helpers are exported so the
 * node test suite can exercise them without a DOM.
 *
 * Trace dicts are treated as read-only: nothing here mutates a payload.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.SetupTraceLog = api;
}(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const KPI_ORDER = ['all', 'pass', 'pending', 'expired', 'unknown', 'blocked'];
  const KPI_LABELS = {
    all: 'All',
    pass: 'Pass',
    pending: 'Pending',
    expired: 'Expired / Invalid',
    unknown: 'Unknown',
    blocked: 'Blocked',
  };
  const KPI_DOTS = { all: 'slate', pass: 'pos', pending: 'warn', expired: 'muted', unknown: 'violet', blocked: 'neg' };
  const REASON_LABELS = {
    target: 'TP hit',
    stop: 'SL hit',
    stop_loss: 'SL hit',
    session_end: 'Session exit',
    end_of_data: 'Mark to market',
  };
  const SOURCE_LABELS = {
    recorded: 'Recorded Live',
    historical: 'Historical Upstox',
    synthetic: 'Synthetic',
    live: 'live snapshot',
    late_snapshot: 'late snapshot',
    replay: 'replay OI',
    none: 'not captured',
  };

  /* ── small formatters ─────────────────────────────────────────────── */
  function finite(value) {
    if (value == null || value === '') return null;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  }

  const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, (character) => ESCAPES[character]);
  }

  function fmtPrice(value) {
    const number = finite(value);
    if (number === null) return '—';
    return number.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function fmtShort(value) {
    const number = finite(value);
    if (number === null) return '—';
    return number.toLocaleString('en-IN', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  }

  function fmtR(value) {
    const number = finite(value);
    if (number === null) return '—';
    return `${number >= 0 ? '+' : ''}${number.toFixed(2)}R`;
  }

  function fmtPoints(value) {
    const number = finite(value);
    if (number === null) return '';
    return `${number >= 0 ? '+' : ''}${number.toFixed(1)} pts`;
  }

  function fmtSignedLakh(value) {
    const number = finite(value);
    if (number === null) return '—';
    return `${number >= 0 ? '+' : ''}${number.toFixed(1)}L`;
  }

  function pad2(value) {
    const number = Number(value);
    return String(Number.isFinite(number) ? number : 0).padStart(2, '0');
  }

  function shortTime(value) {
    return String(value == null ? '' : value).slice(0, 5);
  }

  function asLower(value) {
    return String(value == null ? '' : value).trim().toLowerCase();
  }

  /* ── trace projection ─────────────────────────────────────────────── */
  function statusOf(trace) {
    const p2 = (trace && trace.phase2) || {};
    const result = String((trace && trace.result) || 'PENDING').toUpperCase();
    const triggered = Boolean(p2.trigger) || Boolean(trace && trace.paper);
    if (!triggered) {
      // The merged trace store can freeze a PASS/BLOCK/UNKNOWN result from an
      // earlier run on a setup that never triggered. Phase 2 is the lifecycle
      // truth: no trigger + an end is expired/invalidated, otherwise pending.
      if (p2.end) return 'expired';
      return 'pending';
    }
    if (result === 'PASS') return 'pass';
    if (result === 'BLOCK') return 'blocked';
    if (result === 'UNKNOWN') return 'unknown';
    if (result === 'EXPIRED' || result === 'INVALIDATED') return 'expired';
    return 'pending';
  }

  // A curated-track setup reads as CURATED. An auto-track setup is identified
  // by the Phase-1 timeframe tag that produced it (WM, WDM, …), exactly the
  // way the auto ladder labels its levels; untagged auto rows fall back to AUTO.
  function laneOf(trace) {
    const variant = asLower(trace && trace.variant) || 'auto';
    if (variant === 'curated') return 'CURATED';
    const tag = String((trace && trace.phase1 && trace.phase1.tag) || '').trim().toUpperCase();
    return tag || 'AUTO';
  }

  function directionOf(trace) {
    return String((trace && trace.side) || '').toUpperCase() === 'PE' ? 'short' : 'long';
  }

  function sideLabel(trace) {
    return directionOf(trace) === 'long' ? 'LONG CE' : 'SHORT PE';
  }

  function reasonLabel(reason) {
    const key = asLower(reason);
    return REASON_LABELS[key] || (key ? key.replace(/_/g, ' ') : 'closed');
  }

  function levelTypeOf(trace) {
    const p1 = (trace && trace.phase1) || {};
    const level = finite(p1.level);
    const support = finite(p1.support);
    const resistance = finite(p1.resistance);
    const kind = asLower(p1.kind);
    if (kind === 'resistance') return 'RES';
    if (kind === 'support') return 'SUP';
    if (level !== null && resistance !== null && Math.abs(resistance - level) < 0.01) return 'RES';
    if (level !== null && support !== null && Math.abs(support - level) < 0.01) return 'SUP';
    return level === null ? '—' : 'LVL';
  }

  function levelsOf(trace) {
    const p1 = (trace && trace.phase1) || {};
    const level = finite(p1.level);
    const title = level === null ? 'No level context' : `${fmtPrice(level)} · ${levelTypeOf(trace)}`;
    const meta = [
      p1.tag ? String(p1.tag).toUpperCase() : '',
      finite(p1.level_count) !== null ? `${Number(p1.level_count)} levels` : '',
      p1.built_at ? `built ${shortTime(p1.built_at)}` : '',
    ].filter(Boolean).join(' · ');
    return { level, title, meta: meta || 'Phase-1 ladder context unavailable' };
  }

  function patternOf(trace) {
    const p2 = (trace && trace.phase2) || {};
    const trigger = p2.trigger || null;
    const armed = p2.armed || null;
    const wick = p2.wick || null;
    const end = p2.end || null;
    if (trigger) {
      const entry = finite(trigger.entry);
      const meta = [
        finite(trigger.stop) !== null ? `SL ${fmtShort(trigger.stop)}` : '',
        finite(trigger.target) !== null ? `TP ${fmtShort(trigger.target)}` : '',
      ].filter(Boolean).join(' · ');
      return {
        state: 'pass',
        title: `Triggered ${shortTime(trigger.time) || '—'}`,
        meta: meta || (entry !== null ? `Entry ${fmtShort(entry)}` : 'Trigger recorded'),
      };
    }
    if (end) {
      const kind = asLower(end.kind) || 'expired';
      return {
        state: 'fail',
        title: `${kind === 'invalidated' ? 'Invalidated' : 'Expired'} ${shortTime(end.time) || '—'}`,
        meta: end.text ? String(end.text) : 'Phase 2 closed without a trigger',
      };
    }
    if (armed) {
      const pullback = finite(armed.pullback);
      const triggerLevel = finite(armed.trigger_level != null ? armed.trigger_level : p2.trigger_level);
      const meta = [
        pullback !== null ? `pullback ${fmtShort(pullback)}` : '',
        triggerLevel !== null ? `trigger ${fmtShort(triggerLevel)}` : '',
      ].filter(Boolean).join(' · ');
      return { state: 'pending', title: `Armed ${shortTime(armed.time) || '—'}`, meta: meta || 'Watching for the trigger' };
    }
    if (wick) {
      return {
        state: 'pending',
        title: `Wick test ${shortTime(wick.time) || '—'}`,
        meta: wick.text ? String(wick.text) : 'Level tapped; no trigger yet',
      };
    }
    return { state: 'pending', title: 'Watching breakout', meta: 'No pullback yet' };
  }

  function currentGate(trace) {
    const p3 = (trace && trace.phase3) || {};
    const p2 = (trace && trace.phase2) || {};
    const triggered = Boolean(p2.trigger) || Boolean(trace && trace.paper);
    const live = trace && trace.phase3_current;
    const frozen = trace && trace.phase3_armed;
    const liveGate = live ? String(live.gate || '').toUpperCase() : '';
    const frozenGate = frozen ? String(frozen.gate || '').toUpperCase() : '';
    if (!triggered) {
      // A gate only means something for a setup that reached the trigger. For
      // a waiting setup the live observation is `phase3_current`; the older
      // `phase3_armed` node is frozen at the ARM time and must not be sold as
      // a live reading. A frozen `phase3` result on a setup with no trigger is
      // a store-merge artifact, not a verdict.
      if (!p2.end && liveGate && liveGate !== 'NOT_REACHED') {
        return { node: live, gate: liveGate, current: true, frozen: false };
      }
      if (!p2.end && frozenGate && frozenGate !== 'NOT_REACHED') {
        return { node: frozen, gate: frozenGate, current: false, frozen: true };
      }
      return { node: p3, gate: 'NOT_REACHED', current: false, frozen: false };
    }
    const finalGate = String(p3.gate || 'NOT_REACHED').toUpperCase();
    if (finalGate !== 'NOT_REACHED' && finalGate !== '') {
      return { node: p3, gate: finalGate, current: false, frozen: false };
    }
    return { node: p3, gate: 'NOT_REACHED', current: false, frozen: false };
  }

  function gateOf(trace) {
    const picked = currentGate(trace);
    const node = picked.node || {};
    const gate = picked.gate;
    const threshold = finite(node.threshold);
    const diff = finite(node.diff);
    const source = String(node.source || 'none');
    const observed = shortTime(node.observed_at);
    const strike = finite(node.strike);
    const reading = diff !== null && threshold !== null ? `${fmtSignedLakh(diff)} / ${fmtShort(threshold)}L` : '';
    let title = 'Not reached';
    let state = 'skip';
    if (gate === 'PASS' || gate === 'BLOCK') {
      if (picked.frozen) {
        title = `Arm snapshot · ${gate}${reading ? ` ${reading}` : ''}`;
        state = 'pending';
      } else if (picked.current) {
        title = `Watching · ${reading || 'OI'}`;
        state = 'pending';
      } else {
        title = `${gate}${reading ? ` · ${reading}` : ''}`;
        state = gate === 'PASS' ? 'pass' : 'fail';
      }
    } else if (gate === 'UNKNOWN') {
      if (picked.frozen) {
        title = 'Arm snapshot · Unknown';
        state = 'pending';
      } else {
        title = `Unknown · ${node.reason ? String(node.reason) : 'OI unavailable'}`;
        state = 'unknown';
      }
    }
    const meta = [
      picked.frozen ? 'arm-time snapshot' : '',
      SOURCE_LABELS[source] || source || '',
      observed ? `observed ${observed}` : '',
      strike !== null ? `strike ${niftyStrike(strike)}` : '',
      gate === 'NOT_REACHED' ? 'Phase 2 did not trigger' : '',
      gate === 'UNKNOWN' && picked.frozen && node.reason ? String(node.reason) : '',
    ].filter(Boolean).join(' · ');
    return {
      gate,
      state,
      title,
      meta: meta || (gate === 'NOT_REACHED' ? 'Phase 2 did not trigger' : 'Gate snapshot unavailable'),
      current: Boolean(picked.current),
      frozen: Boolean(picked.frozen),
    };
  }

  function niftyStrike(value) {
    const number = finite(value);
    return number === null ? '—' : number.toLocaleString('en-IN', { maximumFractionDigits: 0 });
  }

  function outcomeOf(trace) {
    const paper = trace && trace.paper;
    if (paper) {
      const r = finite(paper.r);
      const open = asLower(paper.state) === 'open';
      const reason = asLower(paper.reason);
      let label;
      let tone;
      let rank;
      if (open) {
        label = 'Open';
        tone = r !== null && r < 0 ? 'rose' : 'emerald';
        rank = 4;
      } else if (reason === 'target') {
        label = 'TP Hit';
        tone = 'emerald';
        rank = 5;
      } else if (reason === 'stop' || reason === 'stop_loss') {
        label = 'SL Hit';
        tone = 'rose';
        rank = 3;
      } else if (reason === 'session_end' || reason === 'end_of_data') {
        label = 'Session exit';
        tone = 'slate';
        rank = 3.5;
      } else {
        label = 'Closed';
        tone = 'slate';
        rank = 3.5;
      }
      let points = null;
      const entry = finite(paper.entry);
      const exit = finite(paper.exit);
      if (entry !== null && exit !== null && (trace.side === 'CE' || trace.side === 'PE')) {
        points = trace.side === 'CE' ? exit - entry : entry - exit;
      }
      return {
        label,
        detail: r === null ? (points === null ? '' : fmtPoints(points)) : fmtR(r),
        tone,
        rank,
        pnl: r,
        points,
        kind: 'paper',
        open,
      };
    }
    const status = statusOf(trace);
    const p2 = (trace && trace.phase2) || {};
    if (status === 'expired') {
      // A triggered trace can still be EXPIRED/INVALIDATED in the store; for an
      // untriggered one the Phase-2 end kind is the only trustworthy label.
      const invalidated = asLower(p2.end && p2.end.kind) === 'invalidated'
        || String((trace && trace.result) || '').toUpperCase() === 'INVALIDATED';
      return {
        label: invalidated ? 'Invalidated' : 'Expired',
        detail: '',
        tone: invalidated ? 'rose' : 'slate',
        rank: 1,
        pnl: null,
        points: null,
        kind: invalidated ? 'invalidated' : 'expired',
      };
    }
    if (status === 'pending') {
      const gate = currentGate(trace);
      let detail = '';
      if (!p2.armed && gate.current) {
        const diff = finite((gate.node || {}).diff);
        const threshold = finite((gate.node || {}).threshold);
        detail = diff !== null && threshold !== null ? `OI ${fmtSignedLakh(diff)} / ${fmtShort(threshold)}L` : 'Watching OI';
      }
      return { label: 'Pending', detail, tone: 'amber', rank: 3.5, pnl: null, points: null, kind: 'pending' };
    }
    if (status === 'pass') return { label: 'Passed', detail: '', tone: 'emerald', rank: 4, pnl: null, points: null, kind: 'pass' };
    if (status === 'blocked') return { label: 'Blocked', detail: '', tone: 'rose', rank: 2, pnl: null, points: null, kind: 'block' };
    return { label: 'Unknown', detail: '', tone: 'violet', rank: 2, pnl: null, points: null, kind: 'unknown' };
  }

  function paperOf(trace, position, outcome) {
    const paper = trace && trace.paper;
    if (paper) {
      const open = asLower(paper.state) === 'open';
      const entryTime = shortTime(paper.entry_time);
      const exitTime = shortTime(paper.exit_time);
      const entry = finite(paper.entry);
      const exit = finite(paper.exit);
      const meta = open
        ? `Open · ${entry !== null ? fmtShort(entry) : '—'} → mark ${exit !== null ? fmtShort(exit) : '—'}${entryTime ? ` · since ${entryTime}` : ''}`
        : `Filled ${entryTime || '—'} · closed ${exitTime || '—'} · ${reasonLabel(paper.reason)}`;
      return {
        title: outcome.detail ? `${outcome.label} ${outcome.detail}` : outcome.label,
        meta,
        tone: outcome.tone,
        open,
        paper,
        position,
        gateApplied: paper.gate_applied !== false,
      };
    }
    if (position && position.planned) {
      return {
        title: 'Planned entry',
        meta: `Unfilled plan · E ${fmtShort(position.entry)} · SL ${fmtShort(position.stop)} · TP ${fmtShort(position.target)}`,
        tone: 'muted',
        open: false,
        paper: null,
        position,
        gateApplied: null,
      };
    }
    const kind = outcome.kind;
    const meta = kind === 'pending'
      ? 'Waiting for the Phase-3 gate / entry'
      : kind === 'unknown'
        ? 'Setup halted before a paper trade'
        : 'Setup closed prior to entry';
    return { title: 'No paper trade', meta, tone: 'muted', open: false, paper: null, position, gateApplied: null };
  }

  function timelineOf(trace) {
    const p1 = (trace && trace.phase1) || {};
    const p2 = (trace && trace.phase2) || {};
    const events = [];
    const push = (time, message, kind) => {
      const stamp = shortTime(time);
      const text = String(message == null ? '' : message).trim();
      if (!stamp && !text) return;
      events.push({ time: stamp || '—', message: text, kind: kind || '' });
    };
    if (finite(p1.level_count) !== null && p1.level_count) {
      push(p1.built_at, `Built ${Number(p1.level_count)} levels`, 'levels');
    }
    (Array.isArray(p2.events) ? p2.events : []).forEach((event) => {
      if (!event) return;
      const kind = asLower(event.kind);
      const level = finite(event.level != null ? event.level : event.entry);
      let message = kind;
      if (kind === 'breakout') message = level !== null ? `Breakout ${fmtShort(level)}` : 'Breakout';
      else if (kind === 'armed') {
        const pullback = finite(event.pullback != null ? event.pullback : event.level);
        message = pullback !== null ? `Armed · pullback ${fmtShort(pullback)}` : 'Armed';
      } else if (kind === 'wick') message = level !== null ? `Wick test ${fmtShort(level)}` : 'Wick test';
      else if (kind === 'trigger') message = level !== null ? `Trigger ${fmtShort(level)}` : 'Trigger';
      else if (kind === 'expired') message = 'Expired';
      else if (kind === 'invalidated') message = 'Invalidated';
      else if (event.text) message = String(event.text);
      push(event.time, message, kind);
    });
    if (!events.length && p2.breakout) {
      push(p2.breakout.time, p2.breakout.text ? String(p2.breakout.text) : 'Breakout', 'breakout');
    }
    const gate = currentGate(trace);
    if (gate.gate && gate.gate !== 'NOT_REACHED') {
      // The gate belongs to the trigger, not to whenever the snapshot was
      // fetched; using observed_at would place a 14:xx gate after an 11:40 exit.
      const triggerTime = (p2.trigger || {}).time;
      const suffix = gate.frozen ? ' (arm snapshot)' : '';
      push(triggerTime || (gate.node || {}).observed_at, `OI gate ${gate.gate}${suffix}`, 'gate');
    }
    const paper = trace && trace.paper;
    if (paper) {
      if (paper.entry_time) push(paper.entry_time, `Paper entry${finite(paper.entry) !== null ? ` ${fmtShort(paper.entry)}` : ''}`, 'paper');
      if (asLower(paper.state) !== 'open' && paper.exit_time) {
        push(paper.exit_time, `Paper exit${finite(paper.exit) !== null ? ` ${fmtShort(paper.exit)}` : ''} · ${reasonLabel(paper.reason)}`, 'paper');
      }
    }
    return events;
  }

  function pipelineOf(trace) {
    const levels = levelsOf(trace);
    const pattern = patternOf(trace);
    const gate = gateOf(trace);
    return [
      { num: 1, state: levels.level == null ? 'skip' : 'pass', title: `01 Levels: ${levels.title}${levels.meta ? ` (${levels.meta})` : ''}` },
      { num: 2, state: pattern.state, title: `02 Pattern: ${pattern.title} (${pattern.meta})` },
      { num: 3, state: gate.state, title: `03 OI Gate: ${gate.title} (${gate.meta})` },
    ];
  }

  function tradeOf(position) {
    if (!position) return null;
    const entry = finite(position.entry);
    const stop = finite(position.stop);
    const target = finite(position.target);
    const rr = finite(position.rr);
    if (entry === null || stop === null || target === null) return null;
    return {
      entry,
      stop,
      target,
      rr,
      planned: Boolean(position.planned),
      state: position.state || '',
      exit: finite(position.exit),
    };
  }

  function buildRow(trace, position) {
    if (!trace || typeof trace !== 'object') return null;
    const p1 = trace.phase1 || {};
    const p2 = trace.phase2 || {};
    const breakout = p2.breakout || {};
    const levels = levelsOf(trace);
    const pattern = patternOf(trace);
    const gate = gateOf(trace);
    const trade = tradeOf(position);
    const outcome = outcomeOf(trace);
    const paper = paperOf(trace, trade, outcome);
    const timeline = timelineOf(trace);
    const lane = laneOf(trace);
    const status = statusOf(trace);
    const seq = Number(trace.seq) || 0;
    const time = shortTime(breakout.time || (p2.armed || {}).time || '');
    const row = {
      uid: String(trace.id == null ? `${lane}-${seq}-${time}` : trace.id),
      trace,
      seq,
      setupNum: `#${pad2(seq)}`,
      setupOrder: seq,
      lane,
      laneTone: lane === 'CURATED' ? 'curated' : 'auto',
      time: time || '—',
      timeVal: time,
      side: sideLabel(trace),
      direction: directionOf(trace),
      level: levels.level,
      levelType: levelTypeOf(trace),
      levelTag: String(p1.tag || '').toUpperCase(),
      levels,
      pattern,
      gate,
      trade,
      // R:R is only meaningful once Phase 2 actually triggered; a dashed
      // position plan on an armed setup still shows its levels in the drawer.
      rr: trade && p2.trigger ? trade.rr : null,
      outcome,
      paper,
      timeline,
      status,
      pendingNote: '',
      searchText: '',
    };
    if (status === 'pending') {
      row.pendingNote = pattern.state === 'pending'
        ? (trace.phase2 && trace.phase2.armed
          ? `Armed · watching ${gate.current ? 'OI' : 'pullback'}…`
          : 'Watching pullback…')
        : 'Queued';
      if (gate.current && gate.gate && gate.gate !== 'NOT_REACHED') {
        const node = currentGate(trace).node || {};
        const diff = finite(node.diff);
        const threshold = finite(node.threshold);
        row.pendingNote = diff !== null && threshold !== null
          ? `Watching OI ${fmtSignedLakh(diff)} / ${fmtShort(threshold)}L…`
          : row.pendingNote;
      }
    }
    row.searchText = [
      row.setupNum, row.lane, row.side,
      fmtPrice(row.level), row.level == null ? '' : Number(row.level).toFixed(2),
      row.levelTag, row.levelType,
      row.pattern.title, row.pattern.meta, row.gate.title, row.gate.meta,
      row.outcome.label, row.outcome.detail, row.time,
      row.timeline.map((event) => `${event.time} ${event.message}`).join(' '),
    ].join(' ').toLowerCase();
    return row;
  }

  function buildRows(items, options) {
    const opts = options || {};
    const positionFor = typeof opts.positionFor === 'function' ? opts.positionFor : null;
    return (Array.isArray(items) ? items : []).map((trace) => {
      let position = null;
      if (positionFor) {
        try {
          position = positionFor(trace);
        } catch (err) {
          position = null;
        }
      }
      return buildRow(trace, position);
    }).filter(Boolean);
  }

  function laneOptions(rows) {
    const seen = [];
    (rows || []).forEach((row) => {
      if (row.lane && !seen.includes(row.lane)) seen.push(row.lane);
    });
    // Keep the payload's Auto lane order (the ladder is price-ordered) and put
    // the curated lane last, like the desk's Auto / Curated track order.
    return seen.filter((lane) => lane !== 'CURATED')
      .concat(seen.includes('CURATED') ? ['CURATED'] : []);
  }

  function statusCounts(rows) {
    const counts = { all: 0, pass: 0, pending: 0, expired: 0, unknown: 0, blocked: 0 };
    (rows || []).forEach((row) => {
      counts.all += 1;
      if (counts[row.status] != null) counts[row.status] += 1;
    });
    return counts;
  }

  function filterRows(rows, state) {
    const filters = state || {};
    const status = filters.status && filters.status !== 'all' ? filters.status : 'all';
    const lane = filters.lane && filters.lane !== 'all' ? filters.lane : 'all';
    const side = filters.side === 'long' || filters.side === 'short' ? filters.side : 'both';
    const search = asLower(filters.search);
    return (rows || []).filter((row) => {
      if (status !== 'all' && row.status !== status) return false;
      if (filters.hideNoTrade && row.status === 'expired') return false;
      if (lane !== 'all' && row.lane !== lane) return false;
      if (side !== 'both' && row.direction !== side) return false;
      if (search && !row.searchText.includes(search)) return false;
      return true;
    });
  }

  function sortRows(rows, sortBy, sortDir) {
    const by = ['setup', 'time', 'level', 'rr', 'outcome'].includes(sortBy) ? sortBy : 'time';
    const direction = sortDir === 'desc' ? -1 : 1;
    const sorted = (rows || []).slice();
    sorted.sort((a, b) => {
      let difference = 0;
      if (by === 'setup') difference = a.setupOrder - b.setupOrder;
      else if (by === 'time') difference = String(a.timeVal).localeCompare(String(b.timeVal));
      else if (by === 'level') {
        const left = a.level == null ? -Infinity : a.level;
        const right = b.level == null ? -Infinity : b.level;
        difference = left === right ? 0 : left - right;
      }
      else if (by === 'rr') difference = (a.rr == null ? -1 : a.rr) - (b.rr == null ? -1 : b.rr);
      else if (by === 'outcome') difference = a.outcome.rank - b.outcome.rank;
      if (difference !== 0) return difference * direction;
      return (a.setupOrder - b.setupOrder) || String(a.uid).localeCompare(String(b.uid));
    });
    return sorted;
  }

  /* ── CSV ──────────────────────────────────────────────────────────── */
  const CSV_HEADER = [
    'setup', 'lane', 'time_ist', 'side', 'key_level', 'level_type', 'level_tag',
    'entry', 'stop_loss', 'take_profit', 'rr_ratio', 'status', 'outcome', 'pnl_r', 'pnl_points',
    'phase1', 'phase2', 'phase3', 'oi_gate', 'events',
  ];

  function csvCell(value) {
    let text = value == null ? '' : String(value);
    // Text columns can carry user-editable level tags/notes: neutralise a
    // leading spreadsheet formula character. A plain signed number (e.g. a
    // negative R column) is data, not a formula, and must stay numeric.
    const numeric = /^[+-]?\d+(?:\.\d+)?$/.test(text);
    if (!numeric && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
    if (/[",\n]/.test(text)) return `"${text.replace(/"/g, '""')}"`;
    return text;
  }

  function csvFor(rows) {
    const lines = [CSV_HEADER.join(',')];
    (rows || []).forEach((row) => {
      const trade = row.trade || {};
      const paper = row.trace && row.trace.paper ? row.trace.paper : null;
      const events = (row.timeline || []).map((event) => `${event.time} ${event.message}`).join(' | ');
      lines.push([
        row.setupNum, row.lane, row.time, row.side,
        row.level == null ? '' : Number(row.level).toFixed(2),
        row.levelType, row.levelTag,
        trade.entry == null ? '' : Number(trade.entry).toFixed(2),
        trade.stop == null ? '' : Number(trade.stop).toFixed(2),
        trade.target == null ? '' : Number(trade.target).toFixed(2),
        trade.rr == null ? '' : Number(trade.rr).toFixed(2),
        row.status, row.outcome.label,
        paper && finite(paper.r) !== null ? Number(paper.r).toFixed(2) : '',
        paper && row.outcome.points != null ? Number(row.outcome.points).toFixed(1) : '',
        row.levels.title, row.pattern.title, row.gate.title, row.gate.gate, events,
      ].map(csvCell).join(','));
    });
    return lines.join('\n');
  }

  /* ── DOM controller ───────────────────────────────────────────────── */
  const IDS = {
    clear: 'traceClearBtn',
    kpis: 'traceKpis',
    hide: 'traceHideNoTrade',
    track: 'traceTrackFilter',
    side: 'traceSideFilter',
    search: 'traceSearchInput',
    expand: 'traceExpandAll',
    expandLabel: 'traceExpandAllLabel',
    csv: 'traceCsvBtn',
    body: 'setupTraceBody',
    count: 'traceFooterCount',
    toast: 'traceToast',
    toastTitle: 'traceToastTitle',
    toastSide: 'traceToastSide',
    toastCoords: 'traceToastCoords',
  };

  class SetupTraceLog {
    constructor(options) {
      const opts = options || {};
      this.options = opts;
      this.root = opts.root || document.getElementById('setupTraceCard');
      this.positionFor = typeof opts.positionFor === 'function' ? opts.positionFor : null;
      this.state = {
        status: 'all',
        hideNoTrade: false,
        lane: 'all',
        side: 'both',
        search: '',
        sortBy: 'time',
        sortDir: 'asc',
        expanded: new Set(),
        focusedUid: null,
        restoreFocus: false,
      };
      this.rows = [];
      this.visible = [];
      this.payload = null;
      this.emptyMessage = opts.initialMessage || 'Loading setup traces…';
      this.toastTimer = null;
      this.ui = {};
      this.resolveUi();
      this.bind();
      this.render();
    }

    resolveUi() {
      this.ids = {};
      Object.keys(IDS).forEach((key) => {
        this.ids[key] = this.options.idPrefix
          ? IDS[key].replace(/^(setupTrace|trace)/, this.options.idPrefix) : IDS[key];
      });
      this.ui = {};
      Object.keys(this.ids).forEach((key) => {
        const id = this.ids[key];
        // Only the fixed chart toast sits outside the card. A missing table
        // control must never fall back to the other desk's control.
        this.ui[key] = key.startsWith('toast') ? document.getElementById(id)
          : this.root ? this.root.querySelector(`#${id}`) : null;
      });
    }

    notify(message, type, timeout) {
      if (typeof this.options.notify === 'function') {
        this.options.notify(message, type, timeout);
      } else if (typeof window !== 'undefined' && typeof window.toast === 'function') {
        window.toast(message, type, timeout);
      }
    }

    selectedId() {
      if (typeof this.options.getSelectedId === 'function') {
        const id = this.options.getSelectedId();
        return id == null ? '' : String(id);
      }
      return '';
    }

    setUnavailable(message) {
      this.payload = null;
      this.rows = [];
      this.visible = [];
      this.emptyMessage = message || this.emptyMessage;
      this.render();
    }

    setPayload(payload) {
      this.payload = payload && Array.isArray(payload.items) ? payload : null;
      if (!this.payload) {
        this.setUnavailable();
        return;
      }
      this.rows = buildRows(this.payload.items, { positionFor: this.positionFor });
      this.emptyMessage = this.options.emptyMessage || 'No setups traced yet for this session. The first Phase-2 breakout will start one.';
      // Drop expansions for setups that no longer exist in the fresh payload.
      const known = new Set(this.rows.map((row) => row.uid));
      Array.from(this.state.expanded).forEach((uid) => { if (!known.has(uid)) this.state.expanded.delete(uid); });
      if (this.state.focusedUid && !known.has(this.state.focusedUid)) this.state.focusedUid = null;
      this.render();
    }

    /* ── events ─────────────────────────────────────────────────────── */
    bind() {
      const on = (node, event, handler, opts) => { if (node) node.addEventListener(event, handler, opts); };
      on(this.ui.kpis, 'click', (event) => {
        const button = event.target.closest('[data-status]');
        if (!button) return;
        this.state.status = button.dataset.status || 'all';
        this.state.focusedUid = null;
        this.render();
      });
      on(this.ui.hide, 'change', () => {
        this.state.hideNoTrade = Boolean(this.ui.hide.checked);
        this.state.focusedUid = null;
        this.render();
      });
      on(this.ui.track, 'change', () => {
        this.state.lane = this.ui.track.value || 'all';
        this.state.focusedUid = null;
        this.render();
      });
      on(this.ui.side, 'change', () => {
        this.state.side = this.ui.side.value || 'both';
        this.state.focusedUid = null;
        this.render();
      });
      on(this.ui.search, 'input', () => {
        this.state.search = this.ui.search.value || '';
        this.state.focusedUid = null;
        this.render();
      });
      on(this.ui.expand, 'click', () => this.toggleExpandAll());
      on(this.ui.csv, 'click', () => this.exportCsv());
      on(this.root, 'click', (event) => {
        const sortHead = event.target.closest('th[data-sort]');
        if (sortHead) {
          this.toggleSort(sortHead.dataset.sort);
          return;
        }
        const clear = event.target.closest(`#${this.ids.clear}`);
        if (clear) {
          if (typeof this.options.onClear === 'function') this.options.onClear();
          return;
        }
        const chart = event.target.closest('[data-trace-view]');
        if (chart) {
          event.stopPropagation();
          this.viewRow(chart.dataset.traceView);
          return;
        }
        const rowEl = event.target.closest('tr[data-uid]');
        if (!rowEl || rowEl.classList.contains('stl-drawer')) return;
        this.toggleRow(rowEl.dataset.uid);
      });
      on(this.root, 'keydown', (event) => this.handleKeydown(event));
      on(this.ui.body, 'focusin', (event) => {
        const rowEl = event.target.closest && event.target.closest('tr.stl-row');
        if (rowEl) this.state.focusedUid = rowEl.dataset.uid;
      });
    }

    handleKeydown(event) {
      const target = event.target;
      const tag = String((target && target.tagName) || '').toUpperCase();
      if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
      if (tag === 'BUTTON' && (event.key === ' ' || event.key === 'Enter')) return;
      if (target && target.closest && target.closest('th[data-sort]') && (event.key === ' ' || event.key === 'Enter')) {
        event.preventDefault();
        this.toggleSort(target.closest('th[data-sort]').dataset.sort);
        return;
      }
      const rows = this.visible;
      if (!rows.length) return;
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        let index = rows.findIndex((row) => row.uid === this.state.focusedUid);
        if (index < 0) index = event.key === 'ArrowDown' ? 0 : rows.length - 1;
        else index = event.key === 'ArrowDown' ? Math.min(rows.length - 1, index + 1) : Math.max(0, index - 1);
        this.state.focusedUid = rows[index].uid;
        this.state.restoreFocus = true;
        this.render();
      } else if ((event.key === 'Enter' || event.key === ' ') && this.state.focusedUid) {
        event.preventDefault();
        this.toggleRow(this.state.focusedUid);
      } else if (event.key === 'Escape') {
        if (this.state.expanded.size) {
          this.state.expanded.clear();
          this.render();
        }
      }
    }

    /* ── state changes ──────────────────────────────────────────────── */
    toggleSort(column) {
      if (!column) return;
      if (this.state.sortBy === column) {
        this.state.sortDir = this.state.sortDir === 'asc' ? 'desc' : 'asc';
      } else {
        this.state.sortBy = column;
        this.state.sortDir = column === 'time' ? 'asc' : 'desc';
      }
      this.render();
    }

    toggleRow(uid) {
      if (!uid) return;
      if (this.state.expanded.has(uid)) this.state.expanded.delete(uid);
      else this.state.expanded.add(uid);
      this.state.focusedUid = uid;
      this.state.restoreFocus = true;
      this.render();
    }

    toggleExpandAll() {
      const rows = this.visible;
      if (!rows.length) return;
      const allExpanded = rows.every((row) => this.state.expanded.has(row.uid));
      if (allExpanded) rows.forEach((row) => this.state.expanded.delete(row.uid));
      else rows.forEach((row) => this.state.expanded.add(row.uid));
      this.render();
    }

    viewRow(uid) {
      const row = this.rows.find((item) => item.uid === String(uid));
      if (!row) return;
      let handled = true;
      if (typeof this.options.onView === 'function') {
        const result = this.options.onView(row.trace);
        handled = result !== false;
      }
      if (handled) this.showChartToast(row);
    }

    exportCsv() {
      const rows = this.visible;
      if (!rows.length) {
        this.notify('No setup traces to export for the active filters.', 'warn', 2600);
        return;
      }
      const csv = `\uFEFF${csvFor(rows)}`;
      const payload = this.payload || {};
      const session = String(payload.session_date || payload.date || 'session');
      const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `${this.options.csvPrefix || 'nifty-setup-trace'}-${session}-${rows.length}.csv`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      this.notify(`Exported ${rows.length} setup trace${rows.length === 1 ? '' : 's'}.`, 'success', 2400);
    }

    showChartToast(row) {
      const ui = this.ui;
      if (!ui.toast) return;
      if (ui.toastTitle) ui.toastTitle.textContent = `Chart Synced · ${row.setupNum} (${row.lane})`;
      if (ui.toastSide) {
        ui.toastSide.textContent = row.side;
        ui.toastSide.className = `stl-toast-side ${row.direction}`;
      }
      if (ui.toastCoords) {
        ui.toastCoords.textContent = row.trade
          ? `Lvl ${fmtPrice(row.level)} · E ${fmtShort(row.trade.entry)} · SL ${fmtShort(row.trade.stop)} · TP ${fmtShort(row.trade.target)}`
          : `Key Level ${fmtPrice(row.level)} (${row.levelType}) · ${row.outcome.label}`;
      }
      ui.toast.classList.add('is-visible');
      clearTimeout(this.toastTimer);
      this.toastTimer = setTimeout(() => ui.toast.classList.remove('is-visible'), 3200);
    }

    /* ── rendering ──────────────────────────────────────────────────── */
    render() {
      if (!this.root) return;
      const state = this.state;
      // A live poll replaces the tbody. Keep the user's keyboard focus on the
      // same row (or its chart button) instead of dropping it to <body>, which
      // would silently disable the ↑/↓/Enter/Esc contract until the next click.
      const active = typeof document !== 'undefined' ? document.activeElement : null;
      const body = this.ui.body;
      const focusInside = Boolean(active && body && body.contains(active));
      const activeRowEl = focusInside && active.closest ? active.closest('tr.stl-row') : null;
      const focusUid = activeRowEl ? activeRowEl.dataset.uid : null;
      const focusChart = Boolean(active && active.closest && active.closest('[data-trace-view]'));
      const kpiHost = this.ui.kpis;
      const activeKpi = kpiHost && active && kpiHost.contains(active) ? active.closest('[data-status]') : null;
      const focusStatus = activeKpi ? activeKpi.dataset.status : null;
      if (!focusInside && !state.restoreFocus) state.focusedUid = null;
      const counts = statusCounts(this.rows);
      this.renderKpis(counts);
      this.renderTrackOptions();
      const filtered = filterRows(this.rows, state);
      const visible = sortRows(filtered, state.sortBy, state.sortDir);
      this.visible = visible;
      const selectedId = this.selectedId();
      if (body) {
        if (!this.payload || !this.rows.length) {
          body.innerHTML = `<tr><td colspan="9" class="stl-empty">${esc(this.emptyMessage)}</td></tr>`;
        } else if (!visible.length) {
          body.innerHTML = '<tr><td colspan="9" class="stl-empty">No setups match the active filters. Try clearing the search or toggling “Hide no-trade”.</td></tr>';
        } else {
          body.innerHTML = visible.map((row) => this.rowHtml(row, selectedId)).join('');
        }
      }
      if (this.ui.count) {
        this.ui.count.textContent = `Showing ${visible.length} of ${this.rows.length} setup${this.rows.length === 1 ? '' : 's'}`;
      }
      if (this.ui.expandLabel) {
        const allExpanded = visible.length > 0 && visible.every((row) => state.expanded.has(row.uid));
        this.ui.expandLabel.textContent = allExpanded ? 'Collapse all' : 'Expand all';
      }
      this.renderSortIndicators();
      if (state.restoreFocus && state.focusedUid) {
        state.restoreFocus = false;
        this.focusRow(state.focusedUid);
      } else if (focusUid) {
        this.focusRow(focusUid, focusChart);
      } else if (focusStatus) {
        this.refocusKpi(focusStatus);
      }
    }

    renderKpis(counts) {
      const host = this.ui.kpis;
      if (!host) return;
      host.innerHTML = KPI_ORDER.map((key) => {
        const active = this.state.status === key;
        return `<button type="button" class="stl-kpi${active ? ' is-active' : ''}" data-status="${key}" aria-pressed="${active}">
          <span class="stl-kpi-dot ${KPI_DOTS[key]}"></span>
          <span>${KPI_LABELS[key]}</span>
          <span class="stl-kpi-count">(${counts[key] || 0})</span>
        </button>`;
      }).join('');
    }

    renderTrackOptions() {
      const select = this.ui.track;
      if (!select) return;
      const lanes = laneOptions(this.rows);
      if (this.state.lane !== 'all' && !lanes.includes(this.state.lane)) this.state.lane = 'all';
      const options = ['<option value="all">All tracks</option>']
        .concat(lanes.map((lane) => `<option value="${esc(lane)}">${esc(lane)}</option>`));
      const html = options.join('');
      if (select.innerHTML !== html) select.innerHTML = html;
      select.value = this.state.lane;
    }

    renderSortIndicators() {
      if (!this.root) return;
      Array.from(this.root.querySelectorAll('th[data-sort]')).forEach((head) => {
        const active = head.dataset.sort === this.state.sortBy;
        const indicator = head.querySelector('.stl-sort');
        if (indicator) indicator.textContent = active ? (this.state.sortDir === 'asc' ? '▲' : '▼') : '↕';
        head.setAttribute('aria-sort', active ? (this.state.sortDir === 'asc' ? 'ascending' : 'descending') : 'none');
      });
    }

    focusRow(uid, chart = false) {
      if (!this.ui.body) return;
      const rowEl = Array.from(this.ui.body.querySelectorAll('tr.stl-row')).find((row) => row.dataset.uid === String(uid));
      if (!rowEl) return;
      const target = chart ? rowEl.querySelector('[data-trace-view]') : rowEl;
      if (!target) return;
      try {
        target.focus({ preventScroll: true });
      } catch (err) {
        target.focus();
      }
      if (typeof rowEl.scrollIntoView === 'function') rowEl.scrollIntoView({ block: 'nearest' });
    }

    refocusKpi(status) {
      if (!this.ui.kpis) return;
      const button = this.ui.kpis.querySelector(`[data-status="${status}"]`);
      if (!button) return;
      try {
        button.focus({ preventScroll: true });
      } catch (err) {
        button.focus();
      }
    }

    rowHtml(row, selectedId) {
      const expanded = this.state.expanded.has(row.uid);
      const selected = selectedId !== '' && String(selectedId) === row.uid;
      const focused = this.state.focusedUid === row.uid;
      return `<tr class="stl-row${expanded ? ' is-expanded' : ''}${selected ? ' is-selected' : ''}${focused ? ' is-focused' : ''}"
          data-uid="${esc(row.uid)}" data-status="${esc(row.status)}" tabindex="0" aria-expanded="${expanded}">
        <td class="stl-setup-cell">
          <div class="stl-setup-inner">
            <span class="stl-caret" aria-hidden="true">${expanded ? '▾' : '▸'}</span>
            <span class="stl-seq">${esc(row.setupNum)}</span>
            <span class="stl-lane ${esc(row.laneTone)}" title="${esc(row.lane)} track">${esc(row.lane)}</span>
          </div>
        </td>
        <td class="stl-time-cell">${esc(row.time)}</td>
        <td>${this.sideHtml(row)}</td>
        <td class="stl-level-cell">
          <div class="stl-level-inner">
            <span class="stl-level">${fmtPrice(row.level)}</span>
            <span class="stl-kind ${row.levelType === 'RES' ? 'res' : row.levelType === 'SUP' ? 'sup' : 'lvl'}">${esc(row.levelType)}</span>
          </div>
        </td>
        <td class="stl-trade-cell">${this.tradeCellHtml(row)}</td>
        <td class="stl-pipeline-cell">${this.pipelineHtml(row)}</td>
        <td class="stl-rr-cell${row.rr == null ? ' is-muted' : ''}">${row.rr == null ? '—' : `1 : ${Number(row.rr).toFixed(2)}`}</td>
        <td class="stl-outcome-cell">${this.outcomeHtml(row)}</td>
        <td class="stl-chart-cell">
          <button type="button" class="stl-chart-btn" data-trace-view="${esc(row.uid)}"
            title="Zoom the ${esc(this.options.chartLabel || 'live')} chart to this setup" aria-label="View setup ${esc(row.setupNum)} on the ${esc(this.options.chartLabel || 'live')} chart">
            <span>View</span><span class="stl-chart-icon" aria-hidden="true">⌖</span>
          </button>
        </td>
      </tr>${expanded ? this.drawerHtml(row) : ''}`;
    }

    sideHtml(row) {
      const label = row.direction === 'long' ? '↗ LONG CE' : '↘ SHORT PE';
      return `<span class="stl-side ${row.direction}">${label}</span>`;
    }

    tradeCellHtml(row) {
      if (row.trade && (row.trace.phase2 || {}).trigger) {
        return `<div class="stl-trade-levels${row.trade.planned ? ' is-planned' : ''}">
          <span class="stl-tl"><span class="stl-tl-label">E</span> <b>${fmtShort(row.trade.entry)}</b></span>
          <span class="stl-sep">·</span>
          <span class="stl-tl sl"><span class="stl-tl-label">SL</span> <b>${fmtShort(row.trade.stop)}</b></span>
          <span class="stl-sep">·</span>
          <span class="stl-tl tp"><span class="stl-tl-label">TP</span> <b>${fmtShort(row.trade.target)}</b></span>
        </div>`;
      }
      if (row.status === 'pending') {
        return `<span class="stl-pending-note">${esc(row.pendingNote || 'Watching…')}</span>`;
      }
      return '<span class="stl-nothing">—</span>';
    }

    pipelineHtml(row) {
      const steps = pipelineOf(row.trace);
      return `<div class="stl-pipeline">${steps.map((step, index) => {
        const icons = { pass: '✓', fail: '✕', unknown: '?', pending: String(step.num), skip: String(step.num) };
        const link = index < steps.length - 1 ? '<span class="stl-pipe-link" aria-hidden="true">→</span>' : '';
        return `<span class="stl-step ${esc(step.state)}" title="${esc(step.title)}">${icons[step.state] || step.num}</span>${link}`;
      }).join('')}</div>`;
    }

    outcomeHtml(row) {
      const outcome = row.outcome;
      const detail = outcome.detail ? `<span class="stl-outcome-detail ${esc(outcome.tone)}">${esc(outcome.detail)}</span>` : '';
      return `<div class="stl-outcome"><span class="stl-outcome-badge ${esc(outcome.tone)}">${esc(outcome.label)}</span>${detail}</div>`;
    }

    drawerHtml(row) {
      return `<tr class="stl-drawer" data-for="${esc(row.uid)}">
        <td colspan="9">
          <div class="stl-drawer-inner">
            <div class="stl-detail-grid">
              ${this.detailCellHtml('01 Levels', row.levels.title, row.levels.meta, 'levels')}
              ${this.detailCellHtml('02 Pattern', row.pattern.title, row.pattern.meta, row.pattern.state)}
              ${this.detailCellHtml('03 OI Gate', row.gate.title, row.gate.meta, row.gate.state, row.gate.current ? 'live' : '')}
              ${this.paperCellHtml(row)}
            </div>
            ${this.timelineHtml(row)}
          </div>
        </td>
      </tr>`;
    }

    detailCellHtml(label, title, meta, tone, suffix) {
      return `<div class="stl-detail-cell">
        <span class="stl-detail-label">${esc(label)}${suffix === 'live' ? ' <i class="stl-live-tag">live</i>' : ''}</span>
        <b class="stl-detail-title ${esc(tone)}">${esc(title)}</b>
        <small>${esc(meta)}</small>
      </div>`;
    }

    paperCellHtml(row) {
      const progress = this.progressHtml(row);
      const phase2Only = row.paper.gateApplied === false
        ? '<span class="stl-phase2-note" title="Paper simulation ran without the Phase-3 OI gate">Phase-2 only</span>'
        : '';
      return `<div class="stl-detail-cell stl-paper-cell">
        <span class="stl-detail-label">Paper / Execution</span>
        <b class="stl-detail-title ${esc(row.paper.tone)}">${esc(row.paper.title)}</b>
        ${phase2Only}
        ${progress || `<small>${esc(row.paper.meta)}</small>`}
      </div>`;
    }

    progressHtml(row) {
      const trade = row.trade;
      const paper = row.trace && row.trace.paper ? row.trace.paper : null;
      if (!trade) return '';
      const marks = [trade.stop, trade.target].filter((value) => finite(value) !== null);
      if (marks.length < 2) return '';
      const minPrice = Math.min(trade.stop, trade.target);
      const maxPrice = Math.max(trade.stop, trade.target);
      const span = maxPrice - minPrice || 1;
      const pct = (value) => Math.max(0, Math.min(100, ((Number(value) - minPrice) / span) * 100));
      const entryPct = pct(trade.entry);
      let current = null;
      if (paper) {
        current = finite(paper.exit);
        if (current === null && paper.state === 'open') current = trade.entry;
      }
      if (!paper) {
        // Unfilled plan: show the entry marker only, no invented P&L segment.
        return `<div class="stl-progress is-planned">
          <div class="stl-progress-track"><span class="stl-progress-entry" style="left:${entryPct}%"></span></div>
          <div class="stl-progress-labels">
            <span>${row.direction === 'long' ? 'SL' : 'TP'} ${fmtShort(minPrice)}</span>
            <span class="stl-progress-entry-label">E ${fmtShort(trade.entry)}</span>
            <span>${row.direction === 'long' ? 'TP' : 'SL'} ${fmtShort(maxPrice)}</span>
          </div>
        </div>`;
      }
      const currentPct = current === null ? entryPct : pct(current);
      const win = row.outcome.pnl == null ? true : row.outcome.pnl >= 0;
      const left = Math.min(entryPct, currentPct);
      const width = Math.max(Math.abs(currentPct - entryPct), 2);
      return `<div class="stl-progress">
        <div class="stl-progress-track">
          <span class="stl-progress-fill ${win ? 'is-win' : 'is-loss'}" style="left:${left}%; width:${width}%"></span>
          <span class="stl-progress-entry" style="left:${entryPct}%"></span>
        </div>
        <div class="stl-progress-labels">
          <span>${row.direction === 'long' ? 'SL' : 'TP'} ${fmtShort(minPrice)}</span>
          <span class="stl-progress-entry-label">E ${fmtShort(trade.entry)}</span>
          <span>${row.direction === 'long' ? 'TP' : 'SL'} ${fmtShort(maxPrice)}</span>
        </div>
      </div>`;
    }

    timelineHtml(row) {
      const events = row.timeline || [];
      if (!events.length) return '';
      return `<div class="stl-timeline">
        <span class="stl-timeline-label">Trace:</span>
        ${events.map((event, index) => `<span class="stl-event" title="${esc(event.message)}">
          <span class="stl-event-time">${esc(event.time)}</span>
          <span class="stl-event-text">${esc(event.message)}</span>
        </span>${index < events.length - 1 ? '<span class="stl-event-arrow" aria-hidden="true">→</span>' : ''}`).join('')}
      </div>`;
    }
  }

  return {
    SetupTraceLog,
    buildRow,
    buildRows,
    statusOf,
    laneOf,
    outcomeOf,
    pipelineOf,
    patternOf,
    gateOf,
    timelineOf,
    filterRows,
    sortRows,
    laneOptions,
    statusCounts,
    csvCell,
    csvFor,
    fmtPrice,
    fmtShort,
  };
}));
