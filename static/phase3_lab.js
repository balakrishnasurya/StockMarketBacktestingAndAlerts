/* Phase 3 Lab page: strike-selection evidence, production-gate reruns and review log.
 *
 * The page is evidence-only: it displays the recorded Phase-3 gate result, lets a
 * reviewer rerun the production OI gate at two named anchors, inspect the captured
 * strike chain at any candle close, compare runs and record an expected answer /
 * verdict. Every API string is untrusted and is escaped before it reaches innerHTML.
 */
(function () {
  'use strict';

  const root = document.getElementById('page-phase3_lab');
  if (!root) return;

  // ── DOM / toast / fetch helpers ────────────────────────────────────────

  const $ = (selector) => root.querySelector(selector);
  const $$ = (selector) => Array.from(root.querySelectorAll(selector));
  const setText = (selector, text) => { const node = $(selector); if (node) node.textContent = text; };
  const setHtml = (selector, html) => { const node = $(selector); if (node) node.innerHTML = html; };
  const setHidden = (selector, hidden) => { const node = $(selector); if (node) node.hidden = Boolean(hidden); };
  const setDisabled = (selector, disabled) => { const node = $(selector); if (node) node.disabled = Boolean(disabled); };

  const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[char]));
  const attribute = (value) => escapeHtml(String(value ?? ''));

  const show = (message, kind) => {
    if (window.DeskToast) window.DeskToast(message, kind || 'info');
    else setText('#p3RunSummary', message);
  };

  async function api(url, method, body) {
    const options = { method: method || 'GET', cache: 'no-store', headers: {} };
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    const response = await fetch(url, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) {
      const error = new Error(data.error || `Request failed (${response.status})`);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  // ── State ──────────────────────────────────────────────────────────────

  const state = {
    initialized: false,
    loading: false,
    reviewBusy: false,
    editorDirty: false,
    cases: [],
    thresholdDefaults: {},
    verdicts: {},
    selected: null,
    case: null,
    summary: null,
    position: 0,
    playing: false,
    playTimer: null,
    indexChart: null,
    indexSeries: null,
    indexPriceLines: [],
    indexObserver: null,
    chartKey: null,
    currentRun: null,
    runReview: null,
    snapshot: null,
    history: [],
    review: null,
    baselineId: null,
    compare: null,
  };

  // ── Formatting / labels ────────────────────────────────────────────────

  const clamp = (value, minimum, maximum) => Math.max(minimum, Math.min(maximum, value));

  const num = (value, digits) => {
    if (value === null || value === undefined || value === '') return '—';
    const number = Number(value);
    if (!Number.isFinite(number)) return '—';
    return number.toLocaleString('en-IN', { maximumFractionDigits: digits === undefined ? 2 : digits });
  };
  const fixed = (value, digits) => {
    const number = Number(value);
    if (value === null || value === undefined || value === '' || !Number.isFinite(number)) return '—';
    return number.toFixed(digits === undefined ? 2 : digits);
  };
  const lakh = (value, digits) => (value === null || value === undefined || value === '' || !Number.isFinite(Number(value))
    ? '—'
    : `${fixed(value, digits)}L`);
  const signed = (value, digits) => {
    if (value === null || value === undefined || value === '' || !Number.isFinite(Number(value))) return '—';
    const number = Number(value);
    return `${number > 0 ? '+' : ''}${fixed(number, digits)}`;
  };
  const signedLakh = (value, digits) => {
    if (value === null || value === undefined || value === '' || !Number.isFinite(Number(value))) return '—';
    return `${signed(value, digits)}L`;
  };
  const strikeNum = (value) => num(value, 2);
  const shortHash = (value) => String(value || '').slice(0, 8) || '—';
  const truncate = (value, length) => {
    const text = String(value ?? '');
    return text.length > length ? `${text.slice(0, length - 1)}…` : text;
  };

  const IST_DATE_TIME = new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false,
  });
  function dateTimeLabel(value) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value).replace('T', ' ').slice(0, 16);
    return IST_DATE_TIME.format(date);
  }

  function unixTime(value) {
    const parsed = new Date(`${String(value || '').replace(' ', 'T')}:00+05:30`).getTime();
    return Math.floor((Number.isNaN(parsed) ? 0 : parsed) / 1000);
  }
  const istClock = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', hour12: false });
  const istDate = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short' });
  const istDateTime = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false });
  function chartTime(time, tickType) {
    if (typeof time !== 'number') return String(time);
    const date = new Date(time * 1000);
    return (tickType === undefined ? istDateTime : tickType <= 2 ? istDate : istClock).format(date);
  }

  const KIND_LABELS = { recorded: 'Recorded', synthetic: 'Synthetic' };
  const PROVENANCE_LABELS = {
    live: 'recorded',
    recorded: 'recorded',
    captured: 'recorded',
    recorded_summary: 'reconstructed',
    recorded_summary_reconstruction: 'reconstructed',
    reconstructed: 'reconstructed',
    synthetic: 'synthetic',
    synthetic_fixture: 'synthetic',
    reviewer_edit: 'reviewer edit',
    fixture: 'fixture',
    none: 'missing',
    missing: 'missing',
    not_captured: 'not captured',
  };
  const VERDICT_LABELS = {
    correct: 'Correct',
    change_requested: 'Wrong — change requested',
    needs_evidence: 'Need more data',
    unreviewed: 'Unreviewed',
  };

  const kindLabel = (kind) => KIND_LABELS[kind] || String(kind || 'case');
  const provenance = (kind) => {
    if (kind === null || kind === undefined || kind === '') return 'missing';
    const key = String(kind).toLowerCase();
    return PROVENANCE_LABELS[key] || key.replaceAll('_', ' ');
  };
  const provenanceChip = (kind) => {
    const label = provenance(kind);
    const tone = label === 'missing' || label === 'not captured' ? ' is-missing' : label === 'synthetic' ? ' is-pcr' : label === 'reconstructed' ? ' is-target' : '';
    return `<span class="p3-row-role${tone}">${escapeHtml(label)}</span>`;
  };
  function verdictLabel(verdict) {
    return (state.verdicts && state.verdicts[verdict]) || VERDICT_LABELS[verdict] || String(verdict || 'Unreviewed');
  }
  function verdictTone(verdict) {
    return ({ correct: 'good', change_requested: 'bad', needs_evidence: 'pending' })[verdict] || '';
  }
  const verdictChip = (verdict) => `<span class="lab-chip ${verdictTone(verdict)}">${escapeHtml(verdictLabel(verdict || 'unreviewed'))}</span>`;
  const gateTone = (gate) => (gate === 'PASS' ? 'is-pass' : gate === 'BLOCK' ? 'is-block' : 'is-unknown');
  const gateHtml = (gate) => `<span class="p3-gate ${gateTone(gate)}">${escapeHtml(gate || '—')}</span>`;
  function casePhase3() {
    return (state.summary && state.summary.phase3) || (state.case && state.case.phase3) || {};
  }
  function phase3StatusLabel(summary) {
    const phase3 = (summary && summary.phase3) || casePhase3();
    if (phase3.reached === false) return 'Phase 3 not reached';
    return `Phase 3 ${phase3.status || '—'}`;
  }
  function phase3StatusTone(summary) {
    const phase3 = (summary && summary.phase3) || casePhase3();
    if (phase3.reached === false) return 'pending';
    if (phase3.status === 'PASS') return 'good';
    if (phase3.status === 'BLOCK') return 'bad';
    return 'pending';
  }
  function caseReached() {
    return casePhase3().reached !== false;
  }
  function barCloseClock(clock) {
    const parts = String(clock || '').split(':').map(Number);
    if (parts.length !== 2 || !Number.isFinite(parts[0]) || !Number.isFinite(parts[1])) return '';
    const total = parts[0] * 60 + parts[1] + 5;
    return `${String(Math.floor(total / 60) % 24).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`;
  }
  const formatCheckValue = (value) => {
    if (typeof value === 'number') return Number.isInteger(value) ? num(value) : num(value, 2);
    if (value === null || value === undefined || value === '') return '—';
    return String(value);
  };

  // ── Chart wiring ──────────────────────────────────────────────────────

  function chartCase() {
    if (state.snapshot && state.snapshot.case) return state.snapshot.case;
    return state.case;
  }
  function chartBars() {
    const caseData = chartCase();
    return (caseData && Array.isArray(caseData.bars)) ? caseData.bars : [];
  }
  function baseChartOptions() {
    const muted = getComputedStyle(document.body).getPropertyValue('--muted').trim() || '#94a3b8';
    return {
      layout: { background: { color: 'transparent' }, textColor: muted },
      grid: { vertLines: { color: 'rgba(128,145,170,.08)' }, horzLines: { color: 'rgba(128,145,170,.08)' } },
      rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.16, bottom: 0.16 } },
      leftPriceScale: { visible: false, borderVisible: false },
      timeScale: { timeVisible: true, secondsVisible: false, borderVisible: false, tickMarkFormatter: chartTime },
      localization: { timeFormatter: (time) => chartTime(time) },
    };
  }
  function ensureIndexChart() {
    if (state.indexChart) return state.indexChart;
    const target = $('#p3Chart');
    if (!channelChartLibrary(target)) return null;
    target.innerHTML = '';
    const chart = window.LightweightCharts.createChart(target, Object.assign(baseChartOptions(), {
      width: target.clientWidth || 900,
      height: target.clientHeight || 420,
    }));
    const series = chart.addCandlestickSeries({
      upColor: '#17b98f', downColor: '#ef5c72', borderUpColor: '#17b98f', borderDownColor: '#ef5c72',
      wickUpColor: '#17b98f', wickDownColor: '#ef5c72',
    });
    state.indexChart = chart;
    state.indexSeries = series;
    state.indexPriceLines = [];
    if (window.ResizeObserver) {
      state.indexObserver = new ResizeObserver(() => {
        if (state.indexChart && target.clientWidth) {
          state.indexChart.resize(target.clientWidth, target.clientHeight);
          frameIndexChart();
        }
      });
      state.indexObserver.observe(target);
    }
    return chart;
  }
  function channelChartLibrary(target) {
    if (window.LightweightCharts && typeof window.LightweightCharts.createChart === 'function') return true;
    if (target) target.innerHTML = '<div class="p3-gap-box">The LightweightCharts library did not load, so this chart cannot be drawn.</div>';
    return false;
  }
  function frameIndexChart() {
    if (!state.indexChart) return;
    const bars = chartBars();
    const target = $('#p3Chart');
    const width = target ? target.clientWidth : 0;
    if (!bars.length || !width) return;
    const visibleBars = Math.max(bars.length + 6, width / 34);
    const middle = (bars.length - 1) / 2;
    state.indexChart.timeScale().setVisibleLogicalRange({ from: middle - visibleBars / 2, to: middle + visibleBars / 2 });
  }

  function clearIndexChartOverlays() {
    if (!state.indexSeries) return;
    state.indexPriceLines.forEach((line) => {
      try { state.indexSeries.removePriceLine(line); } catch (_) { /* chart was replaced */ }
    });
    state.indexPriceLines = [];
  }

  function observationBarIndex(observationId) {
    const caseData = chartCase();
    if (!caseData || !observationId) return null;
    for (let index = 0; index < (caseData.observations || []).length; index += 1) {
      if (caseData.observations[index].id === observationId) {
        const value = Number(caseData.observations[index].bar_index);
        return Number.isFinite(value) ? value : null;
      }
    }
    return null;
  }

  // The chart marks the latest observation captured by this candle close, capped
  // at the trigger close — the same rule the run's bar-close evidence uses.
  function latestVisibleObservation(caseData, position) {
    const bars = Array.isArray(caseData.bars) ? caseData.bars : [];
    const bar = bars[clamp(position, 0, Math.max(0, bars.length - 1))];
    const observations = Array.isArray(caseData.observations) ? caseData.observations : [];
    if (!bar || !observations.length) return null;
    const trigger = caseData.trigger || {};
    const decisionCutoff = String(trigger.close_time || trigger.time || '');
    const cursorClose = barCloseClock(bar.clock);
    const cutoff = decisionCutoff && cursorClose && cursorClose < decisionCutoff ? cursorClose : (decisionCutoff || cursorClose);
    let latest = null;
    observations.forEach((observation) => {
      const observedAt = String(observation.observed_at || '');
      if (!observedAt || !cutoff || observedAt > cutoff) return;
      const latestAt = latest ? String(latest.observed_at || '') : '';
      if (!latest || observedAt > latestAt || (observedAt === latestAt && String(observation.id) > String(latest.id))) latest = observation;
    });
    return latest;
  }

  function renderIndexChart() {
    const caseData = chartCase();
    if (!caseData) return;
    const chart = ensureIndexChart();
    if (!chart || !state.indexSeries) return;
    const bars = chartBars();
    if (!bars.length) {
      state.indexSeries.setData([]);
      setHtml('#p3ChartLegend', '<span>No candles captured for this case.</span>');
      return;
    }
    const position = clamp(state.position, 0, bars.length - 1);
    state.indexSeries.setData(bars.map((bar, index) => (index <= position
      ? { time: unixTime(bar.time), open: Number(bar.open), high: Number(bar.high), low: Number(bar.low), close: Number(bar.close) }
      : { time: unixTime(bar.time) })));

    clearIndexChartOverlays();
    const anchors = caseData.anchors || {};
    if (Number.isFinite(Number(anchors.level))) {
      state.indexPriceLines.push(state.indexSeries.createPriceLine({
        price: Number(anchors.level), color: '#6ca9f4', lineWidth: 1, lineStyle: 2,
        axisLabelVisible: true, title: `Broken level ${num(anchors.level)}`,
      }));
    }
    if (Number.isFinite(Number(anchors.entry))) {
      state.indexPriceLines.push(state.indexSeries.createPriceLine({
        price: Number(anchors.entry), color: '#eab308', lineWidth: 1, lineStyle: 2,
        axisLabelVisible: true, title: `Phase 2 entry ${num(anchors.entry)}`,
      }));
    }

    const side = String(caseData.side || 'CE').toUpperCase();
    const below = side === 'CE' ? 'belowBar' : 'aboveBar';
    const above = side === 'CE' ? 'aboveBar' : 'belowBar';
    const markers = [];
    const markerStyles = {
      breakout: { text: 'B', color: '#6ca9f4', shape: 'arrowUp' },
      armed: { text: 'P', color: '#eab308', shape: 'circle' },
      trigger: { text: 'T', color: '#17b98f', shape: 'arrowUp' },
    };
    (caseData.events || []).forEach((event) => {
      const index = Number(event.bar_index);
      const style = markerStyles[event.kind];
      if (!Number.isFinite(index) || !style || index > position || index < 0 || index >= bars.length) return;
      markers.push({
        time: unixTime(bars[index].time),
        position: below,
        color: style.color,
        shape: style.shape,
        text: `${style.text} ${event.label || event.kind}`,
      });
    });
    let packetBrief = null;
    if (state.snapshot) {
      packetBrief = (state.currentRun && state.currentRun.evidence) || null;
    } else {
      const observation = latestVisibleObservation(caseData, position);
      if (observation) packetBrief = { observation_id: observation.id, observed_at: observation.observed_at };
    }
    if (packetBrief && packetBrief.observation_id) {
      const index = observationBarIndex(packetBrief.observation_id);
      if (index !== null && index <= position && index < bars.length) {
        markers.push({
          time: unixTime(bars[index].time),
          position: above,
          color: '#a78bfa',
          shape: 'circle',
          text: `OI ${packetBrief.observed_at || ''}`.trim(),
          size: 0.9,
        });
      }
    }
    markers.sort((left, right) => left.time - right.time || String(left.text).localeCompare(String(right.text)));
    state.indexSeries.setMarkers(markers);

    const legend = [];
    if (Number.isFinite(Number(anchors.level))) legend.push(`<span class="is-manual"><i></i>Broken level ${escapeHtml(num(anchors.level))}</span>`);
    if (Number.isFinite(Number(anchors.entry))) legend.push(`<span class="is-entry"><i></i>Phase 2 entry ${escapeHtml(num(anchors.entry))}</span>`);
    legend.push('<span class="lab-marker-key is-breakout">B Breakout</span>');
    legend.push('<span class="lab-marker-key is-armed">P Armed</span>');
    legend.push('<span class="lab-marker-key is-trigger">T Trigger</span>');
    legend.push('<span class="lab-marker-key is-oi">● OI observation</span>');
    legend.push(`<span>${bars.length - position - 1} future candles drawn hollow</span>`);
    setHtml('#p3ChartLegend', legend.join(''));

    const chartKey = `${state.selected || 'case'}:${state.snapshot ? `run-${state.snapshot.detail.id}` : 'live'}:${bars.length}`;
    if (state.chartKey !== chartKey) {
      frameIndexChart();
      state.chartKey = chartKey;
    }
  }

  function syncIndexCursor() {
    if (!state.indexChart || !state.indexSeries) return;
    const bars = chartBars();
    const bar = bars[clamp(state.position, 0, Math.max(0, bars.length - 1))];
    if (!bar) return;
    try {
      state.indexChart.setCrosshairPosition(Number(bar.close), unixTime(bar.time), state.indexSeries);
    } catch (_) { /* the selection still updates */ }
  }
  // ── Engine status ─────────────────────────────────────────────────────

  function setEngine(engine) {
    const banner = $('#p3EngineBanner');
    if (!banner) return;
    const restart = Boolean(engine && engine.restart_required);
    banner.hidden = !restart;
    banner.classList.toggle('is-blocked', restart);
    if (!engine) return;
    if (restart) {
      setText('#p3EngineTitle', 'Restart required');
      const changed = (engine.changed_files || []).map((item) => `${item.file}: loaded ${shortHash(item.loaded)}, disk ${shortHash(item.disk)}`).join(' · ');
      setText('#p3EngineText', `${engine.note || 'The Flask process is running strategy code loaded earlier.'}${changed ? ` ${changed}.` : ''} Restart the server, refresh this page, then run the case again.`);
    } else {
      setText('#p3EngineTitle', 'Engine matches disk');
      setText('#p3EngineText', engine.note || 'Loaded strategy code matches the file on disk.');
    }
  }
  async function refreshEngine() {
    try {
      const catalog = await api('/api/phase3-lab');
      setEngine(catalog.engine);
      if (catalog.engine && catalog.engine.restart_required) show('The Flask process still runs strategy code loaded earlier. Restart the server, then refresh.', 'warn');
      else show('Engine status is current: loaded code matches the file on disk.', 'success');
    } catch (error) {
      show(error.message, 'error');
    }
  }

  // ── Case picker / catalog ─────────────────────────────────────────────

  function renderCaseOptions() {
    const search = $('#p3CaseSearch');
    const query = (search ? search.value : '').trim().toLowerCase();
    const cases = state.cases || [];
    const filtered = cases.filter((item) => `${item.title || ''} ${item.kind || ''} ${item.id || ''} ${item.phase3 ? item.phase3.status : ''} ${item.revision || ''}`.toLowerCase().includes(query));
    setText('#p3CaseCount', filtered.length === cases.length ? `${cases.length} case${cases.length === 1 ? '' : 's'}` : `${filtered.length} of ${cases.length}`);
    if (!filtered.length) {
      setHtml('#p3CaseOptions', `<div class="lab-case-empty">${cases.length ? 'No case matches this search.' : 'Loading cases…'}</div>`);
      return;
    }
    setHtml('#p3CaseOptions', filtered.map((item) => {
      const index = cases.indexOf(item) + 1;
      const phase3 = item.phase3 || {};
      const meta = [
        kindLabel(item.kind),
        `r${item.revision || 1}`,
        phase3.reached === false ? 'Phase 3 not reached' : `recorded gate ${phase3.status || '—'}`,
        item.run_count ? `${item.run_count} run${item.run_count === 1 ? '' : 's'}` : 'no runs',
      ].filter(Boolean).join(' · ');
      return `<button type="button" class="lab-case-option ${item.id === state.selected ? 'is-current' : ''}" data-case-choice="${attribute(item.id)}"${item.id === state.selected ? ' aria-current="true"' : ''}>
        <span class="lab-case-option-number">${index}</span>
        <span class="lab-case-option-main"><b>${escapeHtml(item.title || item.id)}</b><small>${escapeHtml(meta)}</small></span>
        <span class="lab-chip ${verdictTone(item.review_status || 'unreviewed')}">${escapeHtml(verdictLabel(item.review_status || 'unreviewed'))}</span>
      </button>`;
    }).join(''));
  }

  function renderCasePickerSummary() {
    const summary = state.summary || {};
    const index = state.cases.findIndex((item) => item.id === state.selected);
    setText('#p3CaseSelectedNumber', index >= 0 ? String(index + 1) : '—');
    setText('#p3CaseSelectedTitle', summary.title || (state.case && state.case.title) || 'Untitled case');
    setText('#p3CaseSelectedRevision', summary.revision ? `r${summary.revision}` : '');
    const chip = $('#p3CaseChip');
    if (chip) {
      chip.textContent = kindLabel(summary.kind);
      chip.className = `lab-chip ${summary.kind === 'synthetic' ? 'pending' : ''}`;
    }
  }

  function closeCasePicker() {
    const picker = $('#p3CasePicker');
    if (picker) picker.open = false;
    const search = $('#p3CaseSearch');
    if (search) search.value = '';
    renderCaseOptions();
  }

  async function chooseCase(caseId) {
    if (!caseId) return;
    closeCasePicker();
    if (caseId === state.selected && state.case) {
      if (state.snapshot) await exitSnapshot();
      return;
    }
    stopPlay();
    try {
      await loadCase(caseId);
    } catch (error) {
      show(error.message, 'error');
      setText('#p3RunSummary', `Could not open case ${caseId}: ${error.message}`);
    }
  }

  async function loadCatalog(preferredId) {
    const catalog = await api('/api/phase3-lab');
    state.cases = Array.isArray(catalog.cases) ? catalog.cases : [];
    state.thresholdDefaults = catalog.threshold_defaults || {};
    state.verdicts = catalog.verdicts || state.verdicts;
    setEngine(catalog.engine);
    renderCaseOptions();
    const wanted = preferredId || state.selected;
    const nextId = wanted && state.cases.some((item) => item.id === wanted) ? wanted : (state.cases[0] && state.cases[0].id);
    if (!nextId) {
      setText('#p3RunSummary', 'No Phase 3 Lab cases are available.');
      return;
    }
    await loadCase(nextId);
  }

  // ── Case detail loading ───────────────────────────────────────────────

  async function loadCase(caseId) {
    state.loading = true;
    const detail = await api(`/api/phase3-lab/cases/${encodeURIComponent(caseId)}`);
    const caseData = detail.case || {};
    state.selected = caseId;
    state.case = caseData;
    state.summary = detail.summary || {};
    state.history = Array.isArray(detail.history) ? detail.history : [];
    state.review = detail.review || null;
    setEngine(detail.engine);
    state.compare = null;
    state.currentRun = null;
    state.runReview = null;
    state.snapshot = null;
    state.editorDirty = false;
    resetPromptPanel();
    setHidden('#p3SnapshotBack', true);
    const bars = Array.isArray(caseData.bars) ? caseData.bars : [];
    const focus = Number((caseData.focus || {}).bar_index || 0);
    state.position = clamp(Number.isFinite(focus) ? focus : 0, 0, Math.max(0, bars.length - 1));
    state.loading = false;
    renderAll();
    try { await ensureBaselineRun(); } catch (error) { show(error.message, 'error'); }
  }

  function renderAll() {
    renderCaseOptions();
    renderCasePickerSummary();
    renderRecordedStrip();
    renderQuickFacts();
    renderDialogue();
    renderTimeline();
    renderIndexChart();
    renderControls();
    renderReview();
    renderEditor();
    renderHistory();
    renderBaselineOptions();
    renderCompare();
    renderRunSummary();
  }

  // ── Recorded result strip (pinned) ────────────────────────────────────

  function renderRecordedStrip() {
    const summary = state.summary || {};
    const recorded = summary.recorded || (state.case && state.case.recorded) || {};
    const anchors = summary.anchors || (state.case && state.case.anchors) || {};
    const phase3 = summary.phase3 || (state.case && state.case.phase3) || {};

    const gateNode = $('#p3RecordedGate');
    if (gateNode) {
      gateNode.textContent = recorded.gate || '—';
      gateNode.className = `p3-gate ${gateTone(recorded.gate)}`;
    }
    setText('#p3RecordedRef', recorded.ref_strike !== null && recorded.ref_strike !== undefined ? strikeNum(recorded.ref_strike) : '—');
    const diffNode = $('#p3RecordedDiff');
    if (diffNode) {
      diffNode.textContent = recorded.diff !== null && recorded.diff !== undefined ? signedLakh(recorded.diff) : '—';
      diffNode.className = Number(recorded.diff) > 0 ? 'p3-diff pos' : Number(recorded.diff) < 0 ? 'p3-diff neg' : '';
    }
    setText('#p3RecordedThreshold', recorded.threshold !== null && recorded.threshold !== undefined ? lakh(recorded.threshold) : '—');
    setText('#p3RecordedObs', recorded.observed_at ? `${recorded.observed_at} IST` : '—');
    setText('#p3RecordedEntryAtm', anchors.entry_atm !== null && anchors.entry_atm !== undefined ? strikeNum(anchors.entry_atm) : '—');

    const sourceParts = [`${kindLabel(summary.kind)} case`, `revision r${summary.revision || 1}`];
    if (phase3.reached === false) sourceParts.push('no recorded Phase 3 gate — Phase 2 did not trigger');
    else {
      sourceParts.push(`gate summary provenance: ${provenance(recorded.source)}`);
      if (recorded.ladder_archived === false) sourceParts.push('full ladder not archived — reference row reconstructed, never invented');
    }
    setText('#p3RecordedSource', sourceParts.join(' · '));

    const notes = [];
    if (recorded.note) notes.push(recorded.note);
    else if (phase3.reached === false) notes.push(`Phase 2 did not trigger, so Phase 3 was never reached: ${phase3.reason || 'no gate result exists for this setup.'}`);
    if (recorded.reason && recorded.gate !== 'NOT_REACHED') notes.push(`Reason: ${recorded.reason}.`);
    notes.push('This strip is pinned: changing the practice rule or opening a frozen run never rewrites the recorded result.');
    if (state.snapshot && state.case && Number(state.snapshot.detail.case_revision) !== Number(state.case.revision)) {
      notes.push(`The open frozen run belongs to case revision r${state.snapshot.detail.case_revision}; the strip shows the current revision r${state.case.revision}.`);
    }
    setText('#p3RecordedNote', notes.join(' '));
  }

  // ── Quick facts for the simple verdict flow ───────────────────────────

  function quickFactCard(label, valueHtml, detail) {
    return `<div class="p3-quick-card"><span>${escapeHtml(label)}</span><b>${valueHtml}</b><small>${escapeHtml(detail)}</small></div>`;
  }

  function renderQuickFacts() {
    if (!state.case) { setHtml('#p3QuickFacts', ''); return; }
    const summary = state.summary || {};
    const recorded = summary.recorded || (state.case && state.case.recorded) || {};
    const anchors = summary.anchors || (state.case && state.case.anchors) || {};
    const phase3 = summary.phase3 || (state.case && state.case.phase3) || {};
    const settings = (state.case && state.case.settings) || {};
    const threshold = Number(settings.oi_threshold);
    const cards = [];
    if (phase3.reached === false) {
      cards.push(quickFactCard('Phase 3', gateHtml('—'), phase3.reason || 'Phase 2 did not trigger — no OI gate exists for this setup.'));
    } else {
      cards.push(quickFactCard(
        'Captured gate',
        `${gateHtml(recorded.gate)} ${recorded.ref_strike !== null && recorded.ref_strike !== undefined ? escapeHtml(strikeNum(recorded.ref_strike)) : ''}`,
        recorded.diff !== null && recorded.diff !== undefined
          ? `${signedLakh(recorded.diff)} vs a ${lakh(threshold)} threshold${recorded.observed_at ? ` · ${recorded.observed_at} IST` : ''}.`
          : 'No recorded directional difference.',
      ));
    }
    const entryAtm = anchors.entry_atm;
    if (entryAtm !== null && entryAtm !== undefined) {
      const run = state.currentRun && Number(state.currentRun.case_revision) === Number(state.case && state.case.revision) ? state.currentRun : null;
      const runGate = run && run.gate ? run.gate : null;
      let valueHtml = '<span class="p3-unknown">Run not loaded</span>';
      let detail = 'The current-rule run is loaded automatically; its gate result appears here.';
      if (run && run.status === 'NOT_REACHED') {
        valueHtml = gateHtml('—');
        detail = 'Phase 3 was not reached for this setup, so there is no gate result.';
      } else if (run) {
        valueHtml = gateHtml(run.status || 'UNKNOWN');
        if (run.used_row && runGate && runGate.diff !== null && runGate.diff !== undefined) {
          const runThreshold = runGate.threshold !== null && runGate.threshold !== undefined ? runGate.threshold : threshold;
          detail = `${signedLakh(runGate.diff)} vs a ${lakh(runThreshold)} threshold on the ${strikeNum(run.reference_strike)} reference row.`;
        } else if (runGate && runGate.reason) {
          detail = runGate.reason;
        } else {
          detail = run.reason || 'No OI row supplied the directional difference for this strike.';
        }
      }
      const used = recorded.ref_strike !== null && recorded.ref_strike !== undefined ? Number(recorded.ref_strike) : null;
      const gap = used !== null ? Math.abs(Number(entryAtm) - used) : null;
      cards.push(quickFactCard(
        `Current rule target (${strikeNum(entryAtm)})`,
        valueHtml,
        (gap !== null ? `${num(gap)} points away from the strike the captured gate used. ` : '') + detail,
      ));
    }
    cards.push(quickFactCard(
      'Your call',
      caseReached() ? 'Should this strike choice have been accepted?' : 'Was skipping Phase 3 the right outcome?',
      caseReached()
        ? 'Judge the strike choice and the gate result, then save a verdict with your reason below.'
        : 'Phase 2 never triggered, so no OI gate exists. Judge that outcome, then save a verdict with your reason below.',
    ));
    setHtml('#p3QuickFacts', cards.join(''));
  }

  // The verdict always attaches to a saved run. When a case is opened the
  // current-rule run is loaded — or created once — so the reviewer can simply
  // pick a verdict without hunting for a run button. A setup where Phase 3 was
  // never reached still gets its single recorded outcome run, so the reviewer
  // can judge that outcome instead of a gate.
  async function ensureBaselineRun() {
    if (!state.case || state.snapshot) {
      renderReview();
      return;
    }
    const revision = Number(state.case.revision);
    const matches = (state.history || []).filter((run) => Number(run.case_revision) === revision
      && run.anchor && run.anchor.key === 'entry_price'
      && (!run.view || run.view.key === 'bar_close'));
    let run = matches.length ? matches[matches.length - 1] : null;
    if (!run) {
      try {
        const result = await api('/api/phase3-lab/runs', 'POST', { case_id: state.selected, anchor: 'entry_price', view: 'bar_close' });
        run = result.run;
        state.history.push(result.run);
      } catch (error) {
        renderQuickFacts();
        renderReview();
        setText('#p3ReviewHint', error.status === 409
          ? 'Restart the Flask server, then refresh this page to load the recorded run.'
          : error.message);
        if (error.status !== 409) show(error.message, 'error');
        return;
      }
    }
    state.currentRun = run;
    state.runReview = null;
    try {
      const detail = await api(`/api/phase3-lab/runs/${encodeURIComponent(run.id)}`);
      state.currentRun = detail.run;
      state.runReview = detail.review || null;
    } catch (_) { /* the run summary already renders; the review form stays usable */ }
    renderQuickFacts();
    renderReview();
    renderHistory();
    renderBaselineOptions();
    renderRunSummary();
  }

  // ── Dialogue / timeline ──────────────────────────────────────────────

  function renderDialogue() {
    const caseData = chartCase() || {};
    const summary = state.summary || {};
    const recorded = caseData.recorded || summary.recorded || {};
    const anchors = caseData.anchors || summary.anchors || {};
    const phase3 = caseData.phase3 || summary.phase3 || {};
    setText('#p3CaseQuestion', caseData.question || summary.question || 'No question recorded for this case.');
    if (phase3.reached === false) {
      setText('#p3CaseAssumption', `Phase 3 not reached: ${phase3.reason || 'Phase 2 did not trigger'}. There is no recorded OI gate for this setup; the breakout-time snapshot is context only.`);
      setText('#p3CaseChallenge', 'Because Phase 2 never triggered, the honest answer is that Phase 3 was not reached. The Lab must not invent a gate result or strike reference. Record your verdict on that outcome below.');
      return;
    }
    const source = provenance(recorded.source);
    setText('#p3CaseAssumption', `The recorded gate${recorded.observed_at ? ` at ${recorded.observed_at} IST` : ''} read reference strike ${recorded.ref_strike !== null && recorded.ref_strike !== undefined ? strikeNum(recorded.ref_strike) : '—'} with a put-minus-call difference of ${recorded.diff !== null && recorded.diff !== undefined ? signedLakh(recorded.diff) : '—'} against a ${recorded.threshold !== null && recorded.threshold !== undefined ? lakh(recorded.threshold) : '—'} threshold → ${recorded.gate || '—'}. Provenance: ${source}${recorded.ladder_archived === false ? ' · gate summary only, reference row reconstructed' : ''}. Reason: ${recorded.reason || '—'}.`);
    const level = Number(anchors.level);
    const entry = Number(anchors.entry);
    const atm = summary.anchors && summary.anchors.entry_atm;
    if (!Number.isFinite(entry)) {
      setText('#p3CaseChallenge', 'This case has no Phase 2 entry price, so the reviewed rule cannot be evaluated. Which strike should the captured broken-level anchor have checked?');
      return;
    }
    setText('#p3CaseChallenge', `The current rule anchors the strike on the Phase 2 entry ${num(entry)} → ${atm !== null && atm !== undefined ? strikeNum(atm) : '—'}, while the captured gate at ${recorded.observed_at || '—'} IST read the broken Phase 1 level ${num(level)} → ${recorded.ref_strike !== null && recorded.ref_strike !== undefined ? strikeNum(recorded.ref_strike) : '—'}. Only the anchor changes, so a different gate means the strike choice decided the outcome. The captured gate passed; the current rule must read the 25,850 row that was never captured.`);
  }

  function timelineEntries() {
    const caseData = chartCase() || {};
    const bars = Array.isArray(caseData.bars) ? caseData.bars : [];
    const entries = new Map();
    if (!bars.length) return entries;
    entries.set(0, 'session start');
    (caseData.events || []).forEach((event) => {
      const index = Number(event.bar_index);
      if (Number.isInteger(index) && index >= 0 && index < bars.length) entries.set(index, `${event.label || event.kind}${event.time ? ` ${event.time}` : ''}`);
    });
    const focus = Number((caseData.focus || {}).bar_index);
    if (Number.isInteger(focus) && focus >= 0 && focus < bars.length && !entries.has(focus)) entries.set(focus, `focus · ${(caseData.focus || {}).reason || 'selected candle'}`);
    entries.set(bars.length - 1, 'session end');
    return entries;
  }

  function renderTimeline() {
    const caseData = chartCase() || {};
    const bars = Array.isArray(caseData.bars) ? caseData.bars : [];
    if (!bars.length) {
      setText('#p3CaseFocus', 'Chart candle times (IST)');
      setHtml('#p3CaseTimeline', '');
      return;
    }
    const focus = (caseData.focus || {}).reason || 'selected candle';
    setText('#p3CaseFocus', `Chart candle times (IST) · ${focus} · ${bars.length} five-minute candles`);
    const entries = timelineEntries();
    const indices = Array.from(entries.keys()).sort((a, b) => a - b);
    setHtml('#p3CaseTimeline', indices.map((index) => {
      const bar = bars[index] || {};
      const label = entries.get(index);
      return `<button type="button" class="lab-guide-candle ${index === Number((caseData.focus || {}).bar_index) ? 'is-key' : ''}" data-candle-index="${index}" title="${attribute(`${bar.time} IST · ${label}`)}"><time>${escapeHtml(bar.clock || '—')} IST</time><span>${escapeHtml(label)}</span></button>`;
    }).join(''));
    markTimelineCurrent();
  }

  function markTimelineCurrent() {
    $$('#p3CaseTimeline [data-candle-index]').forEach((button) => {
      button.classList.toggle('is-current', Number(button.dataset.candleIndex) === state.position);
    });
  }

  // ── Playback controls ─────────────────────────────────────────────────

  function renderControls() {
    const bars = chartBars();
    const position = bars.length ? clamp(state.position, 0, bars.length - 1) : 0;
    const scrub = $('#p3Scrub');
    if (scrub) {
      scrub.max = String(Math.max(0, bars.length - 1));
      scrub.value = String(position);
    }
    const bar = bars[position];
    setText('#p3Position', bars.length ? `${bar.clock || '—'} IST · ${position + 1}/${bars.length}` : '—');
    markTimelineCurrent();
  }

  function stopPlay() {
    if (state.playTimer) clearTimeout(state.playTimer);
    state.playTimer = null;
    state.playing = false;
    setText('#p3Play', 'Play');
  }

  function schedulePlayTick() {
    if (state.playTimer) clearTimeout(state.playTimer);
    const speed = Math.max(1, Number(($('#p3ReplaySpeed') || {}).value) || 12);
    state.playTimer = setTimeout(() => {
      state.playTimer = null;
      if (!state.playing) return;
      if (!root.getClientRects().length) { stopPlay(); return; }
      const bars = chartBars();
      if (!bars.length || state.position >= bars.length - 1) { stopPlay(); return; }
      seek(state.position + 1, { fromPlay: true });
      schedulePlayTick();
    }, speed * 1000);
  }

  function togglePlay() {
    if (state.playing) { stopPlay(); return; }
    const bars = chartBars();
    if (bars.length < 2) return;
    if (state.position >= bars.length - 1) seek(0, { fromPlay: true });
    state.playing = true;
    setText('#p3Play', 'Pause');
    schedulePlayTick();
  }

  function seek(index, options) {
    const opts = options || {};
    const bars = chartBars();
    if (!bars.length) return;
    const next = clamp(Number(index) || 0, 0, bars.length - 1);
    if (!opts.fromPlay) stopPlay();
    state.position = next;
    renderIndexChart();
    renderControls();
    syncIndexCursor();
  }

  // ── Review form ───────────────────────────────────────────────────────

  // The agent prompt is generated from a saved verdict, exactly like the Phase 2
  // Lab: prefer the verdict saved on the loaded run, otherwise the latest saved
  // verdict for this case revision. A saved verdict always names its own run, so
  // the prompt can be copied without re-running the case first.
  function activeReview() {
    return state.runReview || state.review || null;
  }

  function updateReviewAvailability() {
    const enabled = Boolean(state.currentRun);
    setDisabled('#p3Verdict', !enabled || state.reviewBusy);
    setDisabled('#p3ReviewNotes', !enabled || state.reviewBusy);
    setDisabled('#p3SaveReview', !enabled || state.reviewBusy);
    const review = activeReview();
    const canPrompt = Boolean(review && review.run_id) && !state.reviewBusy;
    setDisabled('#p3PromptPreview', !canPrompt);
    const promptButton = $('#p3PromptPreview');
    if (promptButton) {
      if (!review || !review.run_id) promptButton.title = 'Save a verdict first';
      else if (state.runReview) promptButton.title = 'Generate the copy/paste coding-agent prompt from this verdict';
      else promptButton.title = `Generate the copy/paste coding-agent prompt from the latest saved verdict for this case (run ${shortHash(review.run_id)})`;
    }
    if (state.reviewBusy) {
      setText('#p3ReviewHint', 'Saving the verdict…');
      return;
    }
    if (!enabled) {
      setText('#p3ReviewHint', 'Loading the recorded run for this case…');
      return;
    }
    if (!state.runReview && review && review.run_id && !state.snapshot) {
      setText('#p3ReviewHint', `The last saved verdict is on run ${shortHash(review.run_id)}; the agent prompt uses it. Save a verdict on this run to attach the review to this run.`);
      return;
    }
    setText('#p3ReviewHint', '');
  }

  function resetPromptPanel() {
    setHidden('#p3PromptPanel', true);
    setText('#p3PromptStatus', '');
    setText('#p3PromptMeta', '');
    const textarea = $('#p3PromptText');
    if (textarea) textarea.value = '';
  }

  async function previewPrompt() {
    const review = activeReview();
    const runId = (review && review.run_id) || (state.currentRun && state.currentRun.id);
    if (!review) { show('Save a verdict before generating a prompt.', 'warn'); return; }
    if (!runId) { show('The reviewed run is no longer available.', 'error'); return; }
    setDisabled('#p3PromptPreview', true);
    try {
      const data = await api(`/api/phase3-lab/runs/${encodeURIComponent(runId)}/prompt?review_id=${encodeURIComponent(review.id)}`);
      const textarea = $('#p3PromptText');
      if (textarea) textarea.value = data.prompt;
      setText('#p3PromptMeta', `· ${data.verdict_label || verdictLabel(data.verdict)} · run ${shortHash(runId)} · ${Number((data.prompt || '').length).toLocaleString('en-IN')} characters`);
      setHidden('#p3PromptPanel', false);
      const panel = $('#p3PromptPanel');
      if (panel) panel.open = true;
      setText('#p3PromptStatus', 'Previewed. Copy it into your coding agent when ready.');
      setText('#p3ReviewHint', '');
    } catch (error) {
      setText('#p3ReviewHint', error.message);
      show(error.message, 'error');
    } finally {
      updateReviewAvailability();
    }
  }

  async function copyPrompt() {
    const textarea = $('#p3PromptText');
    const text = textarea ? textarea.value : '';
    if (!text) { show('Generate the prompt first.', 'warn'); return; }
    try {
      if (!navigator.clipboard || !navigator.clipboard.writeText) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(text);
      setText('#p3PromptStatus', 'Prompt copied. Paste it into your coding agent.');
      show('Coding-agent prompt copied.', 'success');
    } catch (error) {
      if (textarea) { textarea.focus(); textarea.select(); }
      setText('#p3PromptStatus', 'Copy failed — the prompt is selected; copy it manually.');
      show('Copy failed. The prompt is selected; copy it manually.', 'warn');
    }
  }

  function renderSavedReview() {
    let review = state.runReview;
    let prefix = '';
    if (!review && state.review) {
      review = state.review;
      prefix = 'Latest saved review on this case revision';
      if (review.run_id) prefix += ` (run ${shortHash(review.run_id)})`;
      prefix += '. ';
    }
    const node = $('#p3SavedReview');
    if (!node) return;
    if (!review) {
      node.hidden = true;
      node.innerHTML = '';
      return;
    }
    node.hidden = false;
    const parts = [];
    parts.push(`<b>${escapeHtml(review.verdict_label || verdictLabel(review.verdict))}</b>`);
    parts.push(`<span class="p3-cell-sub">${escapeHtml(prefix)}saved ${escapeHtml(dateTimeLabel(review.at))}${review.run_id ? ` · run ${escapeHtml(shortHash(review.run_id))}` : ''}</span>`);
    if (review.notes) parts.push(`<p>${escapeHtml(review.notes)}</p>`);
    node.innerHTML = parts.join('');
  }

  function renderReview() {
    const run = state.currentRun;
    const enabled = Boolean(run);
    const verdict = $('#p3Verdict');
    const notes = $('#p3ReviewNotes');
    if (verdict) verdict.value = state.runReview ? state.runReview.verdict : '';
    if (notes) notes.value = state.runReview ? (state.runReview.notes || '') : '';
    const status = $('#p3ReviewStatus');
    if (status) {
      const key = state.runReview ? state.runReview.verdict : (enabled ? 'unreviewed' : null);
      status.textContent = key ? verdictLabel(key) : 'No run loaded';
      status.className = `lab-chip ${key ? verdictTone(key) : ''}`;
    }
    let context;
    if (state.snapshot && run) {
      context = `Frozen run ${shortHash(run.id)} · ${(run.anchor && run.anchor.label) || ''} · ${(run.view && run.view.label) || ''} · gate ${run.status || '—'} · case revision r${run.case_revision || '—'}. Your verdict is stored against this snapshot.`;
    } else if (run && run.status === 'NOT_REACHED') {
      const reason = (state.summary && state.summary.phase3 && state.summary.phase3.reason) || 'Phase 2 did not trigger';
      context = `Judging the outcome: Phase 3 was not reached (${reason}). No OI gate exists for this setup, so judge whether skipping Phase 3 was the right result; your verdict is stored against this run.`;
    } else if (run) {
      context = `Judging the ${(run.anchor && (run.anchor.short || run.anchor.label)) || 'recorded'} gate: ${run.status || '—'}${(run.evidence && run.evidence.observed_at) ? ` · evidence ${run.evidence.observed_at} IST` : ''} · case revision r${run.case_revision || '—'}. The recorded result stays pinned above.`;
    } else if (state.case && !caseReached()) {
      context = 'Phase 3 was not reached for this setup — preparing its recorded outcome for review…';
    } else {
      context = 'Loading the recorded run for this case…';
    }
    setText('#p3ReviewContext', context);
    renderSavedReview();
    updateReviewAvailability();
  }

  async function saveReview() {
    if (!state.currentRun || state.reviewBusy) return;
    const verdict = $('#p3Verdict') ? $('#p3Verdict').value : '';
    const notes = (($('#p3ReviewNotes') ? $('#p3ReviewNotes').value : '') || '').trim();
    if (!verdict) { show('Choose a verdict before saving.', 'warn'); return; }
    if (verdict !== 'correct' && notes.length < 3) { show('Explain what you observed and what should change (or which evidence is missing).', 'warn'); return; }
    state.reviewBusy = true;
    updateReviewAvailability();
    let savedReview = null;
    try {
      const result = await api('/api/phase3-lab/reviews', 'POST', { run_id: state.currentRun.id, verdict, notes });
      state.runReview = result.review || null;
      // Keep the case-level verdict in sync so the agent prompt stays available
      // even after switching to another run of this case revision.
      if (result.review) {
        state.review = result.review;
        if (state.summary) state.summary.review = result.review;
        const caseItem = (state.cases || []).find((item) => item.id === state.selected);
        if (caseItem) { caseItem.review_status = verdict; caseItem.review = result.review; }
      }
      savedReview = result.review || null;
      const runId = state.currentRun.id;
      state.history = (state.history || []).map((run) => (run.id === runId ? Object.assign({}, run, { review_status: verdict }) : run));
      if (state.summary) state.summary.review_status = verdict;
      renderReview();
      renderHistory();
      resetPromptPanel();
      show('Verdict saved for this run.', 'success');
    } catch (error) {
      setText('#p3ReviewHint', error.message);
      show(error.message, 'error');
      if (error.status === 400) updateReviewAvailability();
    } finally {
      state.reviewBusy = false;
      updateReviewAvailability();
    }
    if (savedReview) {
      setText('#p3ReviewHint', 'Verdict saved for this run. Copy the agent prompt to hand it to a coding agent.');
    }
  }

  // ── History / baseline / compare ──────────────────────────────────────

  function renderHistory() {
    const runs = Array.isArray(state.history) ? state.history : [];
    setText('#p3HistoryCount', runs.length
      ? `${runs.length} run${runs.length === 1 ? '' : 's'}${state.snapshot ? ' · viewing frozen run' : ''}`
      : '0 runs');
    if (!runs.length) {
      setHtml('#p3HistoryRows', '<tr><td colspan="10" class="p3-empty">No runs are stored for this case revision yet.</td></tr>');
      return;
    }
    const currentId = state.currentRun && state.currentRun.id;
    setHtml('#p3HistoryRows', runs.slice().reverse().map((run) => {
      const gate = run.status || 'UNKNOWN';
      const evidence = run.evidence || {};
      const reference = run.reference_strike !== null && run.reference_strike !== undefined
        ? strikeNum(run.reference_strike)
        : run.used_row ? '—' : 'no row used';
      const difference = run.gate && run.gate.diff !== null && run.gate.diff !== undefined ? signedLakh(run.gate.diff) : '—';
      const gateReason = run.gate && run.gate.reason ? `<small title="${attribute(run.gate.reason)}">${escapeHtml(truncate(run.gate.reason, 46))}</small>` : '';
      const evidenceCell = evidence.observed_at
        ? `<span>${escapeHtml(evidence.observed_at)} IST</span><span class="p3-cell-sub">${escapeHtml(evidence.role_label || evidence.role || 'captured')}${evidence.source ? ` · ${provenanceChip(evidence.source)}` : ''}${evidence.late ? '<span class="p3-flag">late observation</span>' : ''}</span>`
        : '<span class="p3-unknown">no gate evidence</span>';
      return `<tr data-run-id="${attribute(run.id)}" class="${run.id === currentId ? 'is-current' : ''}" title="Open this frozen run snapshot">
        <td>${escapeHtml(dateTimeLabel(run.at))}<small>${escapeHtml(run.id)} · input ${escapeHtml(shortHash(run.input_hash))}</small></td>
        <td>r${escapeHtml(String(run.case_revision === undefined ? '—' : run.case_revision))}</td>
        <td>${escapeHtml((run.anchor && (run.anchor.short || run.anchor.label)) || '—')}${run.anchor && run.anchor.level !== null && run.anchor.level !== undefined ? `<small>anchor ${escapeHtml(num(run.anchor.level))}</small>` : ''}</td>
        <td>${escapeHtml((run.view && run.view.label) || (run.view && run.view.key) || '—')}${run.view && run.view.cutoff ? `<small>cutoff ${escapeHtml(run.view.cutoff)} IST</small>` : '<small>no cutoff</small>'}</td>
        <td>${gateHtml(gate)}${run.used_row === false ? '<small>no row used</small>' : ''}</td>
        <td>${escapeHtml(reference)}${gateReason}</td>
        <td>${escapeHtml(difference)}${run.gate && run.gate.threshold !== null && run.gate.threshold !== undefined ? `<small>threshold ${escapeHtml(lakh(run.gate.threshold))}</small>` : ''}</td>
        <td>${evidenceCell}</td>
        <td>${verdictChip(run.review_status || 'unreviewed')}${run.recorded_comparison ? `<small>${run.recorded_comparison.matches_recorded ? 'matches recorded' : 'differs from recorded'}</small>` : ''}</td>
        <td><button type="button" class="btn btn-sm" data-open-run="${attribute(run.id)}" title="Render this frozen run snapshot">Open</button></td>
      </tr>`;
    }).join(''));
  }

  function comparisonRunId() {
    if (state.currentRun && state.currentRun.id) return state.currentRun.id;
    const runs = Array.isArray(state.history) ? state.history : [];
    return runs.length ? runs[runs.length - 1].id : null;
  }

  function renderBaselineOptions() {
    const select = $('#p3BaselineSelect');
    if (!select) return;
    const runs = (Array.isArray(state.history) ? state.history : []).slice().reverse();
    const comparisonId = comparisonRunId();
    const candidates = runs.filter((run) => run.id !== comparisonId);
    if (!runs.length) {
      select.innerHTML = '<option value="">Run this case to enable comparison</option>';
      select.disabled = true;
      state.baselineId = null;
      setDisabled('#p3CompareRun', true);
      return;
    }
    if (!candidates.length) {
      select.innerHTML = '<option value="">Run this case at least twice</option>';
      select.disabled = true;
      state.baselineId = null;
      setDisabled('#p3CompareRun', true);
      return;
    }
    select.disabled = false;
    let chosen = candidates.find((run) => run.id === state.baselineId);
    if (!chosen) {
      const reviewedRunId = state.review && state.review.run_id;
      chosen = candidates.find((run) => run.id === reviewedRunId) || candidates[0];
    }
    state.baselineId = chosen.id;
    const reviewedRunId = state.review && state.review.run_id;
    select.innerHTML = candidates.map((run) => `<option value="${attribute(run.id)}" ${run.id === chosen.id ? 'selected' : ''}>${escapeHtml(dateTimeLabel(run.at))} · ${escapeHtml((run.anchor && (run.anchor.short || run.anchor.label)) || 'run')} · gate ${escapeHtml(run.status || '—')} · r${escapeHtml(String(run.case_revision === undefined ? '—' : run.case_revision))}${run.id === reviewedRunId ? ' · reviewed' : ''}</option>`).join('');
    select.value = chosen.id;
    setDisabled('#p3CompareRun', !comparisonId || comparisonId === chosen.id);
  }

  async function loadCompare() {
    const comparisonId = comparisonRunId();
    const baselineId = state.baselineId;
    if (!baselineId || !comparisonId) { show('Choose a baseline run and a comparison run.', 'warn'); return; }
    if (baselineId === comparisonId) { show('Choose two different runs to compare.', 'warn'); return; }
    try {
      const data = await api(`/api/phase3-lab/compare?baseline=${encodeURIComponent(baselineId)}&comparison=${encodeURIComponent(comparisonId)}`);
      state.compare = data;
      renderCompare();
      show('Runs compared on their stored gate inputs.', 'success');
    } catch (error) {
      show(error.message, 'error');
    }
  }

  function compareCard(title, bodyHtml) {
    return `<article class="lab-compare-card"><div class="lab-compare-card-head"><h4>${escapeHtml(title)}</h4></div><p>${bodyHtml}</p></article>`;
  }

  function strikesListHtml(values) {
    const list = Array.isArray(values) ? values : [];
    if (!list.length) return '—';
    return list.map((strike) => `<span class="p3-row-role">${escapeHtml(strikeNum(strike))}</span>`).join(' ');
  }

  function renderCompare() {
    const data = state.compare;
    const badge = $('#p3CompareBadge');
    if (!data) {
      setHidden('#p3ComparePanel', true);
      setText('#p3CompareSummary', '');
      setHtml('#p3CompareCards', '');
      setHtml('#p3CompareNotes', '');
      if (badge) { badge.textContent = 'No comparison'; badge.className = 'lab-chip'; }
      return;
    }
    setHidden('#p3ComparePanel', false);
    const baseline = data.baseline || {};
    const comparison = data.comparison || {};
    const result = data.result || {};
    const reference = data.reference || {};
    const candidateSets = data.candidate_sets || {};
    const reviews = data.reviews || {};
    const evidence = data.evidence || {};
    const settingsChanged = Array.isArray(data.settings_changed) ? data.settings_changed : [];
    setText('#p3CompareSummary', `Baseline ${shortHash(baseline.id)} (${dateTimeLabel(baseline.at)} · ${(baseline.anchor && baseline.anchor.short) || '—'} · gate ${result.baseline_gate || '—'}) → comparison ${shortHash(comparison.id)} (${dateTimeLabel(comparison.at)} · ${(comparison.anchor && comparison.anchor.short) || '—'} · gate ${result.comparison_gate || '—'}). ${data.same_case ? 'Same case' : 'Different cases'} · ${data.same_revision ? 'same revision' : 'different revision'} · ${data.same_inputs ? 'identical gate inputs' : 'gate inputs differ'}.`);
    if (badge) {
      badge.textContent = result.changed ? 'Gate result changed' : 'Gate result unchanged';
      badge.className = `lab-chip ${result.changed ? 'pending' : 'good'}`;
    }
    const cards = [];
    cards.push(compareCard('Gate result', `${gateHtml(result.baseline_gate)} → ${gateHtml(result.comparison_gate)}<span class="p3-cell-sub">${result.changed ? 'the gate result changed' : 'same gate result'}</span>`));
    cards.push(compareCard('Reference strike', `${reference.baseline !== null && reference.baseline !== undefined ? escapeHtml(strikeNum(reference.baseline)) : 'no row used'} → ${reference.comparison !== null && reference.comparison !== undefined ? escapeHtml(strikeNum(reference.comparison)) : 'no row used'}<span class="p3-cell-sub">${reference.changed ? 'reference changed' : 'reference unchanged'}</span>`));
    cards.push(compareCard('Anchor / view', `Anchor ${data.anchor_changed ? 'changed' : 'unchanged'} · view ${data.view_changed ? 'changed' : 'unchanged'}${settingsChanged.length ? '' : ' · settings unchanged'}`));
    cards.push(compareCard('Settings changed', settingsChanged.length
      ? settingsChanged.map((item) => `${escapeHtml(item.key)}: ${escapeHtml(formatCheckValue(item.before))} → ${escapeHtml(formatCheckValue(item.after))}`).join('<br>')
      : 'No settings changed between the runs.'));
    cards.push(compareCard('Candidate sets', `Baseline: ${strikesListHtml(candidateSets.baseline)}<br>Comparison: ${strikesListHtml(candidateSets.comparison)}<br><span class="p3-cell-sub">added ${strikesListHtml(candidateSets.added)} · removed ${strikesListHtml(candidateSets.removed)}</span>`));
    cards.push(compareCard('Evidence snapshots', `Baseline: ${escapeHtml(evidence.baseline || '—')}<br>Comparison: ${escapeHtml(evidence.comparison || '—')}`));
    cards.push(compareCard('Review status', `${verdictChip(reviews.baseline || 'unreviewed')} → ${verdictChip(reviews.comparison || 'unreviewed')}`));
    cards.push(compareCard('Input identity', `${data.same_inputs ? 'Identical input hash: the rerun must reproduce the same answer.' : 'Different input hash: the runs were built from different inputs.'}<span class="p3-cell-sub">baseline ${escapeHtml(shortHash(baseline.input_hash))} → comparison ${escapeHtml(shortHash(comparison.input_hash))}</span>`));
    setHtml('#p3CompareCards', cards.join(''));
    const notes = Array.isArray(data.notes) ? data.notes : [];
    setHtml('#p3CompareNotes', notes.length
      ? notes.map((note) => `<li>${escapeHtml(note)}</li>`).join('')
      : '<li>No differences were recorded between these runs.</li>');
  }

  // ── Practice-rule editor ──────────────────────────────────────────────

  function setEditorOpen(open) {
    setHidden('#p3EditorPanel', !open);
    const toggle = $('#p3EditToggle');
    if (toggle) {
      toggle.setAttribute('aria-expanded', String(Boolean(open)));
      toggle.textContent = open ? 'Close practice rule' : 'Edit practice rule';
    }
    if (open && !state.editorDirty) renderEditor();
  }

  function renderEditor() {
    const caseData = state.case || {};
    const editable = Boolean(caseData.editable && !caseData.frozen);
    const settings = caseData.settings || {};
    const frozenNote = $('#p3EditorFrozen');
    if (frozenNote) {
      frozenNote.hidden = editable;
      frozenNote.textContent = editable
        ? ''
        : `This ${String(caseData.kind || 'recorded')} case is frozen at revision r${caseData.revision || 1} and cannot be edited. Open the synthetic practice case to edit the ladder or settings; recorded cases remain frozen evidence.`;
    }
    const fieldValues = {
      '#p3Threshold': settings.oi_threshold !== undefined ? settings.oi_threshold : (state.thresholdDefaults.oi_threshold !== undefined ? state.thresholdDefaults.oi_threshold : 12),
      '#p3StrikeStep': settings.oi_strike_step !== undefined ? settings.oi_strike_step : 50,
      '#p3StrikeOffset': settings.oi_strike_offset !== undefined ? settings.oi_strike_offset : 0,
      '#p3PcrMin': settings.pcr_min_ce !== undefined ? settings.pcr_min_ce : 0,
    };
    Object.keys(fieldValues).forEach((selector) => {
      const node = $(selector);
      if (!node) return;
      node.value = String(fieldValues[selector]);
      node.disabled = !editable;
    });
    const requireNear = $('#p3RequireNear');
    if (requireNear) {
      requireNear.value = String(settings.oi_require_near !== false);
      requireNear.disabled = !editable;
    }
    setDisabled('#p3AddLadderRow', !editable);
    setDisabled('#p3SaveCase', !editable || state.loading);
    const observations = Array.isArray(caseData.observations) ? caseData.observations : [];
    const latest = observations.length ? observations[observations.length - 1] : null;
    renderLadderRows(latest && Array.isArray(latest.rows) ? latest.rows : [], editable);
    const hintNode = $('#p3EditHint');
    if (hintNode && !state.editorDirty) hintNode.textContent = editable
      ? `${kindLabel(caseData.kind)} case revision r${caseData.revision || 1} · saving creates a new revision; old runs keep their frozen snapshot.`
      : `Read-only: this recorded case is frozen at revision r${caseData.revision || 1}.`;
  }

  function renderLadderRows(rows, editable) {
    const tbody = $('#p3LadderRows');
    if (!tbody) return;
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="4" class="p3-empty">No ladder rows captured for this case.</td></tr>';
      return;
    }
    tbody.innerHTML = rows.map((row, index) => `<tr data-ladder-row>
      <td><input class="input" data-ladder="strike" inputmode="decimal" value="${row.strike === null || row.strike === undefined ? '' : attribute(Number(row.strike))}" aria-label="Ladder row ${index + 1} strike" ${editable ? '' : 'disabled'}></td>
      <td><input class="input" data-ladder="put" inputmode="decimal" value="${row.put_lakh === null || row.put_lakh === undefined ? '' : attribute(Number(row.put_lakh))}" aria-label="Ladder row ${index + 1} put OI in lakh" ${editable ? '' : 'disabled'}></td>
      <td><input class="input" data-ladder="call" inputmode="decimal" value="${row.call_lakh === null || row.call_lakh === undefined ? '' : attribute(Number(row.call_lakh))}" aria-label="Ladder row ${index + 1} call OI in lakh" ${editable ? '' : 'disabled'}></td>
      <td><button type="button" class="btn btn-sm" data-remove-ladder="${index}" aria-label="Remove ladder row ${index + 1}" ${editable ? '' : 'disabled'}>✕</button></td>
    </tr>`).join('');
  }

  function markEditorDirty() {
    state.editorDirty = true;
    setText('#p3EditHint', 'Unsaved edits · save as a new revision or close the editor.');
  }

  function collectLadder() {
    const rows = $$('#p3LadderRows [data-ladder-row]');
    const parsed = [];
    rows.forEach((row, index) => {
      const strikeRaw = (row.querySelector('[data-ladder="strike"]') || {}).value || '';
      const putRaw = (row.querySelector('[data-ladder="put"]') || {}).value || '';
      const callRaw = (row.querySelector('[data-ladder="call"]') || {}).value || '';
      const strikeText = strikeRaw.trim();
      const putText = putRaw.trim();
      const callText = callRaw.trim();
      if (!strikeText && !putText && !callText) return;
      const strike = Number(strikeText);
      if (!strikeText || !Number.isFinite(strike) || strike <= 0) throw new Error(`Ladder row ${index + 1}: enter a valid strike.`);
      const parseLeg = (text, label) => {
        if (text === '') return null;
        const value = Number(text);
        if (!Number.isFinite(value) || value < 0) throw new Error(`Ladder row ${index + 1}: ${label} OI must be zero or more, or empty for a missing leg.`);
        return value;
      };
      const put = parseLeg(putText, 'put');
      const call = parseLeg(callText, 'call');
      if (put === null && call === null) throw new Error(`Ladder row ${index + 1}: enter at least one OI leg.`);
      parsed.push({ strike, put_lakh: put, call_lakh: call });
    });
    return parsed;
  }

  function collectSettings() {
    const readNumber = (selector, label, options) => {
      const node = $(selector);
      const text = node ? String(node.value).trim() : '';
      const value = Number(text);
      if (text === '' || !Number.isFinite(value)) throw new Error(`${label} must be a number.`);
      if (options && options.integer && !Number.isInteger(value)) throw new Error(`${label} must be a whole number.`);
      if (options && options.minimum !== undefined && value < options.minimum) throw new Error(`${label} must be at least ${options.minimum}.`);
      if (options && options.maximum !== undefined && value > options.maximum) throw new Error(`${label} must be at most ${options.maximum}.`);
      if (options && options.absoluteMaximum !== undefined && Math.abs(value) > options.absoluteMaximum) throw new Error(`${label} must be within ±${options.absoluteMaximum}.`);
      return value;
    };
    return {
      oi_threshold: readNumber('#p3Threshold', 'OI threshold', { minimum: 0 }),
      oi_strike_step: readNumber('#p3StrikeStep', 'Strike step', { integer: true, minimum: 1, maximum: 500 }),
      oi_strike_offset: readNumber('#p3StrikeOffset', 'Strike offset', { integer: true, absoluteMaximum: 1000 }),
      oi_require_near: ($('#p3RequireNear') ? $('#p3RequireNear').value : 'true') === 'true',
      pcr_min_ce: readNumber('#p3PcrMin', 'CE PCR minimum', { minimum: 0 }),
    };
  }

  async function saveCase() {
    if (!state.case || !state.case.editable || state.case.frozen) {
      show('This case is frozen recorded evidence and cannot be edited.', 'warn');
      return;
    }
    let settings;
    let ladder;
    try {
      settings = collectSettings();
      ladder = collectLadder();
    } catch (error) {
      setText('#p3EditHint', error.message);
      show(error.message, 'error');
      return;
    }
    if (!ladder.length) {
      show('Enter at least one OI ladder row.', 'warn');
      setText('#p3EditHint', 'Enter at least one OI ladder row.');
      return;
    }
    setDisabled('#p3SaveCase', true);
    setText('#p3EditHint', 'Saving a new revision…');
    try {
      const result = await api('/api/phase3-lab/cases', 'POST', {
        case_id: state.selected,
        revision: Number(state.case.revision),
        settings,
        ladder,
      });
      state.editorDirty = false;
      show(`Saved case revision ${result.revision}.`, 'success');
      await loadCatalog(state.selected);
      setText('#p3EditHint', `Saved revision ${result.revision}. Runs from earlier revisions keep their frozen snapshots.`);
    } catch (error) {
      setText('#p3EditHint', error.message);
      show(error.message, 'error');
      if (error.status === 400 && /changed in another tab|out of date|reload/i.test(error.message)) {
        try { await loadCatalog(state.selected); } catch (_) { /* the toast already explains */ }
      }
    } finally {
      setDisabled('#p3SaveCase', !(state.case && state.case.editable && !state.case.frozen));
    }
  }

  // ── Run summary / status / run buttons ────────────────────────────────

  function setCaseStatusChip(text, tone) {
    const chip = $('#p3CaseStatus');
    if (!chip) return;
    chip.textContent = text;
    chip.className = `lab-chip ${tone || ''}`;
  }

  function renderRunSummary() {
    if (state.snapshot && state.currentRun) {
      const run = state.currentRun;
      setText('#p3RunSummary', `Frozen run ${escapeTextSafe(shortHash(run.id))} · ${dateTimeLabel(run.at)} · ${(run.anchor && run.anchor.label) || ''} · ${(run.view && run.view.label) || ''} · gate ${run.status || '—'}. Display-only snapshot from case revision r${run.case_revision || '—'}.`);
      setCaseStatusChip('Frozen run', 'pending');
      setHidden('#p3SnapshotBack', false);
      return;
    }
    setHidden('#p3SnapshotBack', true);
    const summary = state.summary || {};
    const phase3 = summary.phase3 || (state.case && state.case.phase3) || {};
    if (state.currentRun) {
      const run = state.currentRun;
      if (run.status === 'NOT_REACHED') {
        const reason = (state.summary && state.summary.phase3 && state.summary.phase3.reason) || 'Phase 2 did not trigger';
        setText('#p3RunSummary', `Phase 3 not reached — ${reason}. The recorded outcome is loaded so you can record your verdict below; there is no gate to rerun.`);
      } else {
        setText('#p3RunSummary', `Current rule loaded: gate ${run.status || '—'} · case revision r${run.case_revision || '—'} · ${(run.view && run.view.label) || ''}. Give your verdict below.`);
      }
    } else if (!state.case) {
      setText('#p3RunSummary', 'Choose a case to load its captured evidence.');
    } else if (phase3.reached === false) {
      setText('#p3RunSummary', `Phase 3 not reached — ${phase3.reason || 'Phase 2 did not trigger'}. There is no gate result to review for this setup.`);
    } else {
      const focusReason = (state.case.focus && state.case.focus.reason) || 'selected candle';
      setText('#p3RunSummary', `${kindLabel(summary.kind)} case r${summary.revision || 1} · ${summary.session || '—'} · ${summary.side || ''} · focus ${focusReason}. The recorded gate result is pinned above.`);
    }
    setCaseStatusChip(phase3StatusLabel(summary), phase3StatusTone(summary));
  }

  // Used by the run-summary text only; API ids are hex but keep it defensive.
  function escapeTextSafe(value) {
    return String(value === null || value === undefined ? '' : value);
  }

  // ── Frozen run snapshots ──────────────────────────────────────────────

  function snapshotPosition(detail, caseSnapshot) {
    const bars = Array.isArray(caseSnapshot.bars) ? caseSnapshot.bars : [];
    if (!bars.length) return 0;
    const cutoff = (detail.view && detail.view.cutoff) || (detail.evidence && detail.evidence.cutoff) || '';
    if (cutoff) {
      const exact = bars.findIndex((bar) => barCloseClock(bar.clock) === String(cutoff));
      if (exact >= 0) return exact;
      const before = bars.reduce((found, bar, index) => (String(bar.clock || '') < String(cutoff) ? index : found), -1);
      if (before >= 0) return before;
    }
    const observedAt = detail.evidence && detail.evidence.observed_at;
    if (observedAt) {
      const before = bars.reduce((found, bar, index) => (String(bar.clock || '') < String(observedAt) ? index : found), -1);
      if (before >= 0) return before;
    }
    const focus = Number((caseSnapshot.focus || {}).bar_index);
    if (Number.isInteger(focus)) return clamp(focus, 0, bars.length - 1);
    return clamp(bars.length - 1, 0, bars.length - 1);
  }

  async function openRun(runId) {
    if (!runId) return;
    stopPlay();
    try {
      setText('#p3RunSummary', 'Loading the frozen run snapshot…');
      const response = await api(`/api/phase3-lab/runs/${encodeURIComponent(runId)}`);
      const detail = response.detail;
      const caseSnapshot = response.case || (detail && detail.case_snapshot);
      if (!detail || !caseSnapshot) throw new Error('The run snapshot is incomplete.');
      state.snapshot = { detail, case: caseSnapshot };
      state.currentRun = detail;
      state.runReview = response.review || null;
      resetPromptPanel();
      state.position = snapshotPosition(detail, caseSnapshot);
      setHidden('#p3SnapshotBack', false);
      renderCasePickerSummary();
      renderRecordedStrip();
      renderQuickFacts();
      renderDialogue();
      renderTimeline();
      renderIndexChart();
      renderControls();
      renderReview();
      renderRunSummary();
      renderHistory();
      renderBaselineOptions();
      renderCompare();
      show(`Opened frozen run ${shortHash(detail.id)} from case revision r${detail.case_revision}.`, 'success');
      const playback = $('.lab-playback');
      if (playback) playback.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (error) {
      setText('#p3RunSummary', error.message);
      show(error.message, 'error');
    }
  }

  async function exitSnapshot() {
    state.snapshot = null;
    state.currentRun = null;
    state.runReview = null;
    setHidden('#p3SnapshotBack', true);
    try {
      await loadCase(state.selected);
      show('Returned to the current case revision.', 'success');
    } catch (error) {
      show(error.message, 'error');
    }
  }

  // ── Init / refresh ────────────────────────────────────────────────────

  function showLoadingState() {
    setText('#p3RunSummary', 'Loading the Phase 3 Lab catalog…');
    setText('#p3CaseStatus', 'Loading…');
    setHtml('#p3CaseOptions', '<div class="lab-case-empty">Loading cases…</div>');
    setHtml('#p3ChartLegend', '');
    setHtml('#p3HistoryRows', '<tr><td colspan="10" class="p3-empty">Loading run history…</td></tr>');
    setText('#p3Position', '—');
    setText('#p3RecordedSource', 'Loading the captured result…');
    setDisabled('#p3SaveReview', true);
    setDisabled('#p3Verdict', true);
    setDisabled('#p3SaveCase', true);
  }

  function bind() {
    const editToggle = $('#p3EditToggle');
    if (editToggle) editToggle.addEventListener('click', () => setEditorOpen($('#p3EditorPanel').hidden));
    const editorClose = $('#p3EditorClose');
    if (editorClose) editorClose.addEventListener('click', () => setEditorOpen(false));
    const explainToggle = $('#p3ExplainToggle');
    const explainPanel = $('#p3ExplainPanel');
    if (explainToggle && explainPanel) {
      explainToggle.addEventListener('click', () => {
        explainPanel.open = !explainPanel.open;
        explainToggle.setAttribute('aria-expanded', String(explainPanel.open));
      });
      explainPanel.addEventListener('toggle', () => explainToggle.setAttribute('aria-expanded', String(explainPanel.open)));
    }
    const engineRefresh = $('#p3EngineRefresh');
    if (engineRefresh) engineRefresh.addEventListener('click', refreshEngine);

    const search = $('#p3CaseSearch');
    if (search) search.addEventListener('input', renderCaseOptions);
    const options = $('#p3CaseOptions');
    if (options) options.addEventListener('click', (event) => {
      const choice = event.target.closest('[data-case-choice]');
      if (choice) chooseCase(choice.dataset.caseChoice);
    });
    const picker = $('#p3CasePicker');
    if (picker) {
      picker.addEventListener('toggle', () => {
        if (picker.open) { renderCaseOptions(); if (search) search.focus(); }
      });
      picker.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          picker.open = false;
          const summary = picker.querySelector('summary');
          if (summary) summary.focus();
          return;
        }
        if (!['ArrowDown', 'ArrowUp'].includes(event.key) || event.target === search) return;
        if (!picker.open) { if (event.key === 'ArrowDown') { event.preventDefault(); picker.open = true; } return; }
        const entries = Array.from(options ? options.querySelectorAll('[data-case-choice]') : []);
        const index = entries.indexOf(document.activeElement);
        const next = entries[index + (event.key === 'ArrowDown' ? 1 : -1)] || (event.key === 'ArrowDown' ? entries[0] : entries[entries.length - 1]);
        if (next) { event.preventDefault(); next.focus(); }
      });
      document.addEventListener('click', (event) => {
        if (picker.open && !picker.contains(event.target)) picker.open = false;
      });
    }

    const timeline = $('#p3CaseTimeline');
    if (timeline) timeline.addEventListener('click', (event) => {
      const button = event.target.closest('[data-candle-index]');
      if (button) { stopPlay(); seek(Number(button.dataset.candleIndex)); }
    });

    const prev = $('#p3Prev');
    if (prev) prev.addEventListener('click', () => { stopPlay(); seek(state.position - 1); });
    const next = $('#p3Next');
    if (next) next.addEventListener('click', () => { stopPlay(); seek(state.position + 1); });
    const play = $('#p3Play');
    if (play) play.addEventListener('click', togglePlay);
    const scrub = $('#p3Scrub');
    if (scrub) scrub.addEventListener('input', () => { stopPlay(); seek(Number(scrub.value)); });

    const verdict = $('#p3Verdict');
    if (verdict) verdict.addEventListener('change', updateReviewAvailability);
    const reviewNotes = $('#p3ReviewNotes');
    if (reviewNotes) reviewNotes.addEventListener('input', updateReviewAvailability);
    const saveReviewButton = $('#p3SaveReview');
    if (saveReviewButton) saveReviewButton.addEventListener('click', saveReview);
    const promptPreview = $('#p3PromptPreview');
    if (promptPreview) promptPreview.addEventListener('click', previewPrompt);
    const promptCopy = $('#p3PromptCopy');
    if (promptCopy) promptCopy.addEventListener('click', copyPrompt);
    const promptClose = $('#p3PromptClose');
    if (promptClose) promptClose.addEventListener('click', () => setHidden('#p3PromptPanel', true));

    const snapshotBack = $('#p3SnapshotBack');
    if (snapshotBack) snapshotBack.addEventListener('click', exitSnapshot);

    const historyRows = $('#p3HistoryRows');
    if (historyRows) historyRows.addEventListener('click', (event) => {
      const button = event.target.closest('[data-open-run]');
      if (button) { openRun(button.dataset.openRun); return; }
      const row = event.target.closest('[data-run-id]');
      if (row) openRun(row.dataset.runId);
    });

    const baseline = $('#p3BaselineSelect');
    if (baseline) baseline.addEventListener('change', () => {
      state.baselineId = baseline.value || null;
      setDisabled('#p3CompareRun', !state.baselineId || state.baselineId === comparisonRunId());
    });
    const compareButton = $('#p3CompareRun');
    if (compareButton) compareButton.addEventListener('click', loadCompare);
    const compareClose = $('#p3CompareClose');
    if (compareClose) compareClose.addEventListener('click', () => { state.compare = null; renderCompare(); });

    const addLadderRow = $('#p3AddLadderRow');
    if (addLadderRow) addLadderRow.addEventListener('click', () => {
      if (!state.case || !state.case.editable) return;
      const tbody = $('#p3LadderRows');
      if (!tbody) return;
      const rows = $$('#p3LadderRows [data-ladder-row]');
      const lastInput = rows.length ? rows[rows.length - 1].querySelector('[data-ladder="strike"]') : null;
      const step = Number(($('#p3StrikeStep') || {}).value) || 50;
      const lastStrike = lastInput ? Number(lastInput.value) : NaN;
      const suggested = Number.isFinite(lastStrike) ? lastStrike + step : '';
      if (tbody.querySelector('.p3-empty')) tbody.innerHTML = '';
      const row = document.createElement('tr');
      row.setAttribute('data-ladder-row', '');
      row.innerHTML = `<td><input class="input" data-ladder="strike" inputmode="decimal" value="${suggested === '' ? '' : attribute(suggested)}" aria-label="New ladder strike"></td>
        <td><input class="input" data-ladder="put" inputmode="decimal" value="" aria-label="New ladder put OI in lakh"></td>
        <td><input class="input" data-ladder="call" inputmode="decimal" value="" aria-label="New ladder call OI in lakh"></td>
        <td><button type="button" class="btn btn-sm" data-remove-ladder="" aria-label="Remove ladder row">✕</button></td>`;
      tbody.appendChild(row);
      markEditorDirty();
      const strikeInput = row.querySelector('[data-ladder="strike"]');
      if (strikeInput) strikeInput.focus();
      renumberLadderRows();
    });
    const ladderRows = $('#p3LadderRows');
    if (ladderRows) ladderRows.addEventListener('click', (event) => {
      const button = event.target.closest('[data-remove-ladder]');
      if (!button || !state.case || !state.case.editable) return;
      const rows = $$('#p3LadderRows [data-ladder-row]');
      if (rows.length <= 1) { show('The ladder needs at least one row.', 'warn'); return; }
      const row = button.closest('[data-ladder-row]');
      if (row) row.remove();
      markEditorDirty();
      renumberLadderRows();
    });
    const saveCaseButton = $('#p3SaveCase');
    if (saveCaseButton) saveCaseButton.addEventListener('click', saveCase);

    const editor = $('#p3EditorPanel');
    if (editor) {
      editor.addEventListener('input', markEditorDirty);
      editor.addEventListener('change', markEditorDirty);
    }

    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      if (editor && !editor.hidden) { setEditorOpen(false); return; }
      const pickerNode = $('#p3CasePicker');
      if (pickerNode && pickerNode.open) pickerNode.open = false;
    });
    window.addEventListener('hashchange', () => { if (!root.getClientRects().length) stopPlay(); });
  }

  function renumberLadderRows() {
    $$('#p3LadderRows [data-ladder-row]').forEach((row, index) => {
      row.querySelectorAll('[data-ladder]').forEach((input) => {
        input.setAttribute('aria-label', `Ladder row ${index + 1} ${input.dataset.ladder}`);
      });
      const remove = row.querySelector('[data-remove-ladder]');
      if (remove) {
        remove.dataset.removeLadder = String(index);
        remove.setAttribute('aria-label', `Remove ladder row ${index + 1}`);
      }
    });
  }

  async function init() {
    if (state.initialized) return;
    state.initialized = true;
    bind();
    showLoadingState();
    try {
      await loadCatalog();
    } catch (error) {
      show(error.message, 'error');
      setText('#p3RunSummary', `Could not load the Phase 3 Lab: ${error.message}`);
      setText('#p3CaseSelectedTitle', 'Could not load cases');
      setHtml('#p3CaseOptions', `<div class="lab-case-empty">${escapeHtml(error.message)}</div>`);
    }
  }

  async function refresh() {
    if (!state.initialized) { await init(); return; }
    stopPlay();
    if (state.editorDirty) {
      show('Unsaved practice-rule edits were kept. Save them or close the editor before refreshing.', 'warn');
      return;
    }
    try {
      await loadCatalog(state.selected);
    } catch (error) {
      show(error.message, 'error');
    }
  }

  window.Phase3Lab = { init, refresh };
}());
