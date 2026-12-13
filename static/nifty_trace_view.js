/* Shared, side-effect-free setup projection for the live and replay desks. */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.NiftyTraceView = api;
}(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  const finite = (value) => value == null || value === '' || !Number.isFinite(Number(value)) ? null : Number(value);
  const visible = (node, bar) => node && finite(node.bar) !== null && Number(node.bar) <= bar;

  function project(trace, bar, candle) {
    if (!trace || !visible(trace.phase2?.breakout, bar)) return null;
    const p2 = trace.phase2 || {};
    const events = (p2.events || []).filter((event) => visible(event, bar));
    // Every re-arm carries its own levels. Never borrow the final pullback
    // when replaying an earlier bar of the same setup.
    const arms = events.filter((event) => event.kind === 'armed');
    const armed = arms.length && arms[arms.length - 1].trigger_level != null
      ? arms[arms.length - 1] : visible(p2.armed, bar) ? p2.armed : null;
    const trigger = visible(p2.trigger, bar) ? p2.trigger : null;
    const end = visible(p2.end, bar) ? p2.end : null;
    const wick = [...events].reverse().find((event) => event.kind === 'wick') || null;
    const out = {
      ...trace,
      phase2: { ...p2, events, armed, trigger, end, wick,
        trigger_level: armed?.trigger_level ?? trigger?.entry ?? null,
        outcome: trigger ? 'triggered' : end?.kind || 'pending', window: null },
      position_plan: armed?.position_plan || null,
      paper: null,
      reached_phase3: Boolean(trigger),
    };
    if (!trigger) {
      out.phase3 = { gate: 'NOT_REACHED', source: 'none' };
      out.result = end ? String(end.kind).toUpperCase() : 'PENDING';
      out.result_label = end ? out.result : armed ? 'ARMED' : 'WATCHING';
      out.result_tone = end ? String(end.kind) : 'pending';
      delete out.phase3_current;
      delete out.option_plan;
      delete out.trigger_option_plan;
    }
    if (!armed) delete out.phase3_armed;
    const paper = trace.paper;
    const entryBar = finite(paper?.entry_bar);
    if (trigger && paper && entryBar !== null && entryBar <= bar) {
      const exitBar = finite(paper.exit_bar);
      const closed = paper.state === 'closed' && paper.reason !== 'end_of_data'
        && exitBar !== null && exitBar <= bar;
      if (closed) out.paper = { ...paper };
      else {
        const close = finite(candle?.close);
        const risk = Math.abs(Number(paper.entry) - Number(paper.stop));
        const points = close === null ? null : (trace.side === 'CE' ? close - paper.entry : paper.entry - close);
        out.paper = { ...paper, state: 'open', reason: 'mark_to_market',
          exit: close, exit_epoch: null, exit_bar: null, exit_time: null,
          r: points !== null && risk > 0 ? points / risk : null,
          bars_held: Math.max(0, bar - entryBar) };
      }
    }
    return out;
  }

  function position(trace, nowEpoch) {
    if (!trace || (trace.side !== 'CE' && trace.side !== 'PE')) return null;
    const p2 = trace.phase2 || {};
    if (p2.end && !p2.trigger) return null;
    const paper = trace.paper;
    const triggerPlan = p2.trigger && finite(p2.trigger.stop) !== null && finite(p2.trigger.target) !== null
      ? p2.trigger : null;
    const source = paper || triggerPlan || trace.position_plan || p2.armed?.position_plan;
    if (!source) return null;
    const entry = finite(source.entry), stop = finite(source.stop), target = finite(source.target);
    if ([entry, stop, target].some((value) => value === null || value <= 0)) return null;
    const long = trace.side === 'CE';
    if (!(long ? stop < entry && entry < target : target < entry && entry < stop)) return null;
    const from = finite(paper?.entry_epoch ?? p2.trigger?.epoch ?? p2.armed?.epoch);
    if (from === null) return null;
    const closed = paper?.state === 'closed' && paper.reason !== 'end_of_data';
    const to = finite(closed ? paper.exit_epoch : nowEpoch) ?? from;
    const risk = Math.abs(entry - stop), reward = Math.abs(target - entry);
    return { entry, stop, target, risk, reward, rr: reward / risk,
      side: long ? 'LONG' : 'SHORT', type: long ? 'long' : 'short',
      from, to: Math.max(from, to), planned: !paper, state: closed ? 'closed' : paper ? 'open' : 'planned',
      exit: closed && finite(paper.exit_epoch) !== null ? finite(paper.exit) : null, reason: closed ? paper.reason : null };
  }

  function outcome(trace) {
    if (trace?.paper) {
      const paper = trace.paper;
      const r = finite(paper.r);
      return { label: paper.state === 'open' ? 'Open' : ({ target: 'TP hit', stop: 'SL hit', stop_loss: 'SL hit', session_end: 'Session exit' }[paper.reason] || 'Closed'),
        detail: r === null ? '—' : `${r >= 0 ? '+' : ''}${r.toFixed(2)}R`,
        tone: r === null ? 'muted' : r >= 0 ? 'pass' : 'block', state: paper.state };
    }
    const p2 = trace?.phase2 || {};
    return p2.end ? { label: p2.end.kind === 'expired' ? 'Expired' : 'Invalidated', detail: 'No trade', tone: 'muted', state: 'not_triggered' }
      : p2.trigger ? { label: 'Triggered', detail: 'No paper fill', tone: 'pending', state: 'triggered' }
        : p2.armed ? { label: 'Armed', detail: 'Planned', tone: 'pending', state: 'armed' }
          : { label: 'Watching', detail: 'No entry yet', tone: 'muted', state: 'watching' };
  }

  // A positive width also makes entry-and-exit-on-the-same-candle visible.
  function boxGeometry(position, startX, endX, toY, plotWidth) {
    if (!position || startX === null || endX === null) return null;
    const entry = toY(position.entry), stop = toY(position.stop), target = toY(position.target);
    if ([entry, stop, target, startX, endX].some((v) => v === null || !Number.isFinite(v))) return null;
    const left = Math.max(0, Math.min(startX, endX) - 4);
    const right = Math.min(plotWidth, Math.max(startX, endX) + 18);
    if (right <= left) return null;
    return { left, right, entry, stop, target,
      rewardTop: Math.min(entry, target), rewardHeight: Math.abs(entry - target),
      riskTop: Math.min(entry, stop), riskHeight: Math.abs(entry - stop) };
  }
  return { finite, project, position, outcome, boxGeometry };
}));
