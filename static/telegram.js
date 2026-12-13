/* Dedicated Telegram alerts settings page (preview + notification rules). */
(function () {
  'use strict';

  const state = {
    config: null,
    style: 'c1',
    scenario: 'pe_block_curated',
    messageType: 'trigger',
    earlyScenario: 'pe_armed_improving',
    dirty: false,
    loading: false,
    initialized: false,
    pollTimer: null,
    busy: false,
  };

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  function toast(message, type = 'info', timeout = 5200) {
    if (typeof window.DeskToast === 'function') {
      window.DeskToast(message, type, timeout);
      return;
    }
    const host = $('#tgStatusMessage');
    if (host) host.textContent = String(message || '');
  }

  async function api(url, { method = 'GET', body } = {}) {
    const options = { method, cache: 'no-store', headers: {} };
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    const response = await fetch(url, options);
    let data = null;
    try { data = await response.json(); } catch (_) { /* non-JSON error */ }
    if (!response.ok || (data && data.ok === false)) {
      const error = new Error(
        (data && (data.error || data.message)) || `Request failed (${response.status})`
      );
      error.data = data;
      throw error;
    }
    return data || {};
  }

  function fmtTime(value) {
    if (!value) return '—';
    try {
      return new Date(value).toLocaleTimeString('en-GB', {
        hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Kolkata',
      });
    } catch (_) {
      return String(value).slice(11, 16) || '—';
    }
  }

  function fmtUntil(value) {
    if (!value) return '';
    try {
      return new Date(value).toLocaleString('en-GB', {
        day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit',
        timeZone: 'Asia/Kolkata',
      });
    } catch (_) {
      return String(value);
    }
  }

  function statusParts(payload) {
    const status = payload.status || {};
    return {
      telegram: payload.telegram || {},
      scheduler: status.scheduler || payload.scheduler || {},
      notifier: status.notifier || payload.notifier || {},
    };
  }

  function checkedValues(name) {
    return $$(`input[name="${name}"]:checked`).map((input) => input.value);
  }

  function setChecked(name, values) {
    const wanted = new Set(values || []);
    $$(`input[name="${name}"]`).forEach((input) => {
      input.checked = wanted.has(input.value);
    });
  }

  function currentStyle() {
    const value = $('#tgStyle')?.value || state.style || 'c1';
    return ['c1', 'c2', 'c3'].includes(value) ? value : 'c1';
  }

  function currentScenario() {
    return state.scenario || 'pe_block_curated';
  }

  function currentEarlyScenario() {
    return state.earlyScenario || 'pe_armed_improving';
  }

  function markDirty() {
    state.dirty = true;
    const hint = $('#tgDirtyState');
    if (hint) {
      hint.textContent = 'Unsaved changes';
      hint.classList.add('dirty');
    }
  }

  function clearDirty() {
    state.dirty = false;
    const hint = $('#tgDirtyState');
    if (hint) {
      hint.textContent = 'All changes saved';
      hint.classList.remove('dirty');
    }
  }

  function renderStatus(payload) {
    const { telegram, scheduler, notifier } = statusParts(payload);
    const configured = Boolean(telegram.configured);
    const paused = Boolean(notifier.paused);

    const bot = $('#tgBotState');
    if (bot) {
      bot.textContent = configured ? 'Configured' : 'Missing keys';
      bot.className = configured ? 'pos' : 'neg';
    }
    const header = $('#tgHeaderState');
    if (header) {
      header.className = `soft-pill ${configured ? 'pos' : 'warn'}`;
      header.textContent = configured ? 'Configured' : 'Add Telegram keys to .env';
    }
    const schedulerEl = $('#tgSchedulerState');
    if (schedulerEl) {
      schedulerEl.textContent = paused
        ? 'Paused'
        : (scheduler.running ? 'Running' : 'Stopped');
      schedulerEl.className = paused ? 'warn' : (scheduler.running ? 'pos' : 'neg');
    }
    const marketEl = $('#tgMarketState');
    if (marketEl) {
      marketEl.textContent = scheduler.market_open ? 'Open' : 'Closed';
      marketEl.className = scheduler.market_open ? 'pos' : 'muted';
    }
    const checkEl = $('#tgLastCheck');
    if (checkEl) checkEl.textContent = fmtTime(notifier.last_check);
    const sentEl = $('#tgLastSend');
    if (sentEl) sentEl.textContent = fmtTime(notifier.last_sent);
    const nextEl = $('#tgNextCheck');
    if (nextEl) nextEl.textContent = fmtTime(scheduler.next_due);

    const message = $('#tgStatusMessage');
    if (message) {
      if (!configured) {
        message.textContent = 'Add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to .env, then restart the app.';
      } else if (paused) {
        message.textContent = `Notifications paused until ${fmtUntil(notifier.paused_until)}.`;
      } else if (scheduler.running) {
        const skipped = scheduler.last_result?.skipped;
        if (skipped && !['not_due', 'busy'].includes(skipped)) {
          message.textContent = `Scheduler idle: ${String(skipped).replace(/_/g, ' ')}.`;
        } else {
          message.textContent = `Scheduler running · checks every ${notifier.interval_minutes || 1} min during ${notifier.window?.start || '09:20'}–${notifier.window?.end || '15:05'} IST.`;
        }
      } else {
        message.textContent = 'Scheduler is not running in this process. Use “Check now” or start app.py.';
      }
    }
    const pauseBtn = $('#tgPauseBtn');
    const resumeBtn = $('#tgResumeBtn');
    if (pauseBtn) pauseBtn.disabled = paused;
    if (resumeBtn) resumeBtn.disabled = !paused;
  }

  function renderPreview() {
    const host = $('#tgPreview');
    if (!host || !state.config) return;
    const isEarly = state.messageType === 'early';
    const styleTabs = $('#tgStyleTabs');
    const scenarioTabs = $('#tgScenarioTabs');
    const earlyTabs = $('#tgEarlyScenarioTabs');
    if (styleTabs) styleTabs.hidden = isEarly;
    if (scenarioTabs) scenarioTabs.hidden = isEarly;
    if (earlyTabs) earlyTabs.hidden = !isEarly;
    $$('[data-tg-type]').forEach((button) => {
      button.classList.toggle('active', button.dataset.tgType === state.messageType);
    });

    let message = null;
    let style = currentStyle();
    let scenario = currentScenario();
    if (isEarly) {
      scenario = currentEarlyScenario();
      const messages = state.config.early_previews || [];
      message = messages.find((item) => item.scenario === scenario) || messages[0];
    } else {
      const messages = state.config.previews || [];
      message = messages.find(
        (item) => item.style === style && item.scenario === scenario
      ) || messages.find((item) => item.scenario === scenario) || messages[0];
    }
    if (!message) {
      host.innerHTML = '<span class="muted">No preview available.</span>';
      return;
    }
    host.innerHTML = message.html;
    const label = $('#tgPreviewLabel');
    if (label) label.textContent = message.label || '';
    const note = $('#tgPreviewNote');
    if (note) {
      // The buffer note only makes sense when the ticket carries a contract
      // block; ARMED/TRIGGER previews without an option plan keep it hidden.
      const hasPlan = /NIFTY\s+\d{2}\s+[A-Z]{3}\s+\d+\s+(CALL|PUT)/.test(
        message.html || ''
      );
      note.hidden = !hasPlan;
    }
    const time = $('#tgPreviewTime');
    if (time) time.textContent = isEarly ? '14:20' : '14:25';
    $$('[data-tg-style]').forEach((button) => {
      button.classList.toggle('active', button.dataset.tgStyle === style);
    });
    $$('[data-tg-scenario]').forEach((button) => {
      button.classList.toggle('active', button.dataset.tgScenario === scenario);
    });
    $$('[data-tg-early-scenario]').forEach((button) => {
      button.classList.toggle(
        'active',
        button.dataset.tgEarlyScenario === scenario
      );
    });
  }

  function reasonLabel(reason) {
    const labels = {
      side_filter: 'side filter',
      gate_filter: 'gate filter',
      track_filter: 'track filter',
      duplicate_prefer_curated: 'duplicate · prefer Curated',
      duplicate_prefer_auto: 'duplicate · prefer Auto',
      daily_cap: 'daily cap',
      cooldown: 'cooldown',
      seeded: 'first-run seed',
      stale: 'stale',
      far_from_trigger: 'price far from trigger',
      invalidated: 'setup invalidated',
      triggered: 'trigger already fired',
      trigger_priority: 'trigger took priority',
      already_announced: 'already announced',
      plan_missing: 'option plan missing',
      gate_unknown: 'OI gate unknown',
      stale_snapshot: 'option quotes stale',
      spot_not_genuine: 'spot unavailable',
      no_eligible_contract: 'no eligible contract',
    };
    return labels[reason] || String(reason || '').replace(/_/g, ' ');
  }

  function statusLabel(status) {
    return {
      sent: 'Sent',
      suppressed: 'Suppressed',
      seeded: 'Seeded',
      stale: 'Stale',
      seen: 'Seen',
    }[status] || status || '—';
  }

  function kindLabel(kind) {
    return {
      early: 'Early',
      armed_pass: 'ARMED PASS',
      reclaim: 'Reclaim',
      trigger: 'Trigger',
      lab_armed: 'Test ARMED',
      lab_trigger: 'Test TRIGGER',
    }[kind] || 'Trigger';
  }

  function renderActivity(notifier) {
    const today = notifier.today || {};
    const budget = notifier.budget || {};
    const counts = $('#tgCounts');
    if (counts) {
      const cards = [
        ['Entries', today.total || 0],
        ['Sent', today.sent || 0],
        ['Trigger', today.trigger_sent || 0],
        ['Early', today.early_sent || 0],
        ['ARMED PASS', today.armed_pass_sent || 0],
        ['Reclaim', today.reclaim_sent || 0],
        ['Suppressed', today.suppressed_total || 0],
        ['Trigger cap', `${budget.used || 0}/${budget.max || '∞'}`],
      ];
      counts.innerHTML = cards.map(([label, value]) => {
        const card = document.createElement('div');
        card.className = 'tg-count';
        const name = document.createElement('span');
        name.textContent = label;
        const number = document.createElement('b');
        number.textContent = String(value);
        card.append(name, number);
        return card.outerHTML;
      }).join('');
    }

    const body = $('#tgActivityBody');
    if (!body) return;
    body.innerHTML = '';
    const events = Array.isArray(notifier.events) ? notifier.events : [];
    if (!events.length) {
      const row = document.createElement('tr');
      const cell = document.createElement('td');
      cell.colSpan = 7;
      cell.className = 'muted';
      cell.textContent = 'No activity yet today.';
      row.appendChild(cell);
      body.appendChild(row);
      return;
    }
    events.forEach((event) => {
      const row = document.createElement('tr');
      const cells = [
        event.time || fmtTime(event.at),
        kindLabel(event.kind),
        event.side || '—',
        event.variant ? event.variant.charAt(0).toUpperCase() + event.variant.slice(1) : '—',
        (event.gate || '—').toUpperCase(),
        statusLabel(event.status),
        event.status === 'suppressed' ? reasonLabel(event.reason) : '',
      ];
      cells.forEach((text, index) => {
        const cell = document.createElement('td');
        cell.textContent = text || '—';
        if (index === 6) cell.className = 'tg-reason';
        row.appendChild(cell);
      });
      body.appendChild(row);
    });
  }

  function renderDryRun(result) {
    const host = $('#tgDryRunResult');
    if (!host) return;
    const would = Array.isArray(result.would_send) ? result.would_send : [];
    const suppressed = Array.isArray(result.suppressed_events) ? result.suppressed_events : [];
    const parts = [];
    if (would.length) {
      parts.push('<h4 class="pos">Would send</h4><ul>');
      would.forEach((item) => {
        const suffix = item.kind === 'armed_pass'
          ? (item.update ? ' · PASS update' : ' · OI PASS + option plan')
          : '';
        parts.push(`<li>${kindLabel(item.kind)} · ${escapeText(item.time || '')} ${escapeText(item.side || '')} · ${escapeText(item.variant || '')} · ${escapeText(item.gate || '')}${suffix}</li>`);
      });
      parts.push('</ul>');
    }
    if (suppressed.length) {
      parts.push('<h4 class="warn">Suppressed</h4><ul>');
      suppressed.forEach((item) => {
        parts.push(`<li>${kindLabel(item.kind)} · ${escapeText(item.time || '')} ${escapeText(item.side || '')} · ${escapeText(item.variant || '')} · ${escapeText(reasonLabel(item.reason))}</li>`);
      });
      parts.push('</ul>');
    }
    if (!parts.length) {
      parts.push('<span class="muted">No new triggers in the latest snapshot.</span>');
    }
    host.innerHTML = parts.join('');
    host.hidden = false;
  }

  function escapeText(value) {
    const node = document.createElement('span');
    node.textContent = String(value || '');
    return node.innerHTML;
  }

  function renderLabRecent(rows) {
    const host = $('#tgLabRecent');
    if (!host) return;
    const tests = (Array.isArray(rows) ? rows : []).filter((item) => ['lab_armed', 'lab_trigger'].includes(item.kind)).slice(0, 4);
    host.innerHTML = tests.length ? tests.map((item) => `<div>${escapeText(fmtTime(item.at))} IST · TEST ${escapeText(item.kind.slice(4).toUpperCase())} · ${item.ok ? `delivered #${escapeText(item.message_id)}` : `failed: ${escapeText(item.error || 'unknown error')}`}</div>`).join('') : 'No replay test deliveries yet.';
  }

  function syncDeskTracks(config) {
    const tracks = (config.tracks || [])
      .filter((item) => item.enabled)
      .map((item) => item.id);
    if (!tracks.length) return;
    const previous = (window.__BOOT__?.settings?.nifty_level_tracks || [])
      .slice()
      .sort()
      .join(',');
    const next = tracks.slice().sort().join(',');
    if (window.__BOOT__ && window.__BOOT__.settings) {
      window.__BOOT__.settings.nifty_level_tracks = tracks;
    }
    if (window.NiftyDesk && Array.isArray(window.NiftyDesk.tracks)) {
      window.NiftyDesk.tracks = tracks;
      if (typeof window.NiftyDesk.syncTrackControls === 'function') {
        window.NiftyDesk.syncTrackControls();
      }
      // Shared track setting: if the change affects the desk, re-evaluate it
      // so its phase panels match the next visit.
      if (
        previous !== next &&
        window.NiftyDesk.initialized &&
        typeof window.NiftyDesk.loadLive === 'function'
      ) {
        window.NiftyDesk.loadLive({});
      }
    }
  }

  function applyConfig(config) {
    if (!config) return;
    state.config = config;
    syncDeskTracks(config);
    const settings = config.settings || {};
    setChecked('tgTrack', (config.tracks || []).filter((item) => item.enabled).map((item) => item.id));
    setChecked('tgSide', settings.nifty_notify_sides || ['ce', 'pe']);
    setChecked('tgGate', settings.nifty_notify_gate_outcomes || ['pass', 'block', 'unknown']);
    if ($('#tgDuplicateMode')) $('#tgDuplicateMode').value = settings.nifty_notify_duplicate_mode || 'prefer_curated';
    if ($('#tgInterval')) $('#tgInterval').value = String(settings.nifty_notify_interval_minutes || 1);
    if ($('#tgWindowStart')) $('#tgWindowStart').value = settings.nifty_notify_window_start || '09:20';
    if ($('#tgWindowEnd')) $('#tgWindowEnd').value = settings.nifty_notify_window_end || '15:05';
    if ($('#tgMaxPerDay')) $('#tgMaxPerDay').value = settings.nifty_notify_max_per_day ?? 0;
    if ($('#tgCooldown')) $('#tgCooldown').value = settings.nifty_notify_cooldown_minutes ?? 0;
    if ($('#tgEnabled')) $('#tgEnabled').checked = Boolean(settings.nifty_telegram_enabled);
    if ($('#tgFooter')) $('#tgFooter').checked = Boolean(settings.nifty_notify_include_footer);
    if ($('#tgEarly')) $('#tgEarly').checked = Boolean(settings.nifty_notify_early_enabled);
    if ($('#tgLive')) $('#tgLive').checked = Boolean(settings.nifty_notify_live_enabled);
    if ($('#tgReclaim')) $('#tgReclaim').checked = Boolean(settings.nifty_notify_reclaim_enabled);
    if ($('#tgLabArmed')) $('#tgLabArmed').checked = Boolean(settings.nifty_lab_armed_test_enabled);
    if ($('#tgLabTrigger')) $('#tgLabTrigger').checked = Boolean(settings.nifty_lab_trigger_test_enabled);
    if ($('#tgStyle')) $('#tgStyle').value = settings.nifty_notify_style || 'c1';
    state.style = currentStyle();
    if (!state.scenario && config.options?.scenarios?.length) {
      state.scenario = config.options.scenarios[0].id;
    }
    if (!state.earlyScenario && config.options?.early_scenarios?.length) {
      state.earlyScenario = config.options.early_scenarios[0].id;
    }
    renderStatus(config);
    renderActivity(config.status?.notifier || config.notifier || {});
    renderLabRecent(config.recent);
    renderPreview();
    clearDirty();
  }

  function collectPatch() {
    return {
      nifty_level_tracks: checkedValues('tgTrack'),
      nifty_notify_sides: checkedValues('tgSide'),
      nifty_notify_gate_outcomes: checkedValues('tgGate'),
      nifty_notify_duplicate_mode: $('#tgDuplicateMode')?.value || 'prefer_curated',
      nifty_notify_interval_minutes: Number($('#tgInterval')?.value) || 1,
      nifty_notify_window_start: $('#tgWindowStart')?.value || '09:20',
      nifty_notify_window_end: $('#tgWindowEnd')?.value || '15:05',
      nifty_notify_max_per_day: Number($('#tgMaxPerDay')?.value) || 0,
      nifty_notify_cooldown_minutes: Number($('#tgCooldown')?.value) || 0,
      nifty_telegram_enabled: Boolean($('#tgEnabled')?.checked),
      nifty_notify_include_footer: Boolean($('#tgFooter')?.checked),
      nifty_notify_early_enabled: Boolean($('#tgEarly')?.checked),
      nifty_notify_live_enabled: Boolean($('#tgLive')?.checked),
      nifty_notify_reclaim_enabled: Boolean($('#tgReclaim')?.checked),
      nifty_lab_armed_test_enabled: Boolean($('#tgLabArmed')?.checked),
      nifty_lab_trigger_test_enabled: Boolean($('#tgLabTrigger')?.checked),
      nifty_notify_style: currentStyle(),
    };
  }

  function validateLocally(patch) {
    if (!patch.nifty_level_tracks.length) return 'Choose at least one Phase-1 track.';
    if (!patch.nifty_notify_sides.length) return 'Choose at least one signal side.';
    if (!patch.nifty_notify_gate_outcomes.length) return 'Choose at least one gate outcome.';
    return '';
  }

  async function loadConfig() {
    if (state.loading) return;
    state.loading = true;
    const saveButton = $('#tgSaveBtn');
    if (saveButton) saveButton.disabled = true;
    try {
      const config = await api('/api/telegram/config');
      applyConfig(config);
      const status = $('#tgStatusMessage');
      if (status && !config.telegram?.configured) {
        status.textContent = 'Add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to .env, then restart the app.';
      }
    } catch (error) {
      toast(`Telegram settings: ${error.message}`, 'error', 8000);
      const status = $('#tgStatusMessage');
      if (status) status.textContent = error.message;
    } finally {
      state.loading = false;
      if (saveButton) saveButton.disabled = false;
    }
  }

  async function refreshStatus() {
    try {
      const payload = await api('/api/telegram/status');
      const { notifier } = statusParts(payload);
      renderStatus(payload);
      renderActivity(notifier);
      renderLabRecent(payload.log);
    } catch (_) {
      /* status polling is best effort */
    }
  }

  async function save() {
    if (state.busy) return;
    const patch = collectPatch();
    const error = validateLocally(patch);
    if (error) {
      toast(error, 'warn', 6000);
      return;
    }
    state.busy = true;
    const button = $('#tgSaveBtn');
    if (button) { button.disabled = true; button.textContent = 'Saving…'; }
    try {
      const data = await api('/api/telegram/config', { method: 'POST', body: patch });
      applyConfig(data.config || await api('/api/telegram/config'));
      toast('Notification settings saved.', 'success');
    } catch (err) {
      toast(`Save failed: ${err.message}`, 'error', 8000);
    } finally {
      state.busy = false;
      if (button) { button.disabled = false; button.textContent = 'Save changes'; }
    }
  }

  async function refreshPreviewFromServer() {
    if (!state.config) return;
    const footer = $('#tgFooter')?.checked ? '1' : '0';
    try {
      if (state.messageType === 'early') {
        const data = await api(`/api/telegram/preview?kind=early&footer=${footer}`);
        const messages = Array.isArray(data.messages) ? data.messages : [];
        if (messages.length) {
          state.config.early_previews = messages;
          renderPreview();
        }
        return;
      }
      const style = currentStyle();
      const data = await api(
        `/api/telegram/preview?style=${encodeURIComponent(style)}&footer=${footer}`
      );
      const messages = Array.isArray(data.messages) ? data.messages : [];
      if (messages.length) {
        state.config.previews = (state.config.previews || [])
          .filter((item) => item.style !== style)
          .concat(messages);
        renderPreview();
      }
    } catch (_) { /* preview is best effort */ }
  }

  async function sendTest() {
    const button = $('#tgTestBtn');
    if (button) button.disabled = true;
    try {
      await api('/api/telegram/test', { method: 'POST', body: {} });
      toast('Connection test sent to Telegram.', 'success');
      await refreshStatus();
    } catch (err) {
      toast(`Telegram test failed: ${err.message}`, 'error', 9000);
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function sendSample() {
    const button = $('#tgPreviewSampleBtn');
    const top = $('#tgSampleBtn');
    if (button) button.disabled = true;
    if (top) top.disabled = true;
    try {
      await api('/api/telegram/sample', {
        method: 'POST',
        body: {
          kind: state.messageType,
          style: currentStyle(),
          scenario:
            state.messageType === 'early'
              ? currentEarlyScenario()
              : currentScenario(),
          footer: Boolean($('#tgFooter')?.checked),
        },
      });
      toast('Sample alert sent to Telegram.', 'success');
    } catch (err) {
      toast(`Sample failed: ${err.message}`, 'error', 9000);
    } finally {
      if (button) button.disabled = false;
      if (top) top.disabled = false;
    }
  }

  async function checkNow() {
    const button = $('#tgCheckBtn');
    if (button) button.disabled = true;
    try {
      const result = await api('/api/telegram/check', { method: 'POST', body: {} });
      if (result.skipped) {
        toast(`Check skipped: ${String(result.skipped).replace(/_/g, ' ')}.`, 'warn', 6000);
      } else {
        toast(`Check complete · ${result.sent || 0} sent · ${result.triggers || 0} trigger(s).`, 'info');
      }
      await refreshStatus();
    } catch (err) {
      toast(`Check failed: ${err.message}`, 'error', 8000);
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function dryRun() {
    const button = $('#tgDryRunBtn');
    if (button) button.disabled = true;
    try {
      const result = await api('/api/telegram/check', {
        method: 'POST',
        body: { dry_run: true },
      });
      renderDryRun(result);
      toast('Dry run complete — no messages sent.', 'info', 3000);
    } catch (err) {
      toast(`Dry run failed: ${err.message}`, 'error', 8000);
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function pause() {
    const value = $('#tgPauseSelect')?.value || '30';
    const body = value === 'day' ? { until_day: true } : { minutes: Number(value) };
    try {
      await api('/api/telegram/pause', { method: 'POST', body });
      toast('Notifications paused.', 'success');
      await loadConfig();
    } catch (err) {
      toast(`Pause failed: ${err.message}`, 'error');
    }
  }

  async function resume() {
    try {
      await api('/api/telegram/pause', { method: 'POST', body: { resume: true } });
      toast('Notifications resumed.', 'success');
      await loadConfig();
    } catch (err) {
      toast(`Resume failed: ${err.message}`, 'error');
    }
  }

  function bind() {
    const rules = $('.telegram-rules');
    if (rules) {
      rules.addEventListener('change', (event) => {
        if (event.target.matches('input, select')) markDirty();
      });
      rules.addEventListener('input', (event) => {
        if (event.target.matches('input, select')) markDirty();
      });
    }

    if ($('#tgStyle')) {
      $('#tgStyle').addEventListener('change', () => {
        state.style = currentStyle();
        markDirty();
        refreshPreviewFromServer();
      });
    }
    if ($('#tgFooter')) {
      $('#tgFooter').addEventListener('change', () => refreshPreviewFromServer());
    }
    $('#tgTypeTabs')?.addEventListener('click', (event) => {
      const button = event.target.closest('[data-tg-type]');
      if (!button) return;
      state.messageType = button.dataset.tgType === 'early' ? 'early' : 'trigger';
      renderPreview();
      refreshPreviewFromServer();
    });
    $('#tgStyleTabs')?.addEventListener('click', (event) => {
      const button = event.target.closest('[data-tg-style]');
      if (!button) return;
      const style = button.dataset.tgStyle;
      if (!['c1', 'c2', 'c3'].includes(style)) return;
      if ($('#tgStyle')) $('#tgStyle').value = style;
      state.style = style;
      markDirty();
      renderPreview();
      refreshPreviewFromServer();
    });
    $('#tgScenarioTabs')?.addEventListener('click', (event) => {
      const button = event.target.closest('[data-tg-scenario]');
      if (!button) return;
      state.scenario = button.dataset.tgScenario;
      renderPreview();
    });
    $('#tgEarlyScenarioTabs')?.addEventListener('click', (event) => {
      const button = event.target.closest('[data-tg-early-scenario]');
      if (!button) return;
      state.earlyScenario = button.dataset.tgEarlyScenario;
      renderPreview();
    });

    $('#tgSaveBtn')?.addEventListener('click', save);
    $('#tgResetBtn')?.addEventListener('click', loadConfig);
    $('#tgTestBtn')?.addEventListener('click', sendTest);
    $('#tgSampleBtn')?.addEventListener('click', sendSample);
    $('#tgPreviewSampleBtn')?.addEventListener('click', sendSample);
    $('#tgCheckBtn')?.addEventListener('click', checkNow);
    $('#tgDryRunBtn')?.addEventListener('click', dryRun);
    $('#tgPauseBtn')?.addEventListener('click', pause);
    $('#tgResumeBtn')?.addEventListener('click', resume);
  }

  function init() {
    if (state.initialized) {
      loadConfig();
      return;
    }
    state.initialized = true;
    bind();
    loadConfig();
    state.pollTimer = setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      if (document.body.dataset.page !== 'telegram') return;
      refreshStatus();
    }, 30000);
  }

  window.TelegramPage = { init, refresh: loadConfig };
})();
