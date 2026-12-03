/* ==========================================================================
   NSE Strategy Desk — static/dashboard.js
   Vanilla JS: navigation, fetch/JSON API, Lightweight Charts, drawing tools,
   alerts polling, journal/backtest/P&L panels, theme studio and Nifty desk.
   No framework, no build step.
   ========================================================================== */
(() => {
  'use strict';

  const BOOT = window.__BOOT__ || { page: 'command-center', settings: {}, theme: {}, market: {} };
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const on = (target, event, handler, opts) => target && target.addEventListener(event, handler, opts);

  // ── Formatting ────────────────────────────────────────────────────────
  const fmt = {
    num(value, digits = 0) {
      const n = Number(value);
      if (!isFinite(n)) return '—';
      return n.toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
    },
    money(value, digits = 0, signed = false) {
      const n = Number(value);
      if (!isFinite(n)) return '—';
      const sign = signed && n > 0 ? '+' : (n < 0 ? '−' : '');
      return `${sign}₹${fmt.num(Math.abs(n), digits)}`;
    },
    price(value) {
      const n = Number(value);
      return isFinite(n) && n !== 0 ? `₹${n.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : '—';
    },
    pct(value, digits = 2) {
      const n = Number(value);
      if (!isFinite(n)) return '—';
      return `${n > 0 ? '+' : ''}${n.toFixed(digits)}%`;
    },
    r(value) {
      const n = Number(value);
      if (!isFinite(n)) return '—';
      return `${n > 0 ? '+' : ''}${n.toFixed(2)}R`;
    },
    tone(value) {
      const n = Number(value) || 0;
      return n > 0 ? 'pos' : n < 0 ? 'neg' : 'flat';
    },
    esc(value) {
      return String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    },
  };

  // ── HTTP ──────────────────────────────────────────────────────────────
  async function api(url, options = {}) {
    const opts = Object.assign({ headers: {} }, options);
    if (opts.body && typeof opts.body !== 'string') {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }
    const res = await fetch(url, opts);
    let data = null;
    try { data = await res.json(); } catch (_) { /* non-JSON */ }
    if (!res.ok || (data && data.ok === false)) {
      const message = (data && (data.error || data.message)) || `Request failed (${res.status})`;
      const err = new Error(message);
      err.data = data;
      throw err;
    }
    return data;
  }

  // ── Toasts ────────────────────────────────────────────────────────────
  const toastHost = $('#toastHost');
  const ICONS = { success: '✅', error: '⛔', warn: '⚠️', info: 'ℹ️' };
  function toast(message, type = 'info', timeout = 5200) {
    if (!toastHost) return;
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.innerHTML = `<span class="toast-icon">${ICONS[type] || ICONS.info}</span><span class="toast-msg">${fmt.esc(message)}</span>`;
    toastHost.appendChild(el);
    const remove = () => { el.style.opacity = '0'; setTimeout(() => el.remove(), 200); };
    setTimeout(remove, timeout);
    on(el, 'click', remove);
  }
  // The dedicated Telegram settings page lives in telegram.js and uses the
  // same toast presentation.
  window.DeskToast = toast;

  // ── Modal ─────────────────────────────────────────────────────────────
  const modalHost = $('#modalHost');
  let modalCloseHandler = null;

  function openModal({ title = '', sub = '', body = '', wide = false } = {}) {
    if (!modalHost) return;
    modalHost.hidden = false;
    modalHost.innerHTML = `
      <div class="modal" role="dialog" aria-modal="true"${wide ? ' style="width:min(1240px,100%)"' : ''}>
        <div class="modal-head">
          <div><h2 class="modal-title">${title}</h2>${sub ? `<p class="modal-sub">${sub}</p>` : ''}</div>
          <button class="icon-btn modal-close" type="button" aria-label="Close">✕</button>
        </div>
        <div class="modal-body">${body}</div>
      </div>`;
    const close = () => closeModal();
    modalCloseHandler = close;
    on($('.modal-close', modalHost), 'click', close);
    on(modalHost, 'click', (event) => { if (event.target === modalHost) close(); });
    document.body.style.overflow = 'hidden';
    return modalHost;
  }

  function closeModal() {
    if (!modalHost) return;
    modalHost.hidden = true;
    modalHost.innerHTML = '';
    modalCloseHandler = null;
    document.body.style.overflow = '';
  }

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      if (modalCloseHandler) modalCloseHandler();
      Drawing.resetTool();
    }
  });

  // ── Jobs ──────────────────────────────────────────────────────────────
  const jobState = { timer: null, id: null };

  async function startJob(url, payload) {
    const data = await api(url, { method: 'POST', body: payload || {} });
    if (!data.job) throw new Error('No job returned by the server.');
    return data.job;
  }

  async function pollJob(jobId, handlers = {}) {
    return new Promise((resolve, reject) => {
      let failures = 0;
      const tick = async () => {
        try {
          const data = await api(`/api/jobs/${jobId}`);
          const job = data.job;
          failures = 0;
          if (handlers.onProgress) handlers.onProgress(job);
          if (job.status === 'done') {
            if (handlers.onDone) handlers.onDone(job);
            resolve(job);
            return;
          }
          if (job.status === 'error') {
            if (handlers.onError) handlers.onError(job);
            reject(new Error(job.error || 'Job failed'));
            return;
          }
        } catch (err) {
          failures += 1;
          if (failures >= 4) { reject(err); return; }
        }
        setTimeout(tick, 900);
      };
      setTimeout(tick, 500);
    });
  }

  function bindProgress(panelId, barId, pctId, messageId, logId) {
    const panel = document.getElementById(panelId);
    const bar = document.getElementById(barId);
    const pct = document.getElementById(pctId);
    const message = document.getElementById(messageId);
    const log = document.getElementById(logId);
    if (panel) panel.hidden = false;
    let rendered = 0;
    return (job) => {
      if (!panel) return;
      const value = Math.max(0, Math.min(100, Number(job.progress) || 0));
      if (bar) bar.style.width = `${value}%`;
      if (pct) `${value}`;
      if (pct) pct.textContent = `${Math.round(value)}%`;
      if (message) message.textContent = job.message || 'Working…';
      if (log) {
        const logs = job.logs || [];
        for (; rendered < logs.length; rendered += 1) {
          const line = document.createElement('div');
          line.textContent = `⏱ ${logs[rendered].at} · ${logs[rendered].text}`;
          log.appendChild(line);
        }
        log.scrollTop = log.scrollHeight;
      }
      if (job.status !== 'running') {
        if (bar) bar.style.width = '100%';
        if (pct) pct.textContent = '100%';
      }
    };
  }

  function showDock(title) {
    const dock = $('#jobDock');
    if (!dock) return;
    dock.hidden = false;
    $('#jobDockTitle').textContent = title;
    $('#jobDockMessage').textContent = 'Starting…';
    $('#jobDockBar').style.width = '0%';
  }

  function updateDock(job) {
    const dock = $('#jobDock');
    if (!dock || dock.hidden) return;
    $('#jobDockMessage').textContent = job.message || 'Working…';
    $('#jobDockBar').style.width = `${Math.max(0, Math.min(100, Number(job.progress) || 0))}%`;
  }

  function hideDock(delay = 2500) {
    setTimeout(() => { const dock = $('#jobDock'); if (dock) dock.hidden = true; }, delay);
  }

  on($('#jobDockClose'), 'click', () => { const dock = $('#jobDock'); if (dock) dock.hidden = true; });

  // ── Navigation ────────────────────────────────────────────────────────
  const pageIds = (BOOT.nav || []).map((item) => item.id);
  const pageTitles = Object.fromEntries((BOOT.nav || []).map((item) => [item.id, item.label]));
  const pageInit = {};
  const pageLoaded = new Set();

  function currentPage() {
    const hash = (location.hash || '').replace(/^#\/?/, '');
    if (pageIds.includes(hash)) return hash;
    const param = new URLSearchParams(location.search).get('page');
    if (pageIds.includes(param)) return param;
    return BOOT.page && pageIds.includes(BOOT.page) ? BOOT.page : pageIds[0];
  }

  function showPage(id, { push = true } = {}) {
    if (!pageIds.includes(id)) id = pageIds[0];
    const previousPage = document.body.dataset.page;
    $$('.page').forEach((page) => page.classList.toggle('is-active', page.dataset.page === id));
    $$('.nav-link').forEach((link) => link.classList.toggle('active', link.dataset.page === id));
    document.body.dataset.page = id;
    document.title = `NSE Strategy Desk · ${pageTitles[id] || id}`;
    if (push && location.hash !== `#/${id}`) history.replaceState(null, '', `#/${id}`);
    closeMobileNav();
    window.scrollTo({ top: 0, behavior: 'smooth' });
    if (!pageLoaded.has(id)) {
      pageLoaded.add(id);
      if (pageInit[id]) {
        try { pageInit[id](); } catch (err) { console.error(err); toast(err.message, 'error'); }
      }
    } else if (pageInit[id] && pageInit[id].refresh) {
      pageInit[id].refresh();
    }
    if (window.DeskCharts) window.DeskCharts.activatePage(id);
    renderMiniChartsIn(document.getElementById(`page-${id}`));
    if (id === 'nifty' && window.NiftyDesk) NiftyDesk.activate();
    // Leaving the desk must stop replay playback: the play timer is not
    // page-guarded and would keep re-mounting the replay chart off-screen.
    if (previousPage === 'nifty' && id !== 'nifty' && window.NiftyDesk)
      window.NiftyDesk.deactivate();
  }

  document.addEventListener('click', (event) => {
    // Only real anchor links navigate. Page sections and cards also carry
    // data-page attributes, and those must not swallow form submits/clicks.
    const link = event.target.closest('a[data-page]');
    if (!link) return;
    // Query-string filters keep their server round-trip; only hash nav links switch pages.
    if (link.getAttribute('href') && link.getAttribute('href').startsWith('?') && !link.classList.contains('nav-link')) return;
    event.preventDefault();
    showPage(link.dataset.page);
  });

  on(window, 'hashchange', () => showPage(currentPage(), { push: false }));

  // ── Sidebar ───────────────────────────────────────────────────────────
  function closeMobileNav() {
    document.body.classList.remove('nav-open');
    const scrim = $('#sidebarScrim');
    if (scrim) scrim.hidden = true;
  }

  function openMobileNav() {
    document.body.classList.add('nav-open');
    const scrim = $('#sidebarScrim');
    if (scrim) scrim.hidden = false;
  }

  on($('#menuBtn'), 'click', openMobileNav);
  on($('#sidebarClose'), 'click', closeMobileNav);
  on($('#sidebarScrim'), 'click', closeMobileNav);

  const sidebarEl = $('#sidebar');
  const railToggle = $('#railToggle');
  const footerToggle = $('#sidebarCollapse');

  function sidebarIsCollapsed() {
    return document.body.classList.contains('sidebar-collapsed');
  }

  function syncSidebarControls() {
    const collapsed = sidebarIsCollapsed();
    [railToggle, footerToggle].forEach((button) => {
      if (!button) return;
      button.setAttribute('aria-expanded', String(!collapsed));
      button.setAttribute('aria-label', collapsed ? 'Expand sidebar' : 'Collapse sidebar');
      button.title = collapsed ? 'Expand sidebar (Ctrl+B)' : 'Collapse sidebar (Ctrl+B)';
    });
  }

  function setSidebarCollapsed(collapsed, { persist = true, suppressHover = false } = {}) {
    document.body.classList.remove('hover-suppressed');
    document.body.classList.toggle('sidebar-collapsed', collapsed);
    if (collapsed && suppressHover && BOOT.theme && BOOT.theme.hover_sidebar) {
      // Keep the rail closed until the pointer leaves the sidebar; otherwise
      // hover-expand would immediately undo the click.
      document.body.classList.add('hover-suppressed');
    }
    if (persist) {
      try {
        localStorage.setItem('desk.sidebarCollapsed', collapsed ? '1' : '0');
      } catch (err) { /* storage blocked (private mode / webview): preference is session-only */ }
    }
    syncSidebarControls();
  }

  function toggleSidebar() {
    if (window.innerWidth <= 1000) {
      if (document.body.classList.contains('nav-open')) closeMobileNav();
      else openMobileNav();
      return;
    }
    const collapsed = !sidebarIsCollapsed();
    setSidebarCollapsed(collapsed, { suppressHover: collapsed });
  }

  on(railToggle, 'click', toggleSidebar);
  on(footerToggle, 'click', toggleSidebar);
  on(sidebarEl, 'mouseleave', () => document.body.classList.remove('hover-suppressed'));
  document.addEventListener('keydown', (event) => {
    if (!(event.ctrlKey || event.metaKey) || event.shiftKey || event.altKey) return;
    if (String(event.key).toLowerCase() !== 'b') return;
    const target = event.target;
    if (target && (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))) return;
    event.preventDefault();
    toggleSidebar();
  });

  (function restoreSidebar() {
    if (BOOT.theme && BOOT.theme.hover_sidebar) document.body.classList.add('sidebar-hover');
    let stored = null;
    try {
      stored = localStorage.getItem('desk.sidebarCollapsed');
    } catch (err) { /* storage blocked: fall back to the expanded sidebar */ }
    if (window.innerWidth > 1000 && stored === '1') {
      document.body.classList.add('sidebar-collapsed');
    }
    syncSidebarControls();
  })();

  on(window, 'resize', () => {
    if (window.innerWidth > 1000) closeMobileNav();
    syncSidebarControls();
    if (window.DeskCharts) window.DeskCharts.resizeAll();
    renderAllMiniCharts();
  });

  // ── Settings controls ─────────────────────────────────────────────────
  async function saveSettings(patch, { reload = true } = {}) {
    try {
      const data = await api('/api/settings', { method: 'POST', body: patch });
      BOOT.settings = data.settings || BOOT.settings;
      if (reload) {
        const page = currentPage();
        location.href = `/?page=${encodeURIComponent(page)}`;
        return;
      }
      return data;
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function bindSettings() {
    const engine = $('#engineSelect');
    on(engine, 'change', () => saveSettings({ engine: engine.value }));

    $$('#tfPills .tf-pill').forEach((pill) => {
      on(pill, 'click', () => {
        const tf = pill.dataset.tf;
        if (tf === 'Custom') {
          $$('#tfPills .tf-pill').forEach((item) => item.classList.toggle('active', item === pill));
          $('#customTf').classList.remove('hidden');
          return;
        }
        saveSettings({ tf_choice: tf });
      });
    });

    on($('#unitSelect'), 'change', () => {
      saveSettings({ unit: $('#unitSelect').value, interval: Number($('#intervalInput').value) || 5, tf_choice: 'Custom' });
    });
    on($('#intervalInput'), 'change', () => {
      saveSettings({ unit: $('#unitSelect').value, interval: Number($('#intervalInput').value) || 5, tf_choice: 'Custom' });
    });

    const allToggle = $('#scanAllEngines');
    on(allToggle, 'change', () => {
      $('#enginePicker').classList.toggle('hidden', allToggle.checked);
      if (allToggle.checked) {
        saveSettings({ scan_all_engines: true });
      } else {
        let selected = $$('#trackedEngines option:checked').map((option) => option.value);
        if (!selected.length) {
          $$('#trackedEngines option').forEach((option) => { option.selected = true; });
          selected = $$('#trackedEngines option').map((option) => option.value);
        }
        saveSettings({ scan_all_engines: false, tracked_strategies: selected }, { reload: false });
      }
    });
    on($('#trackedEngines'), 'change', () => {
      const selected = $$('#trackedEngines option:checked').map((option) => option.value);
      if (!selected.length) { toast('Pick at least one engine.', 'warn'); return; }
      saveSettings({ scan_all_engines: false, tracked_strategies: selected }, { reload: false });
    });
  }

  // ── Mini SVG charts ───────────────────────────────────────────────────
  const miniCharts = new Map();

  function parseScript(id) {
    const el = document.getElementById(id);
    if (!el) return null;
    try { return JSON.parse(el.textContent || 'null'); } catch (_) { return null; }
  }

  function niceNumber(value) {
    if (!isFinite(value)) return '—';
    const abs = Math.abs(value);
    if (abs >= 10000000) return `${(value / 10000000).toFixed(1)}Cr`;
    if (abs >= 100000) return `${(value / 100000).toFixed(1)}L`;
    if (abs >= 1000) return `${(value / 1000).toFixed(1)}k`;
    return value.toFixed(0);
  }

  function normalizeSeries(data) {
    if (Array.isArray(data)) return { labels: data.map((_, index) => String(index + 1)), values: data.map((value) => Number(value)) };
    if (!data || typeof data !== 'object') return { labels: [], values: [] };
    const labels = Array.isArray(data.labels) ? data.labels : [];
    const raw = Array.isArray(data.values) ? data.values : [];
    return { labels, values: raw.map((value) => Number(value)) };
  }

  function lineChart(container, data, opts = {}) {
    const series = normalizeSeries(data);
    const labels = series.labels;
    const values = series.values;
    const width = Math.max(container.clientWidth || 560, 260);
    const height = Number(opts.height) || Number(container.dataset.height) || 210;
    if (!values.length || values.some((value) => !isFinite(value))) {
      container.innerHTML = '<div class="chart-empty">No data in this range.</div>';
      return;
    }
    const pad = { left: 8, right: 8, top: 14, bottom: 22 };
    const innerW = width - pad.left - pad.right;
    const innerH = height - pad.top - pad.bottom;
    const dataMin = Math.min(...values);
    const dataMax = Math.max(...values);
    const spanPad = (dataMax - dataMin || Math.abs(dataMax) || 1) * 0.10;
    const min = dataMin - spanPad;
    const max = dataMax + spanPad;
    const span = max - min || 1;
    const crossesZero = min < 0 && max > 0;
    const xFor = (index) => pad.left + (values.length === 1 ? innerW / 2 : (index / (values.length - 1)) * innerW);
    const yFor = (value) => pad.top + innerH - ((value - min) / span) * innerH;
    const points = values.map((value, index) => `${xFor(index).toFixed(1)},${yFor(value).toFixed(1)}`);
    const area = `${pad.left},${pad.top + innerH} ${points.join(' ')} ${xFor(values.length - 1)},${pad.top + innerH}`;
    const up = values[values.length - 1] >= values[0];
    const color = opts.color === 'auto' || !opts.color ? (up ? '#10b981' : '#f43f5e') : opts.color;
    const zeroY = yFor(0);
    container.innerHTML = `
      <svg viewBox="0 0 ${width} ${height}" width="100%" height="${height}" preserveAspectRatio="none" role="img" aria-label="Line chart">
        ${crossesZero ? `<line x1="${pad.left}" y1="${zeroY}" x2="${width - pad.right}" y2="${zeroY}" stroke="rgba(148,163,184,0.22)" stroke-dasharray="3 4"></line>` : ''}
        <polygon points="${area}" fill="${up ? 'rgba(16,185,129,0.13)' : 'rgba(244,63,94,0.12)'}"></polygon>
        <polyline points="${points.join(' ')}" fill="none" stroke="${color}" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"></polyline>
        <circle cx="${xFor(values.length - 1)}" cy="${yFor(values[values.length - 1])}" r="3" fill="${color}"></circle>
        <text x="${pad.left}" y="10" fill="rgba(148,163,184,0.6)" font-size="8" font-family="JetBrains Mono, monospace">${niceNumber(dataMax)}</text>
        <text x="${pad.left}" y="${height - pad.bottom - 2}" fill="rgba(148,163,184,0.45)" font-size="8" font-family="JetBrains Mono, monospace">${niceNumber(dataMin)}</text>
        <text x="${width - pad.right}" y="${height - 5}" text-anchor="end" fill="rgba(148,163,184,0.7)" font-size="9" font-family="JetBrains Mono, monospace">${fmt.esc(labels[labels.length - 1] || '')}</text>
        <text x="${pad.left}" y="${height - 5}" fill="rgba(148,163,184,0.7)" font-size="9" font-family="JetBrains Mono, monospace">${fmt.esc(labels[0] || '')}</text>
      </svg>`;
  }

  function barChart(container, data, opts = {}) {
    const series = normalizeSeries(data);
    const labels = series.labels;
    const values = series.values;
    const width = Math.max(container.clientWidth || 560, 260);
    const height = Number(opts.height) || Number(container.dataset.height) || 210;
    if (!values.length || values.some((value) => !isFinite(value))) {
      container.innerHTML = '<div class="chart-empty">No data in this range.</div>';
      return;
    }
    const pad = { left: 8, right: 8, top: 12, bottom: 22 };
    const innerW = width - pad.left - pad.right;
    const innerH = height - pad.top - pad.bottom;
    const min = Math.min(0, ...values);
    const max = Math.max(0, ...values);
    const span = max - min || 1;
    const yFor = (value) => pad.top + innerH - ((value - min) / span) * innerH;
    const band = innerW / values.length;
    const barW = Math.max(2, Math.min(band * 0.62, 18));
    const zeroY = yFor(0);
    let bars = '';
    values.forEach((value, index) => {
      const x = pad.left + index * band + (band - barW) / 2;
      const y = Math.min(yFor(value), zeroY);
      const h = Math.max(1, Math.abs(yFor(value) - zeroY));
      const fill = value >= 0 ? 'rgba(16,185,129,0.55)' : 'rgba(244,63,94,0.55)';
      bars += `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="1.5" fill="${fill}"></rect>`;
    });
    container.innerHTML = `
      <svg viewBox="0 0 ${width} ${height}" width="100%" height="${height}" preserveAspectRatio="none" role="img" aria-label="Bar chart">
        <line x1="${pad.left}" y1="${zeroY}" x2="${width - pad.right}" y2="${zeroY}" stroke="rgba(148,163,184,0.2)"></line>
        ${bars}
        <text x="${pad.left}" y="${height - 5}" fill="rgba(148,163,184,0.7)" font-size="9" font-family="JetBrains Mono, monospace">${fmt.esc(labels[0] || '')}</text>
        <text x="${width - pad.right}" y="${height - 5}" text-anchor="end" fill="rgba(148,163,184,0.7)" font-size="9" font-family="JetBrains Mono, monospace">${fmt.esc(labels[labels.length - 1] || '')}</text>
        <text x="${pad.left}" y="9" fill="rgba(148,163,184,0.55)" font-size="8" font-family="JetBrains Mono, monospace">${niceNumber(max)}</text>
        <text x="${pad.left}" y="${height - pad.bottom - 1}" fill="rgba(148,163,184,0.38)" font-size="8" font-family="JetBrains Mono, monospace">${niceNumber(min)}</text>
      </svg>`;
  }

  function renderMiniChartsIn(root) {
    if (!root) return;
    $$('[data-line-chart]', root).forEach((el) => {
      const data = parseScript(el.dataset.lineChart);
      if (data) {
        miniCharts.set(el, () => lineChart(el, data, { height: el.dataset.height, color: el.dataset.color }));
        miniCharts.get(el)();
      }
    });
    $$('[data-bar-chart]', root).forEach((el) => {
      const data = parseScript(el.dataset.barChart);
      if (data) {
        miniCharts.set(el, () => barChart(el, data, { height: el.dataset.height }));
        miniCharts.get(el)();
      }
    });
  }

  function renderAllMiniCharts() {
    miniCharts.forEach((render) => render());
  }

  // ── Candle charts (Lightweight Charts) + drawings ─────────────────────
  const LWC = window.LightweightCharts;

  const Drawing = (() => {
    const TOOLS = ['trend', 'ray', 'hline', 'rect', 'long', 'short'];
    let activeTool = null;
    const instances = new Set();

    function resetTool() {
      activeTool = null;
      instances.forEach((ctx) => ctx.syncToolbar());
      document.dispatchEvent(new CustomEvent('desk:drawing-tool-reset'));
    }

    function setTool(tool) {
      activeTool = activeTool === tool ? null : tool;
      instances.forEach((ctx) => ctx.syncToolbar());
    }

    // Explicit selection (desk toolbar): clicking the active tool again keeps it
    // active instead of silently disarming it while the button stays lit.
    function select(tool) {
      activeTool = tool;
      instances.forEach((ctx) => ctx.syncToolbar());
    }

    function register(ctx) { instances.add(ctx); }
    function unregister(ctx) { instances.delete(ctx); }
    const getActive = () => activeTool;
    return { TOOLS, resetTool, setTool, select, register, unregister, getActive };
  })();

  const CandleChart = (() => {
    const instances = new WeakMap();
    const all = new Set();

    function baseConfig(el) {
      const unit = el.dataset.chartUnit || (BOOT.settings && BOOT.settings.unit) || 'minutes';
      const interval = Number(el.dataset.chartInterval || (BOOT.settings && BOOT.settings.interval) || 5);
      const isIntraday = unit === 'minutes' || unit === 'hours';
      return {
        symbol: el.dataset.chartSymbol || 'RELIANCE',
        unit,
        interval,
        strategy: el.dataset.chartStrategy || '',
        cached: el.dataset.chartCached === '1',
        range: el.dataset.chartRange || (isIntraday ? 'today' : 'last80'),
        height: Number(el.dataset.chartHeight) || (isIntraday ? 460 : 420),
        levels: {},
        showDrawings: el.dataset.chartDrawings !== '0',
        minimal: el.dataset.chartMinimal === '1',
        priceLines: el.dataset.chartPriceLines !== '0',
        chartStyle: 'candles',
        // Default view: price zones only. VWAP/EMA/volume stay off until the
        // user turns them on from the chart toolbar.
        overlays: { vwap: false, ema20: false, ema50: false, zones: true, volume: false },
      };
    }

    function cssVar(name, fallback) {
      try {
        return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
      } catch (_) {
        return fallback;
      }
    }

    function hexToRgba(hex, alpha) {
      const text = String(hex || '').replace('#', '');
      const full = text.length === 3 ? text.split('').map((c) => c + c).join('') : text;
      if (!/^[0-9a-f]{6}$/i.test(full)) return `rgba(148,163,184,${alpha})`;
      return `rgba(${parseInt(full.slice(0, 2), 16)},${parseInt(full.slice(2, 4), 16)},${parseInt(full.slice(4, 6), 16)},${alpha})`;
    }

    function urlFor(config, range) {
      const params = new URLSearchParams({
        symbol: config.symbol,
        unit: config.unit,
        interval: String(config.interval),
        range: range || config.range,
      });
      if (config.strategy) params.set('strategy', config.strategy);
      if (config.cached) params.set('cached', '1');
      Object.entries(config.levels || {}).forEach(([key, value]) => {
        if (value !== undefined && value !== null && value !== '') params.set(key, value);
      });
      if (config.side) params.set('side', config.side);
      if (config.candleTime) params.set('candle_time', config.candleTime);
      if (config.vwap === true) params.set('vwap', '1');
      if (config.vwap === false) params.set('vwap', '0');
      return `/api/chart?${params.toString()}`;
    }

    function buildToolbar(el, ctx) {
      const bar = document.createElement('div');
      bar.className = 'chart-toolbar';
      const ranges = [['today', 'Today'], ['2d', '2D'], ['last40', '40'], ['last80', '80'], ['all', 'All']];
      const rangeButtons = ranges.map(([value, label]) =>
        `<button type="button" class="chart-btn${ctx.config.range === value ? ' active' : ''}" data-range="${value}">${label}</button>`).join('');
      bar.innerHTML = `
        <span class="chart-btn" style="cursor:default;color:var(--muted2)">${fmt.esc(ctx.config.symbol)}</span>
        <span class="chart-sep"></span>
        ${rangeButtons}
        <span class="chart-sep"></span>
        <button type="button" class="chart-btn${ctx.overlays.vwap ? ' active' : ''}" data-toggle="vwap">≋ VWAP</button>
        <button type="button" class="chart-btn${ctx.overlays.ema20 ? ' active' : ''}" data-toggle="ema20">EMA 20</button>
        <button type="button" class="chart-btn${ctx.overlays.ema50 ? ' active' : ''}" data-toggle="ema50">EMA 50</button>
        <button type="button" class="chart-btn${ctx.overlays.zones ? ' active' : ''}" data-toggle="zones">Zones</button>
        <button type="button" class="chart-btn${ctx.overlays.volume ? ' active' : ''}" data-toggle="volume">Vol</button>
        ${ctx.config.showDrawings ? `<span class="chart-sep"></span>
        <button type="button" class="chart-btn" data-tool="trend" title="Trend line">╱ Trend</button>
        <button type="button" class="chart-btn" data-tool="ray" title="Ray">→ Ray</button>
        <button type="button" class="chart-btn" data-tool="hline" title="Horizontal line">— H-Line</button>
        <button type="button" class="chart-btn" data-tool="rect" title="Rectangle">▭ Rect</button>
        <button type="button" class="chart-btn" data-tool="long" title="Long position: entry → stop → target">▲ Long</button>
        <button type="button" class="chart-btn" data-tool="short" title="Short position: entry → stop → target">▼ Short</button>
        <button type="button" class="chart-btn" data-tool="erase" title="Erase a drawing">⌫ Erase</button>
        <button type="button" class="chart-btn" data-action="undo" title="Undo last drawing">↶ Undo</button>
        <button type="button" class="chart-btn" data-action="clear" title="Clear drawings">✕ Clear</button>` : ''}
        ${ctx.config.showReload === false ? '' : '<span class="chart-sep"></span><button type="button" class="chart-btn" data-action="reload" title="Reload candles">↻</button>'}`;

      bar.addEventListener('click', (event) => {
        const button = event.target.closest('button');
        if (!button) return;
        if (button.dataset.range) {
          if (ctx.config.range !== button.dataset.range) ctx.fitPending = true;
          ctx.config.range = button.dataset.range;
          $$('[data-range]', bar).forEach((item) => item.classList.toggle('active', item === button));
          load(ctx);
        } else if (button.dataset.toggle) {
          const key = button.dataset.toggle;
          if (key in ctx.overlays) ctx.overlays[key] = !ctx.overlays[key];
          applyOverlays(ctx);
        } else if (button.dataset.tool) {
          if (button.dataset.tool === 'erase') {
            ctx.eraseMode = !ctx.eraseMode;
            ctx.pending = [];
            ctx.syncToolbar();
          } else {
            ctx.eraseMode = false;
            Drawing.setTool(button.dataset.tool);
          }
        } else if (button.dataset.action === 'undo') {
          ctx.drawings.pop();
          ctx.saveDrawings();
          ctx.redraw();
        } else if (button.dataset.action === 'clear') {
          ctx.drawings = [];
          ctx.saveDrawings();
          ctx.redraw();
          toast('Drawings cleared.', 'info', 1800);
        } else if (button.dataset.action === 'reload') {
          load(ctx);
        }
      });
      return bar;
    }

    // Drawings are stored per symbol/timeframe. Read-only charts (the replay
    // mirror) get their own namespace so live-desk drawings never bleed into a
    // historical session and vice versa.
    function drawingKeyFor(config) {
      const base = `desk.drawings.${config.symbol}.${config.unit}${config.interval}`;
      // ``drawingNamespace`` gives an editable chart its own store (the replay
      // mirror enables the tools but must not see the live desk's strokes).
      if (config.drawingNamespace) return `${base}.${config.drawingNamespace}`;
      return config.showDrawings === false ? `${base}.replay` : base;
    }

    function makeContext(el) {
      el.classList.add('chart-panel-mounted');
      el.innerHTML = '';
      const config = baseConfig(el);
      const ctx = {
        el,
        config,
        chart: null,
        candleSeries: null,
        areaSeries: null,
        volumeSeries: null,
        vwapSeries: null,
        ema20Series: null,
        ema50Series: null,
        levels: [],
        markers: [],
        drawings: [],
        pending: [],
        tool: null,
        eraseMode: false,
        showVwap: false,
        showEma20: false,
        showEma50: false,
        showZones: true,
        chartStyle: 'candles',
        overlays: Object.assign({ vwap: false, ema20: false, ema50: false, zones: true, volume: false }, config.overlays || {}),
        payload: null,
        toolbar: null,
        stage: null,
        canvas: null,
        observer: null,
        loading: false,
        zoneLevels: [],
        pinnedStrike: null,
        candleByTime: new Map(),
        focusState: null,
        focusLines: [],
        // The first payload, a range switch or a symbol switch fits the view;
        // live refreshes keep whatever the user has zoomed/panned to.
        fitPending: true,
        viewMeta: null,
      };
      ctx.drawingKey = drawingKeyFor(config);
      try {
        const raw = localStorage.getItem(ctx.drawingKey);
        if (raw) ctx.drawings = JSON.parse(raw) || [];
      } catch (_) { ctx.drawings = []; }

      ctx.saveDrawings = () => {
        try { localStorage.setItem(ctx.drawingKey, JSON.stringify(ctx.drawings)); } catch (_) { /* quota */ }
      };
      ctx.syncToolbar = () => {
        const tool = Drawing.getActive();
        if (ctx.toolbar) {
          $$('[data-tool]', ctx.toolbar).forEach((button) => {
            const isErase = button.dataset.tool === 'erase';
            button.classList.toggle('tool-active', isErase ? ctx.eraseMode : tool === button.dataset.tool && !ctx.eraseMode);
          });
        }
        if (ctx.canvas) {
          // A chart with showDrawings:false (replay) never accepts pointer input.
          const drawable = ctx.config.showDrawings !== false;
          const active = drawable && Boolean(tool || ctx.eraseMode);
          ctx.canvas.style.pointerEvents = active ? 'auto' : 'none';
          ctx.canvas.style.cursor = ctx.eraseMode ? 'not-allowed' : active ? 'crosshair' : 'default';
        }
      };
      ctx.redraw = () => drawOverlay(ctx);
      ctx.saveDrawings();
      Drawing.register(ctx);
      all.add(ctx);
      return ctx;
    }

    // The desk's recessed viewport box owns the plot height and the responsive
    // breakpoints shrink it (460 → 400 → 330, replay 360 → 300); a stale
    // hard-coded JS height gets clipped by the box's overflow:hidden. Other
    // chart hosts keep the configured height.
    function resolvedHeight(ctx) {
      const stage = ctx.stage;
      if (!stage) return ctx.config.height;
      const box = typeof stage.closest === 'function' ? stage.closest('.chart-viewport-box') : null;
      const height = box && box.clientHeight ? box.clientHeight : 0;
      return height >= 120 ? Math.round(height) : ctx.config.height;
    }

    function createChart(ctx) {
      const chartDiv = document.createElement('div');
      ctx.stage.appendChild(chartDiv);
      const canvas = document.createElement('canvas');
      canvas.className = 'chart-overlay';
      ctx.stage.appendChild(canvas);
      ctx.canvas = canvas;
      ctx.chartDiv = chartDiv;

      const chartBg = cssVar('--chart-bg', 'rgba(0,0,0,0)');
      const textColor = cssVar('--text-muted', '#94a3b8');
      const gridColor = cssVar('--chart-grid', 'rgba(148,163,184,0.08)');
      const borderColor = cssVar('--card-border', 'rgba(255,255,255,0.12)');
      const crosshairColor = cssVar('--accent', '#38bdf8');

      const height = resolvedHeight(ctx);
      const chart = LWC.createChart(chartDiv, {
        width: ctx.stage.clientWidth || 600,
        height,
        layout: { background: { type: 'solid', color: chartBg }, textColor, fontSize: 11, fontFamily: "'Inter', sans-serif" },
        grid: { vertLines: { color: gridColor }, horzLines: { color: gridColor } },
        crosshair: {
          mode: 0,
          vertLine: { color: hexToRgba(crosshairColor, 0.45), width: 1, style: 2, labelBackgroundColor: '#047857' },
          horzLine: { color: hexToRgba(crosshairColor, 0.45), width: 1, style: 2, labelBackgroundColor: '#0284c7' },
        },
        rightPriceScale: { borderColor, scaleMargins: { top: 0.08, bottom: 0.22 }, entireTextOnly: true },
        timeScale: { borderColor, rightOffset: 6, barSpacing: 8, timeVisible: ctx.config.unit === 'minutes' || ctx.config.unit === 'hours', secondsVisible: false },
        handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
        handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true },
        localization: { timeFormatter: (time) => formatChartTime(time) },
      });
      const areaSeries = chart.addAreaSeries({
        lineColor: '#38bdf8',
        topColor: 'rgba(56,189,248,0.30)',
        bottomColor: 'rgba(56,189,248,0.01)',
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: false,
        visible: false,
      });
      const candleSeries = chart.addCandlestickSeries({
        upColor: '#10b981',
        downColor: '#f43f5e',
        borderVisible: false,
        wickUpColor: '#10b981',
        wickDownColor: '#f43f5e',
        priceLineVisible: ctx.config.priceLines !== false,
        priceLineColor: 'rgba(138,155,176,0.4)',
        lastValueVisible: true,
      });
      const volumeSeries = chart.addHistogramSeries({ priceFormat: { type: 'volume' }, priceScaleId: 'volume', visible: ctx.overlays.volume });
      chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
      const vwapSeries = chart.addLineSeries({ color: '#f59e0b', lineWidth: 1, priceLineVisible: false, lastValueVisible: false, visible: ctx.overlays.vwap });
      const ema20Series = chart.addLineSeries({ color: '#38bdf8', lineWidth: 1, priceLineVisible: false, lastValueVisible: false, visible: ctx.overlays.ema20 });
      const ema50Series = chart.addLineSeries({ color: '#a855f7', lineWidth: 1, priceLineVisible: false, lastValueVisible: false, visible: ctx.overlays.ema50 });

      ctx.chart = chart;
      ctx.plotHeight = height;
      ctx.areaSeries = areaSeries;
      ctx.candleSeries = candleSeries;
      ctx.volumeSeries = volumeSeries;
      ctx.vwapSeries = vwapSeries;
      ctx.ema20Series = ema20Series;
      ctx.ema50Series = ema50Series;

      chart.timeScale().subscribeVisibleLogicalRangeChange(() => requestAnimationFrame(() => drawOverlay(ctx)));
      chart.subscribeCrosshairMove((param) => {
        if (ctx.pending.length && param.point) {
          ctx.mousePoint = param.point;
          drawOverlay(ctx);
        }
        if (ctx.config.onHud) {
          const candle = param.time !== undefined ? ctx.candleByTime.get(String(param.time)) : null;
          if (candle) ctx.config.onHud(candle, ctx.payload);
          else if (!param.time && ctx.payload) {
            const bars = ctx.payload.candles || [];
            if (bars.length) ctx.config.onHud(bars[bars.length - 1], ctx.payload);
          }
        }
      });

      ctx.observer = new ResizeObserver(() => {
        if (!ctx.chart) return;
        const width = ctx.stage.clientWidth || 600;
        // Track the CSS box height too: the responsive breakpoints shrink it,
        // and a stale JS height would clip the axis inside overflow:hidden.
        ctx.plotHeight = resolvedHeight(ctx);
        ctx.chart.applyOptions({ width, height: ctx.plotHeight });
        sizeCanvas(ctx);
        drawOverlay(ctx);
      });
      ctx.observer.observe(ctx.stage);

      canvas.addEventListener('pointerdown', (event) => handlePointer(ctx, event));
      return chart;
    }

    function sizeCanvas(ctx) {
      if (!ctx.canvas) return;
      const rect = ctx.stage.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      const height = ctx.plotHeight || ctx.config.height;
      ctx.canvas.width = Math.max(1, Math.floor(rect.width * dpr));
      ctx.canvas.height = Math.max(1, Math.floor(height * dpr));
      ctx.canvas.style.width = `${rect.width}px`;
      ctx.canvas.style.height = `${height}px`;
      const context = ctx.canvas.getContext('2d');
      context.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function formatChartTime(time) {
      if (typeof time === 'string' && time.length <= 10) return time;
      if (typeof time === 'number') {
        // Chart epochs are IST wall-clock values; render them in UTC so the
        // axis shows the exchange clock regardless of the browser timezone.
        const date = new Date(time * 1000);
        return `${String(date.getUTCHours()).padStart(2, '0')}:${String(date.getUTCMinutes()).padStart(2, '0')}`;
      }
      if (time && time.year) return `${time.year}-${String(time.month).padStart(2, '0')}-${String(time.day).padStart(2, '0')}`;
      return '';
    }

    function timeCoord(ctx, time) {
      try { return ctx.chart.timeScale().timeToCoordinate(time); } catch (_) { return null; }
    }

    function priceCoord(ctx, price) {
      try { return ctx.candleSeries.priceToCoordinate(price); } catch (_) { return null; }
    }

    function canvasPoint(ctx, event) {
      const rect = ctx.canvas.getBoundingClientRect();
      return { x: event.clientX - rect.left, y: event.clientY - rect.top };
    }

    function pointToData(ctx, point) {
      const time = ctx.chart.timeScale().coordinateToTime(point.x);
      const price = ctx.candleSeries.coordinateToPrice(point.y);
      if (time === null || price === null || !isFinite(price)) return null;
      return { time, price: Number(price.toFixed(2)) };
    }

    function requiredPoints(tool) {
      return tool === 'hline' ? 1 : (tool === 'long' || tool === 'short') ? 3 : 2;
    }

    function handlePointer(ctx, event) {
      if (ctx.config.showDrawings === false) return;
      event.preventDefault();
      const point = canvasPoint(ctx, event);
      const tool = Drawing.getActive();

      if (ctx.eraseMode) {
        const index = hitTest(ctx, point);
        if (index >= 0) {
          ctx.drawings.splice(index, 1);
          ctx.saveDrawings();
          ctx.redraw();
        }
        return;
      }
      if (!tool) return;
      const data = pointToData(ctx, point);
      if (!data) return;
      ctx.pending.push(data);
      if (ctx.pending.length >= requiredPoints(tool)) {
        ctx.drawings.push({ type: tool, points: ctx.pending.slice() });
        ctx.pending = [];
        ctx.saveDrawings();
        Drawing.resetTool();
        document.dispatchEvent(new CustomEvent('desk:drawing-complete'));
      }
      ctx.redraw();
    }

    function lineStyle(type) {
      return {
        trend: '#38bdf8', ray: '#a78bfa', hline: '#fbbf24', rect: 'rgba(56,189,248,0.7)',
        long: '#10b981', short: '#f43f5e',
      }[type] || '#94a3b8';
    }

    function drawLabel(g, text, x, y, color) {
      g.font = '600 10px JetBrains Mono, monospace';
      const width = g.measureText(text).width + 10;
      g.fillStyle = 'rgba(7,11,20,0.88)';
      g.strokeStyle = color;
      g.lineWidth = 1;
      g.beginPath();
      g.roundRect(x, y - 7, width, 15, 3);
      g.fill();
      g.stroke();
      g.fillStyle = color;
      g.fillText(text, x + 5, y + 4);
    }

    function drawOverlay(ctx) {
      if (!ctx.canvas || !ctx.chart || !ctx.candleSeries) return;
      sizeCanvas(ctx);
      const g = ctx.canvas.getContext('2d');
      const width = ctx.canvas.clientWidth;
      const height = ctx.canvas.clientHeight;
      g.clearRect(0, 0, width, height);

      // Phase-level zones (reference-style ribbons + dashed lines + axis tags)
      if (ctx.overlays.zones && ctx.zoneLevels && ctx.zoneLevels.length) {
        ctx.zoneLevels.forEach((level) => {
          const y = priceCoord(ctx, Number(level.price));
          if (y === null || y < 4 || y > height - 4) return;
          const color = level.color || '#38bdf8';
          g.fillStyle = hexToRgba(color, 0.075);
          g.fillRect(0, y - 5, width, 10);
          g.strokeStyle = hexToRgba(color, 0.7);
          g.lineWidth = 1.2;
          g.setLineDash([6, 4]);
          g.beginPath();
          g.moveTo(0, y);
          g.lineTo(width, y);
          g.stroke();
          g.setLineDash([]);
          const tag = String(level.title || '').trim() || Number(level.price).toFixed(0);
          g.font = '600 9px "JetBrains Mono", monospace';
          const tagWidth = Math.min(92, g.measureText(tag).width + 10);
          g.fillStyle = hexToRgba(color, 0.92);
          g.fillRect(width - tagWidth - 0, y - 8, tagWidth, 16);
          g.fillStyle = '#ffffff';
          g.fillText(tag, width - tagWidth + 5, y + 3);
        });
      }

      // Setup-focus window: a soft band behind the candles so a traced setup is
      // obvious even before reading the price-line titles.
      if (ctx.focusState && ctx.focusState.window) {
        const x1 = timeCoord(ctx, ctx.focusState.window.from);
        const x2 = timeCoord(ctx, ctx.focusState.window.to);
        if (x1 !== null && x2 !== null) {
          const left = Math.max(0, Math.min(x1, x2));
          const right = Math.min(width, Math.max(x1, x2));
          if (right > left) {
            g.fillStyle = 'rgba(56,189,248,0.055)';
            g.fillRect(left, 0, right - left, height);
            g.strokeStyle = 'rgba(56,189,248,0.34)';
            g.lineWidth = 1;
            g.setLineDash([4, 4]);
            [left, right].forEach((x) => {
              g.beginPath();
              g.moveTo(x, 0);
              g.lineTo(x, height);
              g.stroke();
            });
            g.setLineDash([]);
          }
        }
      }

      if (ctx.pinnedStrike) {
        const y = priceCoord(ctx, Number(ctx.pinnedStrike));
        if (y !== null && y >= 0) {
          g.strokeStyle = '#a855f7';
          g.lineWidth = 1.6;
          g.setLineDash([3, 3]);
          g.beginPath();
          g.moveTo(0, y);
          g.lineTo(width, y);
          g.stroke();
          g.setLineDash([]);
          const tag = `STRIKE ${Number(ctx.pinnedStrike).toLocaleString('en-IN')}`;
          g.font = '600 9px "JetBrains Mono", monospace';
          const tagWidth = g.measureText(tag).width + 10;
          g.fillStyle = '#a855f7';
          g.fillRect(width - tagWidth, y - 8, tagWidth, 16);
          g.fillStyle = '#ffffff';
          g.fillText(tag, width - tagWidth + 5, y + 3);
        }
      }

      const renderOne = (drawing, previewPoints) => {
        const points = drawing.points.map((point) => ({ x: timeCoord(ctx, point.time), y: priceCoord(ctx, point.price), price: point.price, time: point.time }));
        if (!points.length || points.some((point) => point.x === null || point.y === null)) return;
        const color = lineStyle(drawing.type);

        if (drawing.type === 'hline') {
          const y = points[0].y;
          g.strokeStyle = color;
          g.setLineDash([5, 4]);
          g.lineWidth = 1.4;
          g.beginPath(); g.moveTo(0, y); g.lineTo(width, y); g.stroke();
          g.setLineDash([]);
          drawLabel(g, `${points[0].price.toFixed(2)}`, Math.max(4, width - 78), y - 9, color);
          return;
        }

        if (drawing.type === 'trend' || drawing.type === 'ray') {
          const [p1, p2] = points;
          g.strokeStyle = color;
          g.lineWidth = 1.8;
          g.beginPath();
          g.moveTo(p1.x, p1.y);
          if (drawing.type === 'ray' && p2.x !== p1.x) {
            const slope = (p2.y - p1.y) / (p2.x - p1.x);
            const endX = width;
            const endY = p1.y + slope * (endX - p1.x);
            g.lineTo(endX, endY);
          } else {
            g.lineTo(p2.x, p2.y);
          }
          g.stroke();
          g.fillStyle = color;
          [p1, p2].forEach((point) => { g.beginPath(); g.arc(point.x, point.y, 3, 0, Math.PI * 2); g.fill(); });
          drawLabel(g, `${p2.price.toFixed(2)}`, Math.min(Math.max(p2.x + 8, 4), width - 70), p2.y - 8, color);
          return;
        }

        if (drawing.type === 'rect') {
          const [p1, p2] = points;
          g.fillStyle = 'rgba(56,189,248,0.10)';
          g.strokeStyle = color;
          g.lineWidth = 1.2;
          g.setLineDash([4, 3]);
          g.fillRect(p1.x, p1.y, p2.x - p1.x, p2.y - p1.y);
          g.strokeRect(p1.x, p1.y, p2.x - p1.x, p2.y - p1.y);
          g.setLineDash([]);
          return;
        }

        if (drawing.type === 'long' || drawing.type === 'short') {
          const [entry, stop, target] = points;
          if (!entry || !stop || !target) return;
          const isLong = drawing.type === 'long';
          const left = Math.min(entry.x, target.x) - 26;
          const right = Math.max(entry.x, target.x) + 26;
          const rewardTop = Math.min(entry.y, target.y);
          const rewardBottom = Math.max(entry.y, target.y);
          const riskTop = Math.min(entry.y, stop.y);
          const riskBottom = Math.max(entry.y, stop.y);
          g.fillStyle = 'rgba(16,185,129,0.14)';
          g.fillRect(left, rewardTop, right - left, rewardBottom - rewardTop);
          g.fillStyle = 'rgba(244,63,94,0.12)';
          g.fillRect(left, riskTop, right - left, riskBottom - riskTop);
          g.strokeStyle = 'rgba(16,185,129,0.65)';
          g.strokeRect(left, rewardTop, right - left, rewardBottom - rewardTop);
          g.strokeStyle = 'rgba(244,63,94,0.55)';
          g.strokeRect(left, riskTop, right - left, riskBottom - riskTop);
          g.strokeStyle = '#e2e8f0';
          g.setLineDash([6, 4]);
          g.beginPath(); g.moveTo(left, entry.y); g.lineTo(right, entry.y); g.stroke();
          g.setLineDash([]);
          drawLabel(g, `${isLong ? 'LONG' : 'SHORT'}  entry ${entry.price.toFixed(2)}`, left, entry.y - 10, '#e2e8f0');
          drawLabel(g, `SL ${stop.price.toFixed(2)}`, left, stop.y + (isLong ? 14 : -8), '#f43f5e');
          drawLabel(g, `TP ${target.price.toFixed(2)}`, left, target.y + (isLong ? -8 : 14), '#10b981');
          const risk = Math.abs(entry.price - stop.price);
          const reward = Math.abs(target.price - entry.price);
          if (risk > 0) drawLabel(g, `R:R 1:${(reward / risk).toFixed(2)}`, right - 66, entry.y - 10, '#38bdf8');
        }
      };

      ctx.drawings.forEach((drawing) => renderOne(drawing));
      if (ctx.pending.length) {
        const previewType = Drawing.getActive() || 'trend';
        let points = ctx.pending.slice();
        if (ctx.mousePoint && points.length) {
          const mouseData = pointToData(ctx, ctx.mousePoint);
          if (mouseData) points.push(mouseData);
        }
        while (points.length < requiredPoints(previewType)) {
          points = points.concat(points);
        }
        renderOne({ type: previewType, points }, true);
      }
    }

    function hitTest(ctx, point) {
      const width = ctx.canvas.clientWidth;
      for (let index = ctx.drawings.length - 1; index >= 0; index -= 1) {
        const drawing = ctx.drawings[index];
        const points = drawing.points.map((p) => ({ x: timeCoord(ctx, p.time), y: priceCoord(ctx, p.price) })).filter((p) => p.x !== null && p.y !== null);
        if (!points.length) continue;
        if (drawing.type === 'hline') {
          if (Math.abs(point.y - points[0].y) <= 7) return index;
        } else if (drawing.type === 'rect') {
          const [a, b] = points;
          if (point.x >= Math.min(a.x, b.x) - 4 && point.x <= Math.max(a.x, b.x) + 4 && point.y >= Math.min(a.y, b.y) - 4 && point.y <= Math.max(a.y, b.y) + 4) return index;
        } else if (drawing.type === 'long' || drawing.type === 'short') {
          const [entry, stop, target] = points;
          if (!entry || !stop || !target) continue;
          const left = Math.min(entry.x, target.x) - 26;
          const right = Math.max(entry.x, target.x) + 26;
          if (point.x >= left && point.x <= right && point.y >= Math.min(entry.y, stop.y, target.y) && point.y <= Math.max(entry.y, stop.y, target.y)) return index;
        } else if (points.length >= 2) {
          const [a, b] = points;
          const dx = b.x - a.x;
          const dy = b.y - a.y;
          if (Math.abs(dx) < 0.01) { if (Math.abs(point.x - a.x) <= 7) return index; continue; }
          const slope = dy / dx;
          const projected = a.y + slope * (point.x - a.x);
          if (Math.abs(point.y - projected) <= 7 && point.x >= Math.min(a.x, b.x) - 6 && point.x <= width) return index;
        }
      }
      return -1;
    }

    async function load(ctx) {
      const token = (ctx.loadToken || 0) + 1;
      ctx.loadToken = token;
      ctx.loading = true;
      const stage = ctx.stage;
      // Reuse whichever status node the stage already holds: a failed load
      // renames it .chart-error, so looking only for .chart-loading used to
      // stack a fresh card on every retry while the old error card stayed.
      let message = $('.chart-loading, .chart-error', stage);
      if (!message) {
        message = document.createElement('div');
        stage.appendChild(message);
      }
      message.className = 'chart-loading';
      message.innerHTML = '<span class="job-spinner"></span>';
      if (ctx.chartDiv) ctx.chartDiv.style.opacity = '0.35';
      try {
        const payload = await api(urlFor(ctx.config));
        if (token !== ctx.loadToken) return;
        if (!payload.ok) throw new Error(payload.error || 'No chart data.');
        applyPayload(ctx, payload);
        $$('.chart-loading, .chart-error', stage).forEach((node) => node.remove());
        ctx.loading = false;
      } catch (err) {
        if (token !== ctx.loadToken) return;
        if (!message) {
          message = document.createElement('div');
          stage.appendChild(message);
        }
        message.className = 'chart-error';
        message.innerHTML = `<div><b>Chart unavailable.</b><br>${fmt.esc(err.message)}</div>`;
        ctx.loading = false;
      } finally {
        if (token === ctx.loadToken && ctx.chartDiv) ctx.chartDiv.style.opacity = '1';
      }
    }

    function setChartStyle(ctx, style) {
      if (!ctx || !ctx.chart) return;
      const allowed = ['candles', 'hollow', 'area'];
      ctx.chartStyle = allowed.includes(style) ? style : 'candles';
      const hollow = ctx.chartStyle === 'hollow';
      const area = ctx.chartStyle === 'area';
      // The bundled library only renders markers, price lines and the last-value
      // label of a *visible* series. Area Glow therefore keeps the candle series
      // visible with fully transparent bodies/wicks instead of hiding it, so
      // setup markers and the Phase-1/gate price lines stay on screen.
      ctx.candleSeries.applyOptions({
        visible: true,
        lastValueVisible: !area,
        upColor: hollow || area ? 'rgba(0,0,0,0)' : '#10b981',
        downColor: hollow || area ? 'rgba(0,0,0,0)' : '#f43f5e',
        borderVisible: hollow,
        borderUpColor: '#10b981',
        borderDownColor: '#f43f5e',
        wickUpColor: area ? 'rgba(0,0,0,0)' : '#10b981',
        wickDownColor: area ? 'rgba(0,0,0,0)' : '#f43f5e',
      });
      if (ctx.areaSeries) ctx.areaSeries.applyOptions({ visible: area });
    }

    function syncOverlayButtons(ctx) {
      if (!ctx || !ctx.toolbar) return;
      ['vwap', 'ema20', 'ema50', 'zones', 'volume'].forEach((key) => {
        const button = $(`[data-toggle="${key}"]`, ctx.toolbar);
        if (button) button.classList.toggle('active', Boolean(ctx.overlays && ctx.overlays[key]));
      });
    }

    function applyOverlays(ctx) {
      if (!ctx || !ctx.chart) return;
      const o = ctx.overlays || {};
      if (ctx.vwapSeries) ctx.vwapSeries.applyOptions({ visible: Boolean(o.vwap) });
      if (ctx.ema20Series) ctx.ema20Series.applyOptions({ visible: Boolean(o.ema20) });
      if (ctx.ema50Series) ctx.ema50Series.applyOptions({ visible: Boolean(o.ema50) });
      if (ctx.volumeSeries) ctx.volumeSeries.applyOptions({ visible: Boolean(o.volume) });
      // Reclaim the volume lane when the histogram is hidden, otherwise the
      // candles would float above a large empty band.
      try {
        ctx.chart.priceScale('right').applyOptions({
          scaleMargins: o.volume ? { top: 0.08, bottom: 0.22 } : { top: 0.08, bottom: 0.04 },
        });
      } catch (_) { /* layout is best-effort */ }
      ctx.showVwap = Boolean(o.vwap);
      ctx.showEma20 = Boolean(o.ema20);
      ctx.showEma50 = Boolean(o.ema50);
      ctx.showZones = Boolean(o.zones);
      syncOverlayButtons(ctx);
      ctx.redraw();
    }

    function applyChartThemeTo(ctx) {
      if (!ctx || !ctx.chart) return;
      const chartBg = cssVar('--chart-bg', 'rgba(0,0,0,0)');
      const textColor = cssVar('--text-muted', '#94a3b8');
      const gridColor = cssVar('--chart-grid', 'rgba(148,163,184,0.08)');
      const borderColor = cssVar('--card-border', 'rgba(255,255,255,0.12)');
      ctx.chart.applyOptions({
        layout: { background: { type: 'solid', color: chartBg }, textColor },
        grid: { vertLines: { color: gridColor }, horzLines: { color: gridColor } },
        rightPriceScale: { borderColor },
        timeScale: { borderColor },
      });
      ctx.redraw();
    }

    // Keep the user's zoom/pan across live payload refreshes. Logical ranges
    // are measured in bars, so when fresh bars land at the right edge the view
    // slides with them; a view panned back into history keeps the same candles.
    function captureView(ctx) {
      const meta = ctx && ctx.viewMeta;
      if (!meta || !meta.bars) return null;
      let range = null;
      try { range = ctx.chart.timeScale().getVisibleLogicalRange(); } catch (_) { range = null; }
      if (!range || !isFinite(range.from) || !isFinite(range.to) || range.to <= range.from) return null;
      return { range, bars: meta.bars, firstTime: meta.firstTime, lastTime: meta.lastTime };
    }

    function restoreView(ctx, candles, view) {
      const timeScale = ctx.chart.timeScale();
      if (!view || !candles.length) {
        timeScale.fitContent();
        return true;
      }
      // A full fit always starts at bar zero. Panning or zooming out moves the
      // left edge away from zero, so those views are preserved instead.
      const fittedAll = Math.abs(view.range.from) <= 0.5 && view.range.to >= view.bars - 1;
      if (fittedAll) {
        // The whole window was visible (the default view): keep it whole as
        // fresh bars arrive rather than cropping the left edge.
        timeScale.fitContent();
        return true;
      }
      const width = view.range.to - view.range.from;
      if (!(width > 0)) {
        timeScale.fitContent();
        return true;
      }
      // Map the old bar indices onto the new payload: bars are only ever added
      // at the right or pruned from the left, so locating the old last/first
      // bar gives the number of bars dropped from the left.
      const indexOf = new Map();
      candles.forEach((bar, index) => indexOf.set(String(bar.time), index));
      let dropped;
      const lastIndex = indexOf.get(String(view.lastTime));
      if (lastIndex !== undefined) dropped = (view.bars - 1) - lastIndex;
      else {
        const firstIndex = indexOf.get(String(view.firstTime));
        dropped = firstIndex === undefined ? null : firstIndex;
      }
      if (dropped === null || dropped < 0 || candles.length < view.bars) {
        timeScale.fitContent();
        return true;
      }
      const offset = view.range.to - (view.bars - 1);
      const pinnedRight = offset >= -Math.min(2, width * 0.25);
      const to = pinnedRight ? (candles.length - 1) + offset : view.range.to - dropped;
      const from = to - width;
      if (to < 0 || from > candles.length - 1) {
        // The candles that were on screen no longer exist in the payload.
        timeScale.fitContent();
        return true;
      }
      try {
        timeScale.setVisibleLogicalRange({ from, to });
      } catch (_) {
        timeScale.fitContent();
        return true;
      }
      return false;
    }

    // A setup focus overlays extra price lines, markers and a translucent
    // window on top of the normal payload without mutating it. Live polling and
    // replay stepping call applyPayload() constantly, so the overlay is
    // re-applied there instead of being lost on the next refresh.
    function removeFocusLines(ctx) {
      (ctx.focusLines || []).forEach((line) => {
        try { ctx.candleSeries.removePriceLine(line); } catch (_) { /* ignore */ }
      });
      ctx.focusLines = [];
    }

    function applyFocusOverlay(ctx) {
      if (!ctx || !ctx.candleSeries) return;
      removeFocusLines(ctx);
      const focus = ctx.focusState;
      if (!focus) {
        ctx.candleSeries.setMarkers((ctx.payload && ctx.payload.markers) || []);
        return;
      }
      (focus.levels || []).forEach((level) => {
        const price = Number(level.price);
        if (!isFinite(price)) return;
        try {
          ctx.focusLines.push(ctx.candleSeries.createPriceLine({
            price,
            color: level.color || '#38bdf8',
            lineWidth: level.lineWidth || 2,
            lineStyle: level.style === 'dashed' ? LWC.LineStyle.Dashed : LWC.LineStyle.Solid,
            axisLabelVisible: true,
            title: level.title || '',
          }));
        } catch (_) { /* price line is best-effort */ }
      });
      const base = (ctx.payload && ctx.payload.markers) || [];
      const seen = new Set();
      const merged = [];
      base.concat(focus.markers || []).forEach((marker) => {
        if (!marker || marker.time == null) return;
        const key = `${marker.time}|${marker.position || ''}|${marker.shape || ''}|${marker.text || ''}`;
        if (seen.has(key)) return;
        seen.add(key);
        merged.push(marker);
      });
      merged.sort((a, b) => Number(a.time) - Number(b.time));
      ctx.candleSeries.setMarkers(merged);
    }

    function setFocusRange(ctx, window) {
      const candles = (ctx.payload && ctx.payload.candles) || [];
      if (!candles.length || !window) return;
      const times = candles.map((bar) => Number(bar.time)).filter((time) => isFinite(time));
      if (!times.length) return;
      const from = Number(window.from);
      const to = Number(window.to);
      if (!isFinite(from) || !isFinite(to)) return;
      let start = 0;
      while (start < times.length && times[start] < from) start += 1;
      if (start >= times.length) start = times.length - 1;
      let end = times.length - 1;
      while (end > 0 && times[end] > to) end -= 1;
      if (end < start) end = start;
      // Leave breathing room on both sides so the setup's journey is readable.
      const fromIndex = Math.max(0, start - 3);
      const toIndex = Math.min(times.length - 1, end + 7);
      try {
        ctx.chart.timeScale().setVisibleLogicalRange({ from: fromIndex, to: toIndex });
      } catch (_) { /* ignore */ }
    }

    function focusSetupFor(el, focus) {
      const ctx = instances.get(el);
      if (!ctx || !ctx.chart || !focus) return null;
      const window = focus.window && isFinite(Number(focus.window.from)) && isFinite(Number(focus.window.to))
        ? { from: Number(focus.window.from), to: Number(focus.window.to) }
        : null;
      ctx.focusState = {
        levels: Array.isArray(focus.levels) ? focus.levels : [],
        markers: Array.isArray(focus.markers) ? focus.markers : [],
        window,
      };
      applyFocusOverlay(ctx);
      if (window) setFocusRange(ctx, window);
      ctx.redraw();
      return ctx;
    }

    function clearFocusFor(el) {
      const ctx = instances.get(el);
      if (!ctx || !ctx.chart) return null;
      ctx.focusState = null;
      applyFocusOverlay(ctx);
      ctx.redraw();
      return ctx;
    }

    function applyPayload(ctx, payload) {
      ctx.payload = payload;
      if (!ctx.chart) createChart(ctx);
      // Capture the viewport before the series are replaced. Only an explicit
      // fit request (first load, range/symbol switch) may reset it.
      const view = ctx.fitPending ? null : captureView(ctx);
      ctx.config.symbol = payload.symbol || ctx.config.symbol;
      ctx.config.unit = payload.unit || ctx.config.unit;
      ctx.config.interval = payload.interval || ctx.config.interval;
      syncDrawingKey(ctx);
      const candles = payload.candles || [];
      ctx.candleSeries.setData(candles);
      ctx.candleByTime = new Map(candles.map((bar) => [String(bar.time), bar]));
      if (ctx.areaSeries) ctx.areaSeries.setData(candles.map((bar) => ({ time: bar.time, value: bar.close })));
      if (payload.volume && payload.volume.length) ctx.volumeSeries.setData(payload.volume);
      else ctx.volumeSeries.setData([]);
      if (payload.vwap) ctx.vwapSeries.setData(payload.vwap);
      if (payload.ema20) ctx.ema20Series.setData(payload.ema20);
      if (payload.ema50) ctx.ema50Series.setData(payload.ema50);
      ctx.zoneLevels = payload.zoneLevels || payload.levels || [];
      removeFocusLines(ctx);
      (ctx.priceLines || []).forEach((line) => { try { ctx.candleSeries.removePriceLine(line); } catch (_) { /* ignore */ } });
      ctx.priceLines = ctx.config.priceLines === false ? [] : (payload.levels || []).map((level) => ctx.candleSeries.createPriceLine({
        price: Number(level.price),
        color: level.color || '#94a3b8',
        lineWidth: 1,
        lineStyle: level.style === 'dashed' ? LWC.LineStyle.Dashed : LWC.LineStyle.Solid,
        axisLabelVisible: true,
        title: level.title || '',
      }));
      ctx.candleSeries.setMarkers(payload.markers || []);
      applyFocusOverlay(ctx);
      setChartStyle(ctx, ctx.chartStyle || ctx.config.chartStyle || 'candles');
      // The server's vwap hint is advisory only: overlays start at the chart
      // defaults (zones on, everything else off) and follow the toolbar.
      if (ctx.config.vwap === true) ctx.overlays.vwap = true;
      applyOverlays(ctx);
      const didFit = restoreView(ctx, candles, view);
      ctx.viewMeta = {
        bars: candles.length,
        firstTime: candles.length ? String(candles[0].time) : null,
        lastTime: candles.length ? String(candles[candles.length - 1].time) : null,
      };
      ctx.fitPending = false;
      // Re-fit once layout has settled on first paint, but never after a live
      // refresh — otherwise the next tick would undo the user's zoom.
      const fitToken = (ctx.fitToken || 0) + 1;
      ctx.fitToken = fitToken;
      setTimeout(() => {
        if (!ctx.chart || ctx.fitToken !== fitToken) return;
        if (didFit) ctx.chart.timeScale().fitContent();
        sizeCanvas(ctx);
        drawOverlay(ctx);
      }, 30);
      const legend = $('.chart-legend', ctx.el);
      if (legend) {
        const meta = payload.meta || {};
        legend.innerHTML = `<span><b>${fmt.esc(payload.symbol)}</b> ${fmt.esc(payload.timeframe || '')}</span>` +
          `<span class="${meta.change_pct >= 0 ? 'pos' : 'neg'}">${fmt.price(meta.last)} · ${fmt.pct(meta.change_pct)}</span>` +
          `<span class="muted">H ${fmt.price(meta.high)} · L ${fmt.price(meta.low)} · ${meta.bars || 0} bars</span>`;
      }
      if (ctx.config.onHud) {
        const bars = payload.candles || [];
        if (bars.length) ctx.config.onHud(bars[bars.length - 1], payload);
      }
    }

    function syncDrawingKey(ctx) {
      const key = drawingKeyFor(ctx.config);
      if (ctx.drawingKey === key) return;
      ctx.drawingKey = key;
      ctx.drawings = [];
      ctx.pending = [];
      try {
        const raw = localStorage.getItem(key);
        if (raw) ctx.drawings = JSON.parse(raw) || [];
      } catch (_) {
        ctx.drawings = [];
      }
      ctx.redraw();
    }

    function mount(el, override) {
      if (!el) return null;
      let ctx = instances.get(el);
      if (ctx) {
        const nextSymbol = override && override.symbol ? override.symbol : ctx.config.symbol;
        const nextRange = override && override.range ? override.range : ctx.config.range;
        // Only a fresh range/symbol (or an explicit fit) may reset the viewport;
        // routine re-mounts from live polling must leave the zoom untouched.
        if (override && override.fit) ctx.fitPending = true;
        if (nextSymbol !== ctx.config.symbol || nextRange !== ctx.config.range) ctx.fitPending = true;
        Object.assign(ctx.config, override || {});
        if ('fit' in ctx.config) delete ctx.config.fit;
        if (override && override.overlays) ctx.overlays = Object.assign({}, ctx.overlays, override.overlays);
        if (override && override.chartStyle) ctx.chartStyle = override.chartStyle;
        syncDrawingKey(ctx);
        if (ctx.toolbar) ctx.toolbar.remove();
        ctx.toolbar = null;
        if (!ctx.config.minimal) {
          ctx.toolbar = buildToolbar(el, ctx);
          el.prepend(ctx.toolbar);
        }
        if (ctx.chart && override && override.height) {
          ctx.plotHeight = resolvedHeight(ctx);
          ctx.chart.applyOptions({ height: ctx.plotHeight });
        }
        ctx.syncToolbar();
        if (!ctx.config.minimal && !ctx.config.skipFetch && ctx.config.showReload !== false) load(ctx);
        return ctx;
      }
      ctx = makeContext(el);
      Object.assign(ctx.config, override || {});
      if (override && override.overlays) ctx.overlays = Object.assign({}, ctx.overlays, override.overlays);
      if (override && override.chartStyle) ctx.chartStyle = override.chartStyle;
      syncDrawingKey(ctx);
      if (!ctx.config.minimal) {
        ctx.toolbar = buildToolbar(el, ctx);
        el.appendChild(ctx.toolbar);
      }
      ctx.stage = document.createElement('div');
      ctx.stage.className = 'chart-stage';
      if (ctx.config.minimal) ctx.stage.style.height = '100%';
      el.appendChild(ctx.stage);
      if (!ctx.config.minimal) {
        const legend = document.createElement('div');
        legend.className = 'chart-legend';
        ctx.stage.appendChild(legend);
        const hint = document.createElement('div');
        hint.className = 'chart-hint';
        hint.textContent = 'Drag to pan · scroll to zoom · draw with the tools above · double-click the price scale to reset it.';
        el.appendChild(hint);
      }
      instances.set(el, ctx);
      createChart(ctx);
      ctx.syncToolbar();
      if (!ctx.config.minimal && !ctx.config.skipFetch && ctx.config.showReload !== false) load(ctx);
      if (!CandleChart._activated) CandleChart._activated = true;
      return ctx;
    }

    const canvasStyles = document.createElement('style');
    canvasStyles.textContent = `
      .chart-overlay { position: absolute; inset: 0; z-index: 2; pointer-events: none; }
      .chart-stage > div:first-child { position: relative; z-index: 1; }
      .chart-panel-mounted { min-height: 0; }
    `;
    document.head.appendChild(canvasStyles);

    function resizeAll() {
      all.forEach((ctx) => {
        if (!ctx.chart) return;
        ctx.plotHeight = resolvedHeight(ctx);
        ctx.chart.applyOptions({ width: ctx.stage.clientWidth || 600, height: ctx.plotHeight });
        sizeCanvas(ctx);
        drawOverlay(ctx);
      });
    }

    function activatePage(pageId) {
      const page = document.getElementById(`page-${pageId}`);
      if (!page) return;
      $$('[data-chart-symbol]', page).forEach((el) => {
        if (!instances.has(el)) mount(el);
      });
      $$('.chart-panel[data-direct-chart]', page).forEach((el) => {
        if (instances.has(el)) return;
        try {
          const payload = JSON.parse(el.dataset.directChart || 'null');
          if (payload) mountWithPayload(el, payload, el.dataset.directConfig ? JSON.parse(el.dataset.directConfig) : {});
        } catch (_) { /* ignore */ }
      });
    }

    function mountWithPayload(el, payload, config = {}) {
      const merged = Object.assign({ skipFetch: true, showReload: false }, config);
      if (payload) {
        if (payload.symbol) merged.symbol = payload.symbol;
        if (payload.unit) merged.unit = payload.unit;
        if (payload.interval) merged.interval = payload.interval;
      }
      const ctx = mount(el, merged);
      applyPayload(ctx, payload);
      return ctx;
    }

    function configure(el, config) {
      const ctx = instances.get(el);
      if (!ctx) return mount(el, config);
      const rangeChanged = Boolean(config.range && config.range !== ctx.config.range);
      const symbolChanged = Boolean(config.symbol && config.symbol !== ctx.config.symbol);
      if (config.fit || rangeChanged || symbolChanged) ctx.fitPending = true;
      Object.assign(ctx.config, config);
      if ('fit' in ctx.config) delete ctx.config.fit;
      syncDrawingKey(ctx);
      if (ctx.toolbar) ctx.toolbar.remove();
      ctx.toolbar = null;
      if (!ctx.config.minimal) {
        ctx.toolbar = buildToolbar(el, ctx);
        el.prepend(ctx.toolbar);
      }
      if (ctx.chart && config.height) {
        ctx.plotHeight = resolvedHeight(ctx);
        ctx.chart.applyOptions({ height: ctx.plotHeight });
      }
      ctx.syncToolbar();
      if (!ctx.config.minimal) load(ctx);
      return ctx;
    }

    function reload(el) {
      const ctx = instances.get(el);
      if (ctx) { ctx.loading = false; load(ctx); }
      return ctx;
    }

    function setStyleFor(el, style) {
      const ctx = instances.get(el);
      if (ctx) setChartStyle(ctx, style);
    }

    function setOverlayFor(el, key, enabled) {
      const ctx = instances.get(el);
      if (!ctx) return;
      ctx.overlays[key] = Boolean(enabled);
      applyOverlays(ctx);
    }

    function setDrawingToolFor(el, tool) {
      const ctx = instances.get(el);
      if (!ctx) return;
      ctx.eraseMode = false;
      ctx.pending = [];
      if (!tool || tool === 'cursor') Drawing.resetTool();
      else Drawing.select(tool === 'zone' ? 'rect' : tool);
      ctx.redraw();
    }

    function undoFor(el) {
      const ctx = instances.get(el);
      if (!ctx) return;
      ctx.drawings.pop();
      ctx.saveDrawings();
      ctx.redraw();
    }

    function clearFor(el) {
      const ctx = instances.get(el);
      if (!ctx) return;
      ctx.drawings = [];
      ctx.saveDrawings();
      ctx.redraw();
    }

    function pinStrikeFor(el, strike) {
      const ctx = instances.get(el);
      if (!ctx) return;
      const numeric = Number(strike);
      ctx.pinnedStrike = strike === null || strike === undefined || isNaNValue(strike) ? null : numeric;
      if (ctx.pinnedLine) {
        try { ctx.candleSeries.removePriceLine(ctx.pinnedLine); } catch (_) { /* ignore */ }
        ctx.pinnedLine = null;
      }
      ctx.redraw();
    }

    function isNaNValue(value) {
      return Number.isNaN(Number(value));
    }

    function resetViewFor(el) {
      const ctx = instances.get(el);
      if (!ctx || !ctx.chart) return;
      ctx.chart.timeScale().fitContent();
      ctx.redraw();
    }

    function applyThemeToAll() {
      all.forEach((ctx) => applyChartThemeTo(ctx));
    }

    return {
      mount,
      mountWithPayload,
      configure,
      reload,
      resizeAll,
      activatePage,
      setStyleFor,
      setOverlayFor,
      setDrawingToolFor,
      undoFor,
      clearFor,
      pinStrikeFor,
      resetViewFor,
      focusSetupFor,
      clearFocusFor,
      applyThemeToAll,
      instances,
    };
  })();

  const DeskCharts = {
    mount: (el, config) => CandleChart.mount(el, config),
    mountWithPayload: (el, payload, config) => CandleChart.mountWithPayload(el, payload, config),
    configure: (el, config) => CandleChart.configure(el, config),
    reload: (el) => CandleChart.reload(el),
    resizeAll: () => CandleChart.resizeAll(),
    activatePage: (id) => CandleChart.activatePage(id),
    setChartStyle: (el, style) => CandleChart.setStyleFor(el, style),
    setOverlay: (el, key, enabled) => CandleChart.setOverlayFor(el, key, enabled),
    setDrawingTool: (el, tool) => CandleChart.setDrawingToolFor(el, tool),
    undoDrawing: (el) => CandleChart.undoFor(el),
    clearDrawings: (el) => CandleChart.clearFor(el),
    pinStrike: (el, strike) => CandleChart.pinStrikeFor(el, strike),
    resetView: (el) => CandleChart.resetViewFor(el),
    focusSetup: (el, focus) => CandleChart.focusSetupFor(el, focus),
    clearFocus: (el) => CandleChart.clearFocusFor(el),
    instances: CandleChart.instances,
    applyThemeToAll: () => CandleChart.applyThemeToAll(),
    lineChart,
    barChart,
    renderMiniChartsIn,
    renderAllMiniCharts,
  };
  window.DeskCharts = DeskCharts;

  // ── Command Center ────────────────────────────────────────────────────
  function initCommandCenter() {
    const select = $('#ccChartSymbol');
    on(select, 'change', () => {
      const el = document.getElementById('ccChart');
      if (el && select.value) DeskCharts.mount(el, { symbol: select.value, range: 'today', cached: true });
    });
  }

  pageInit['command-center'] = initCommandCenter;

  // ── Boot ──────────────────────────────────────────────────────────────
  function boot() {
    bindSettings();
    $$('[data-chart-reload]').forEach((button) => {
      on(button, 'click', () => {
        const el = document.getElementById(button.dataset.chartReload);
        if (el) DeskCharts.reload(el);
      });
    });
    // Live clock
    const clock = $('#liveClock');
    if (clock) {
      const tick = () => {
        const now = new Date();
        clock.textContent = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}:${String(now.getSeconds()).padStart(2, '0')} IST`;
      };
      tick();
      setInterval(tick, 1000);
    }
    // Re-render line charts once fonts/layout settle.
    setTimeout(renderAllMiniCharts, 60);
    showPage(currentPage(), { push: false });
    renderMiniChartsIn(document);
  }

  // ── Market clock helper (NSE: Mon–Fri 09:15–15:30 IST) ────────────────
  function marketOpenNow() {
    const now = new Date();
    const day = now.getDay();
    if (day === 0 || day === 6) return false;
    const minutes = now.getHours() * 60 + now.getMinutes();
    return minutes >= 9 * 60 + 15 && minutes <= 15 * 60 + 30;
  }

  function beep() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const audio = new AudioCtx();
      const play = (freq, start, duration) => {
        const osc = audio.createOscillator();
        const gain = audio.createGain();
        osc.type = 'sine';
        osc.frequency.value = freq;
        gain.gain.setValueAtTime(0.0001, audio.currentTime + start);
        gain.gain.exponentialRampToValueAtTime(0.14, audio.currentTime + start + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + start + duration);
        osc.connect(gain).connect(audio.destination);
        osc.start(audio.currentTime + start);
        osc.stop(audio.currentTime + start + duration + 0.02);
      };
      play(880, 0, 0.12);
      play(1320, 0.16, 0.16);
      setTimeout(() => audio.close(), 700);
    } catch (_) { /* audio permission */ }
  }

  function downloadCsv(filename, headers, rows) {
    const escape = (value) => {
      const text = String(value ?? '');
      return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
    };
    const body = [headers.map(escape).join(',')]
      .concat(rows.map((row) => row.map(escape).join(',')))
      .join('\r\n');
    const blob = new Blob(['\ufeff' + body], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  }

  const Alerts = {
    results: (BOOT.scan && BOOT.scan.results) || [],
    scan: BOOT.scan || null,
    filter: 'All',
    search: '',
    running: false,
    lastScanAt: BOOT.scan && BOOT.scan.at ? new Date(BOOT.scan.at).getTime() : 0,
    timer: null,
  };

  function activeScanRows() {
    const query = Alerts.search.trim().toUpperCase();
    return Alerts.results.filter((row) => {
      const status = String(row.status || 'none');
      if (Alerts.filter === 'Actionable' && !['NEW', 'ARMED', 'already_alerted'].includes(status)) return false;
      if (Alerts.filter === 'NEW' && status !== 'NEW') return false;
      if (Alerts.filter === 'ARMED' && status !== 'ARMED') return false;
      if (Alerts.filter === 'MISSED' && status !== 'MISSED') return false;
      if (Alerts.filter === 'No signal' && status !== 'none') return false;
      if (Alerts.filter === 'Issues' && !['error', 'insufficient_data', 'no_candles'].includes(status)) return false;
      if (query && !String(row.symbol || '').toUpperCase().includes(query)) return false;
      return true;
    });
  }

  function scanRowHtml(row) {
    const side = row.side_meta ? `<span class="chip chip-${row.side_meta.css}">${fmt.esc(row.side_meta.label)}</span>` : '—';
    const tier = row.tier || 'neutral';
    const label = row.status_label || String(row.status || '').replace(/_/g, ' ').toUpperCase();
    return `<tr data-status="${fmt.esc(row.status || 'none')}" data-symbol="${fmt.esc(row.symbol || '')}">
      <td><b>${fmt.esc(row.symbol || '')}</b></td>
      <td class="muted">${fmt.esc(row.strategy_name || '')}</td>
      <td>${side}</td>
      <td class="num">${fmt.price(row.entry_price)}</td>
      <td class="num neg">${fmt.price(row.stop_loss)}</td>
      <td class="num pos">${fmt.price(row.tp1)}</td>
      <td class="num">${fmt.price(row.tp2)}</td>
      <td class="mono">${fmt.esc(row.rr || '—')}</td>
      <td class="num">${fmt.price(row.price)}</td>
      <td class="mono muted">${fmt.esc(String(row.candle_time || '—').slice(0, 19))}</td>
      <td><span class="chip chip-${tier}">${fmt.esc(label)}</span></td>
    </tr>`;
  }

  function renderScanResults(scan) {
    Alerts.scan = scan;
    Alerts.results = (scan && scan.results) || [];
    const counts = (scan && scan.counts) || {};
    const pills = $('#scanFilterPills');
    if (pills) {
      const values = {
        All: counts.total || 0,
        Actionable: counts.actionable || 0,
        NEW: counts.NEW || 0,
        ARMED: counts.ARMED || 0,
        MISSED: counts.MISSED || 0,
        'No signal': counts.none || 0,
        Issues: counts.issues || 0,
      };
      $$('[data-scan-filter]', pills).forEach((button) => {
        const b = button.querySelector('b');
        if (b) b.textContent = values[button.dataset.scanFilter] ?? 0;
      });
    }
    const rows = activeScanRows();
    const body = $('#scanResultsBody') || $('#scanResultsBody2');
    if (body) body.innerHTML = rows.map(scanRowHtml).join('');
    const table = $('#scanResultsTable') || $('#scanResultsTableLive');
    const wrap = table ? table.closest('.table-wrap') : null;
    const empty = $('#scanEmpty');
    if (rows.length) {
      if (wrap) wrap.classList.remove('hidden');
      if (empty) empty.classList.add('hidden');
    } else if (Alerts.results.length) {
      if (table) table.closest('.table-wrap').classList.add('hidden');
      if (empty) {
        empty.classList.remove('hidden');
        empty.innerHTML = '<div class="empty-state"><div class="empty-icon">🔎</div><div class="empty-title">No rows match this filter</div><div class="empty-sub">Change the status pill or clear the symbol search.</div></div>';
      }
    }
    const sub = $('#scanResultsSub');
    if (sub && scan) sub.textContent = `${counts.symbols || 0} stocks · ${counts.total || 0} evaluations · ${scan.elapsed || 0}s`;
    const foot = $('#scanResultsFoot') || $('#scanResultsFoot2');
    if (foot && scan) foot.textContent = `Data as of ${scan.at_display || scan.at || ''} · ${rows.length} shown of ${counts.total || 0} rows`;
    const exportBtn = $('#scanExportBtn');
    if (exportBtn) exportBtn.disabled = !Alerts.results.length;
    const scanMeta = $('.scan-meta');
    if (scanMeta && scan) {
      const first = scanMeta.querySelector('.sm-chip');
      if (first) first.textContent = `🕘 Last scan ${scan.at_display || scan.at || ''}`;
    }
    const picker = $('#alertChartPicker');
    if (picker) {
      const symbols = [...new Set(Alerts.results.map((row) => row.symbol).filter(Boolean))];
      const current = picker.value;
      picker.innerHTML = symbols.map((symbol) => `<option value="${fmt.esc(symbol)}">${fmt.esc(symbol)}</option>`).join('');
      if (symbols.includes(current)) picker.value = current;
      else if (symbols.length) picker.value = symbols[0];
    }
    Alerts.lastScanAt = scan && scan.at ? new Date(scan.at).getTime() : Date.now();
    const firstSignaled = Alerts.results.find((row) => row.side || ['NEW', 'ARMED'].includes(row.status));
    if (firstSignaled) updateAlertChart(firstSignaled.symbol);
  }

  function updateAlertChart(symbol) {
    const el = document.getElementById('alertChart');
    if (!el) return;
    const picker = $('#alertChartPicker');
    if (picker && symbol && Array.from(picker.options).some((option) => option.value === symbol)) picker.value = symbol;
    const row = Alerts.results.find((item) => item.symbol === symbol && (item.side || item.entry_price))
      || Alerts.results.find((item) => item.symbol === symbol);
    const label = document.getElementById('alertChartSymbol');
    if (label) label.textContent = symbol || '—';
    const config = {
      symbol: symbol || el.dataset.chartSymbol || 'RELIANCE',
      unit: BOOT.settings.unit || 'minutes',
      interval: BOOT.settings.interval || 5,
      strategy: row ? row.strategy : (BOOT.settings.engine || ''),
      levels: row ? {
        entry: row.entry_price, sl: row.stop_loss, tp1: row.tp1, tp2: row.tp2,
      } : {},
      side: row ? row.side : '',
      candleTime: row ? row.candle_time : '',
      range: 'today',
    };
    if (window.DeskCharts && document.getElementById('page-alerts').classList.contains('is-active')) {
      DeskCharts.mount(el, config);
    } else {
      el.dataset.chartSymbol = config.symbol;
      el.dataset.chartStrategy = config.strategy;
      el.dataset.chartRange = config.range;
    }
  }

  async function runScan({ auto = false } = {}) {
    if (Alerts.running) return;
    Alerts.running = true;
    const buttons = [$('#scanNowBtn')];
    buttons.forEach((button) => { if (button) button.disabled = true; });
    const progress = $('#scanProgress');
    if (progress) progress.hidden = false;
    const log = $('#scanLog');
    if (log) log.innerHTML = '';
    const onProgress = bindProgress('scanProgress', 'scanBar', 'scanPct', 'scanMessage', 'scanLog');
    try {
      const job = await startJob('/api/scan', {});
      await pollJob(job.id, { onProgress });
      const latest = await api('/api/scan/latest');
      if (latest.scan) renderScanResults(latest.scan);
      const added = latest.scan ? latest.scan.alerts_added || 0 : 0;
      if (added) {
        toast(`${added} new alert${added === 1 ? '' : 's'} logged to the journal.`, 'success');
        if (BOOT.settings.alerts_sound) beep();
      } else {
        toast(auto ? 'Auto-scan complete — no new alerts.' : 'Scan complete — no new alerts.', 'info');
      }
      if (progress) progress.hidden = true;
    } catch (err) {
      toast(err.message, 'error', 8000);
      const message = $('#scanMessage');
      if (message) message.textContent = `Scan failed: ${err.message}`;
    } finally {
      Alerts.running = false;
      buttons.forEach((button) => { if (button) button.disabled = false; });
    }
  }

  function startAutoScan() {
    if (Alerts.timer) clearInterval(Alerts.timer);
    Alerts.timer = setInterval(() => {
      if (!BOOT.settings.alerts_auto_refresh) return;
      if (currentPage() !== 'alerts') return;
      if (document.visibilityState !== 'visible') return;
      if (!(BOOT.settings.alerts_override_hours || marketOpenNow())) return;
      const every = Math.max(1, Number(BOOT.settings.alerts_refresh_minutes) || 5) * 60000;
      if (Date.now() - Alerts.lastScanAt < every) return;
      runScan({ auto: true });
    }, 30000);
  }

  function initAlerts() {
    on($('#scanNowBtn'), 'click', () => runScan());
    $$('[data-trigger-scan]').forEach((button) => on(button, 'click', () => runScan()));

    // Scan settings
    const panel = $('#scanSettings');
    if (panel) {
      on($('#scanSettingsBtn'), 'click', () => { panel.hidden = !panel.hidden; });
      on($('#scanSettingsClose'), 'click', () => { panel.hidden = true; });
      on($('#scanSettingsSave'), 'click', async () => {
        const patch = {
          alerts_auto_refresh: $('#setAutoRefresh').checked,
          alerts_sound: $('#setSound').checked,
          alerts_override_hours: $('#setOverrideHours').checked,
          alerts_refresh_minutes: Number($('#setRefreshMinutes').value) || 5,
        };
        const data = await saveSettings(patch, { reload: false });
        if (data) {
          BOOT.settings = data.settings;
          panel.hidden = true;
          toast('Scan settings saved.', 'success');
        }
      });
    }

    // Filter pills + search
    on($('#scanFilterPills'), 'click', (event) => {
      const button = event.target.closest('[data-scan-filter]');
      if (!button) return;
      Alerts.filter = button.dataset.scanFilter;
      $$('[data-scan-filter]').forEach((item) => item.classList.toggle('active', item === button));
      renderScanResults(Alerts.scan);
    });
    on($('#scanSearch'), 'input', (event) => {
      Alerts.search = event.target.value;
      renderScanResults(Alerts.scan);
    });

    // Symbol picker + chart reload
    const picker = $('#alertChartPicker');
    on(picker, 'change', () => updateAlertChart(picker.value));

    // Export
    on($('#scanExportBtn'), 'click', () => {
      const rows = activeScanRows();
      if (!rows.length) { toast('No scan rows to export.', 'warn'); return; }
      downloadCsv(
        `alerts_${new Date().toISOString().slice(0, 10)}.csv`,
        ['Symbol', 'Signal', 'Entry', 'Stop Loss', 'TP1', 'TP2', 'R:R', 'Current', 'Candle Time', 'Status', 'Strategy'],
        rows.map((row) => [row.symbol, row.side, row.entry_price, row.stop_loss, row.tp1, row.tp2, row.rr, row.price, row.candle_time, row.status_label || row.status, row.strategy_name]),
      );
    });

    // Watchlist controls
    on($('#watchlistAddBtn'), 'click', async () => {
      const input = $('#watchlistInput');
      const symbols = (input.value || '').trim();
      if (!symbols) { toast('Enter at least one symbol.', 'warn'); return; }
      const data = await api('/api/watchlist/add', { method: 'POST', body: { symbols } });
      if (data.added && data.added.length) {
        toast(`Added ${data.added.join(', ')}.${data.skipped && data.skipped.length ? ` Skipped ${data.skipped.length} (limit).` : ''}`, 'success');
        setTimeout(() => location.reload(), 550);
      } else {
        toast('Watchlist is full or those symbols already exist.', 'warn');
      }
    });
    on($('#removeSymbolsBtn'), 'click', async () => {
      const select = $('#removeSymbols');
      const symbols = Array.from(select.selectedOptions || []).map((option) => option.value);
      if (!symbols.length) { toast('Select symbols to remove.', 'warn'); return; }
      await api('/api/watchlist/remove', { method: 'POST', body: { symbols } });
      toast(`Removed ${symbols.join(', ')}.`, 'success');
      setTimeout(() => location.reload(), 450);
    });
    on($('#clearWatchlistBtn'), 'click', async () => {
      if (!window.confirm('Clear the entire watchlist?')) return;
      await api('/api/watchlist/clear', { method: 'POST', body: {} });
      location.reload();
    });
    on($('#manualKeyBtn'), 'click', async () => {
      const symbol = $('#manualKeySymbol')?.value;
      const key = ($('#manualKeyValue')?.value || '').trim();
      if (!symbol || !key) { toast('Pick a symbol and paste its instrument key.', 'warn'); return; }
      await api('/api/watchlist/manual-key', { method: 'POST', body: { symbol, key } });
      toast(`Mapped ${symbol} → ${key}.`, 'success');
      setTimeout(() => location.reload(), 450);
    });

    // Chartink sync / undo / dismiss
    on($('#chartinkBtn'), 'click', async () => {
      const button = $('#chartinkBtn');
      if (button) { button.disabled = true; button.textContent = '⇄ Syncing…'; }
      try {
        const data = await api('/api/watchlist/chartink', { method: 'POST', body: {} });
        toast(`Chartink replaced the watchlist with ${data.watchlist.length} symbols.`, 'success');
        setTimeout(() => location.reload(), 700);
      } catch (err) {
        toast(`Chartink sync failed: ${err.message}`, 'error', 9000);
      } finally {
        if (button) { button.disabled = false; button.textContent = '⇄ Chartink'; }
      }
    });
    on($('#chartinkUndoBtn'), 'click', async () => {
      await api('/api/watchlist/undo', { method: 'POST', body: {} });
      toast('Watchlist restored.', 'success');
      setTimeout(() => location.reload(), 450);
    });
    on($('#chartinkDismissBtn'), 'click', async () => {
      const banner = $('#chartinkBanner');
      if (banner) banner.classList.add('hidden');
      try { await api('/api/watchlist/chartink/dismiss', { method: 'POST', body: {} }); } catch (_) { /* optional */ }
    });

    // Alert history
    on($('#clearHistoryBtn'), 'click', async () => {
      if (!window.confirm('Clear persisted alert history?')) return;
      await api('/api/alerts/history/clear', { method: 'POST', body: {} });
      toast('Alert history cleared.', 'success');
      setTimeout(() => location.reload(), 450);
    });

    startAutoScan();
    // Initial scan chart gets the best row for the default symbol.
    const pickerEl = $('#alertChartPicker');
    if (pickerEl && pickerEl.value) updateAlertChart(pickerEl.value);
  }

  pageInit.alerts = initAlerts;

  // ── Today's P&L ───────────────────────────────────────────────────────
  const PnL = { filter: 'All hits', search: '' };

  function filterHits() {
    const table = $('#hitTable');
    if (!table) return;
    const query = PnL.search.trim().toUpperCase();
    $$('tbody tr', table).forEach((row) => {
      const kind = row.dataset.hitKind || '';
      const symbol = (row.dataset.symbol || '').toUpperCase();
      let visible = true;
      if (PnL.filter === 'Take profit' && kind === 'SL') visible = false;
      if (PnL.filter === 'Stop loss' && kind !== 'SL') visible = false;
      if (query && !symbol.includes(query)) visible = false;
      row.classList.toggle('row-hidden', !visible);
    });
  }

  async function pnlSync(day) {
    if (!day) return;
    showDock('Syncing session');
    try {
      const job = await startJob('/api/pnl/sync', { day });
      await pollJob(job.id, {
        onProgress: updateDock,
        onDone: () => { $('#jobDockMessage').textContent = 'Journal settled.'; },
      });
      toast('Session rebuilt and settled.', 'success');
      setTimeout(() => location.reload(), 700);
    } catch (err) {
      hideDock(0);
      toast(`Sync failed: ${err.message}`, 'error', 8000);
    }
  }

  function dossierHtml(data) {
    const view = data.view || {};
    const pnlClass = fmt.tone(view.total);
    const path = data.path || { markers: [] };
    const markers = (path.markers || []).map((marker) => {
      if (marker.pct === null || marker.pct === undefined) return '';
      return `<span class="path-mark" style="left:${Math.max(0, Math.min(100, marker.pct))}%;background:${marker.color}" title="${fmt.esc(marker.label)} ${fmt.price(marker.value)}"></span>`;
    }).join('');
    const facts = (data.facts || []).map((fact) => `<div class="fact"><span>${fmt.esc(fact.label)}</span><b>${fmt.esc(fact.value ?? '—')}</b></div>`).join('');
    const roles = (data.book_roles || []).map((role) => {
      const css = { ACTIVE: 'new', DUPLICATE: 'missed', CONFIRM: 'armed' }[role.role] || 'neutral';
      return `<span class="chip chip-${css}">${fmt.esc(role.letter)} · ${fmt.esc(role.role)}</span>`;
    }).join('');
    return `
      <div class="bt-head">
        <div>
          <h2>${fmt.esc(data.symbol)} · ${fmt.esc(data.side || '')}</h2>
          <p class="panel-sub">${fmt.esc(data.strategy_name)} · ${fmt.esc(data.session)} · ${fmt.esc(data.kind_label)}</p>
        </div>
        <div class="dossier-pnl ${pnlClass}">${fmt.money(view.total, 0, true)} <small class="muted">${fmt.pct(view.return_pct)}</small></div>
      </div>
      <div class="path-track">
        ${markers}
        ${path.mfe_pct !== null && path.mfe_pct !== undefined ? `<span class="path-band" style="left:${Math.max(0, Math.min(100, Math.min(path.mae_pct ?? 0, path.mfe_pct)))}%;width:${Math.abs(Math.max(0, Math.min(100, path.mfe_pct)) - Math.max(0, Math.min(100, path.mae_pct ?? 0)))}%"></span>` : ''}
      </div>
      <div class="path-legend">${(path.markers || []).map((marker) => `<span><i style="background:${marker.color}"></i>${fmt.esc(marker.label)} ${fmt.price(marker.value)}</span>`).join('')}</div>
      <div class="dossier-grid" style="margin-top:12px">
        <div>
          <div class="chart-panel" id="dossierChart"></div>
        </div>
        <div>
          <div class="panel" style="padding:12px">
            <div class="panel-head"><div><h3 class="panel-title">Facts</h3><p class="panel-sub">Everything the ledger hides</p></div></div>
            <div class="dossier-facts">${facts}</div>
            <h3 class="sub-head">Setup-book roles</h3>
            <div class="role-chips">${roles}</div>
            ${data.peers && data.peers.length ? `<h3 class="sub-head">Same-candle engines</h3><p class="muted" style="font-size:0.74rem">${data.peers.map(fmt.esc).join(' · ')}</p>` : ''}
          </div>
        </div>
      </div>`;
  }

  async function openDossier(entryId) {
    if (!entryId) return;
    openModal({
      title: '🔎 Loading trade dossier',
      sub: 'Building the session chart, facts and setup-book roles…',
      body: '<div class="chart-loading"><span class="job-spinner"></span>Loading the setup…</div>',
      wide: true,
    });
    try {
      const charges = document.querySelector('#page-pnl .seg-btn.active')?.textContent.includes('Net') ? '1' : '0';
      const data = await api(`/api/pnl/trade/${encodeURIComponent(entryId)}?charges=${charges}`);
      if (!data.ok) throw new Error(data.error || 'Trade not found.');
      openModal({
        title: `🔎 ${fmt.esc(data.symbol)} trade dossier`,
        sub: `${fmt.esc(data.strategy_name)} · ${fmt.esc(data.session)} · hypothetical research trade`,
        body: dossierHtml(data),
        wide: true,
      });
      if (data.chart && data.chart.ok) {
        DeskCharts.mountWithPayload($('#dossierChart'), data.chart, { height: 420, showDrawings: true });
      } else {
        $('#dossierChart').innerHTML = `<div class="chart-error">${fmt.esc((data.chart && data.chart.error) || 'No chart data.')}</div>`;
      }
    } catch (err) {
      openModal({
        title: 'Trade dossier',
        sub: 'The setup could not be loaded.',
        body: `<div class="chart-error">${fmt.esc(err.message)}</div>`,
        wide: true,
      });
      toast(err.message, 'error', 7000);
    }
  }

  function initPnl() {
    on($('#hitFilterPills'), 'click', (event) => {
      const button = event.target.closest('[data-hit-filter]');
      if (!button) return;
      PnL.filter = button.dataset.hitFilter;
      $$('[data-hit-filter]').forEach((item) => item.classList.toggle('active', item === button));
      filterHits();
    });
    on($('#hitSearch'), 'input', (event) => {
      PnL.search = event.target.value;
      filterHits();
    });
    $$('[data-pnl-sync]').forEach((button) => on(button, 'click', () => pnlSync(button.dataset.pnlSync)));
    document.addEventListener('click', (event) => {
      const button = event.target.closest('[data-dossier]');
      if (!button) return;
      openDossier(button.dataset.dossier);
    });
  }

  pageInit.pnl = initPnl;

  // ── Journal ───────────────────────────────────────────────────────────
  function initJournal() {
    const preset = $('#journalPreset');
    const customDates = $('#journalCustomDates');
    on(preset, 'change', () => {
      if (customDates) customDates.classList.toggle('hidden', preset.value !== 'Custom');
    });

    on($('#journalApplyFilters'), 'click', async () => {
      const notionalInput = $('#journalNotional');
      if (notionalInput) {
        try { await api('/api/settings', { method: 'POST', body: { notional: Number(notionalInput.value) || 25000 } }); } catch (_) { /* non-fatal */ }
      }
      const params = new URLSearchParams({ page: 'journal', preset: preset.value });
      const strategy = $('select[name="strategy"]');
      if (strategy) params.set('strategy', strategy.value);
      const outcome = $('#journalOutcome');
      if (outcome) params.set('outcome', outcome.value);
      const search = $('#journalSearch');
      if (search && search.value) params.set('search', search.value);
      if (preset.value === 'Custom') {
        const from = $('input[name="from"]');
        const to = $('input[name="to"]');
        if (from) params.set('from', from.value);
        if (to) params.set('to', to.value);
      }
      location.href = `/?${params.toString()}`;
    });

    on($('#journalSyncBtn'), 'click', async () => {
      const dates = (parseScript('journalSyncDates')) || [];
      if (!dates.length) { toast('No weekdays to sync in this range.', 'warn'); return; }
      const button = $('#journalSyncBtn');
      if (button) button.disabled = true;
      try {
        const notionalInput = $('#journalNotional');
        if (notionalInput) await api('/api/settings', { method: 'POST', body: { notional: Number(notionalInput.value) || 25000 } });
        const onProgress = bindProgress('journalProgress', 'journalBar', 'journalPct', 'journalMessage', 'journalLog');
        const job = await startJob('/api/journal/sync', { dates });
        await pollJob(job.id, { onProgress });
        toast('Journal rebuilt and settled.', 'success');
        setTimeout(() => location.reload(), 650);
      } catch (err) {
        toast(err.message, 'error', 9000);
        if (button) button.disabled = false;
      }
    });

    const confirm = $('#journalClearConfirm');
    const clear = $('#journalClearBtn');
    on(confirm, 'change', () => { if (clear) clear.disabled = !confirm.checked; });
    on(clear, 'click', async () => {
      if (!confirm.checked) return;
      if (!window.confirm('Delete every journal entry? This cannot be undone.')) return;
      await api('/api/journal/clear', { method: 'POST', body: {} });
      toast('Trade journal cleared.', 'success');
      setTimeout(() => location.reload(), 450);
    });
  }

  pageInit.journal = initJournal;

  // ── Backtest ──────────────────────────────────────────────────────────
  const Backtest = { running: false, result: null };

  function metricHtml(label, value, delta, tone, icon) {
    return `<div class="kpi tone-${tone || 'flat'}">
      <div class="kpi-head"><span class="kpi-label">${fmt.esc(label)}</span><span class="kpi-icon">${icon || ''}</span></div>
      <div class="kpi-value">${value}</div>
      <div class="kpi-delta">${fmt.esc(delta || ' ')}</div>
    </div>`;
  }

  function renderBacktest(result) {
    Backtest.result = result;
    const host = $('#btResults');
    if (!host) return;
    const empty = $('#btEmpty');
    if (empty) empty.hidden = true;
    host.hidden = false;
    const m = result.metrics || {};
    const trades = result.trades || [];
    const equity = result.equity_curve || [];
    const pf = m.profit_factor === 'inf' || m.profit_factor === Infinity ? '∞' : (m.profit_factor ?? '—');
    const metrics = [
      metricHtml('Total trades', m.trades ?? trades.length, `${result.candles || 0} candles`, 'blue', '📋'),
      metricHtml('Win rate', `${m.win_rate_pct ?? 0}%`, `${m.wins ?? 0} winners`, (m.win_rate_pct || 0) >= 50 ? 'pos' : 'neg', '🎯'),
      metricHtml('Total P&L', fmt.money(m.total_pnl, 0, true), `${m.total_return_pct ?? 0}% return`, fmt.tone(m.total_pnl), '💰'),
      metricHtml('Max drawdown', `${m.max_drawdown_pct ?? 0}%`, 'closed-trade equity', 'neg', '📉'),
      metricHtml('Avg win', fmt.money(m.avg_win, 0, true), `${m.sum_wins ? fmt.money(m.sum_wins, 0) : ''}`, 'pos', '✅'),
      metricHtml('Avg loss', fmt.money(m.avg_loss, 0, true), `${m.sum_losses ? fmt.money(m.sum_losses, 0) : ''}`, 'neg', '❌'),
      metricHtml('Profit factor', String(pf), 'gross win / gross loss', 'violet', '⚖️'),
      metricHtml('Source', result.source === 'cache' ? 'Local cache' : 'Live Upstox', `${result.from || ''} → ${result.to || ''}`, 'cyan', '🗃️'),
    ].join('');

    let rows = '';
    let tiers = '';
    trades.forEach((trade, index) => {
      const net = Number(trade.net_pnl) || 0;
      const reason = String(trade.reason || '').toUpperCase();
      const tier = reason.includes('TP2') ? 'tp2' : reason.includes('TP1') ? 'tp1' : reason.includes('SL') ? 'sl' : net > 0 ? 'profit' : net < 0 ? 'loss' : 'flat';
      const entry = String(trade.entry_time || '').replace('T', ' ').slice(0, 16);
      const exit = String(trade.exit_time || '').replace('T', ' ').slice(0, 16);
      rows += `<tr>
        <td class="mono muted">${index + 1}</td>
        <td class="mono">${fmt.esc(entry)}</td>
        <td><span class="chip chip-${String(trade.direction || 'BUY').toUpperCase() === 'SELL' ? 'sell' : 'buy'}">${fmt.esc(String(trade.direction || 'BUY').toUpperCase())}</span></td>
        <td class="num">${fmt.price(trade.entry_price)}</td>
        <td class="mono">${fmt.esc(exit)}</td>
        <td class="num">${fmt.price(trade.exit_price)}</td>
        <td class="num">${trade.qty ?? ''}</td>
        <td class="num ${fmt.tone(trade.gross_pnl)}">${fmt.money(trade.gross_pnl, 0, true)}</td>
        <td class="num">${fmt.money(trade.costs, 0)}</td>
        <td class="num ${fmt.tone(net)}">${fmt.money(net, 0, true)}</td>
        <td><span class="chip chip-${tier}">${fmt.esc(String(trade.reason || '—').replace(/_/g, ' '))}</span></td>
      </tr>`;
    });

    const labels = equity.map((_, index) => `#${index}`);
    host.innerHTML = `
      <div class="panel">
        <div class="bt-head">
          <div>
            <h2>📊 Backtest results · <span class="accent">${fmt.esc(result.symbol)}</span></h2>
            <p class="panel-sub">${fmt.esc(result.strategy_name)} · ${result.source === 'cache' ? 'local disk cache' : 'live Upstox candles'} · ${fmt.num(result.candles)} candles simulated</p>
          </div>
          <div class="row-actions">
            <button class="btn btn-sm" type="button" id="btDownload">⬇ Download trades CSV</button>
            <button class="btn btn-sm" type="button" id="btClear">🧹 Clear results</button>
          </div>
        </div>
        <div class="bt-metrics">${metrics}</div>
        <p class="hint">${fmt.esc(m.cost_note || '')} ${fmt.esc(m.drawdown_note || '')}</p>
        <div class="bt-charts">
          <div>
            <h3 class="sub-head">📈 Equity curve</h3>
            <div class="mini-chart" id="btEquity" data-height="230"></div>
          </div>
          <div>
            <h3 class="sub-head">📉 Drawdown profile</h3>
            <div class="mini-chart" id="btDrawdown" data-height="230"></div>
          </div>
        </div>
        <h3 class="sub-head">💵 Per-trade net P&L</h3>
        <div class="mini-chart" id="btTradeBars" data-height="190"></div>
        <h3 class="sub-head">📋 Trade log</h3>
        <div class="table-wrap tall">
          <table class="data-table">
            <thead><tr><th>#</th><th>Entry time</th><th>Dir</th><th class="num">Entry</th><th>Exit time</th><th class="num">Exit</th><th class="num">Qty</th><th class="num">Gross</th><th class="num">Costs</th><th class="num">Net P&amp;L</th><th>Exit reason</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="11" class="muted">No trades in this run.</td></tr>'}</tbody>
          </table>
        </div>
      </div>`;
    if (equity.length > 1) {
      const dd = [];
      let peak = equity[0];
      equity.forEach((value) => {
        peak = Math.max(peak, value);
        dd.push(peak ? ((value - peak) / peak) * 100 : 0);
      });
      DeskCharts.lineChart($('#btEquity'), { labels, values: equity }, { height: 230, color: 'auto' });
      DeskCharts.lineChart($('#btDrawdown'), { labels, values: dd }, { height: 230, color: '#f43f5e' });
      DeskCharts.barChart($('#btTradeBars'), { labels: trades.map((_, index) => `#${index + 1}`), values: trades.map((trade) => Number(trade.net_pnl) || 0) }, { height: 190 });
    }
    on($('#btDownload'), 'click', () => {
      const headers = ['#', 'Entry Time', 'Direction', 'Entry', 'Exit Time', 'Exit', 'Qty', 'Gross', 'Costs', 'Net P&L', 'Exit Reason'];
      const data = trades.map((trade, index) => [index + 1, trade.entry_time, trade.direction, trade.entry_price, trade.exit_time, trade.exit_price, trade.qty, trade.gross_pnl, trade.costs, trade.net_pnl, trade.reason]);
      downloadCsv(`${result.symbol}_${result.strategy}_trades.csv`, headers, data);
    });
    on($('#btClear'), 'click', () => {
      host.hidden = true;
      host.innerHTML = '';
      Backtest.result = null;
      if (empty) empty.hidden = false;
    });
  }

  async function runBacktest(payload, sourceLabel) {
    if (Backtest.running) return;
    Backtest.running = true;
    const buttons = [$('#btRun'), $('#btRunCached')];
    buttons.forEach((button) => { if (button) button.disabled = true; });
    const log = $('#btLog');
    if (log) log.innerHTML = '';
    const progress = $('#btProgress');
    if (progress) progress.hidden = false;
    const onProgress = bindProgress('btProgress', 'btBar', 'btPct', 'btMessage', 'btLog');
    const empty = $('#btEmpty');
    if (empty) empty.hidden = true;
    try {
      const job = await startJob('/api/backtest', payload);
      const done = await pollJob(job.id, { onProgress });
      renderBacktest(done.result);
      toast(`Backtest complete · ${done.result.metrics.trades || 0} trades.`, 'success');
      if (progress) progress.hidden = true;
    } catch (err) {
      toast(err.message, 'error', 9000);
      const message = $('#btMessage');
      if (message) message.textContent = `Backtest failed: ${err.message}`;
    } finally {
      Backtest.running = false;
      buttons.forEach((button) => { if (button) button.disabled = false; });
    }
  }

  function initBacktest() {
    on($('#btRunCached'), 'click', () => {
      const symbol = $('#btCacheSymbol')?.value;
      if (!symbol) { toast('No cached symbol selected.', 'warn'); return; }
      runBacktest({
        symbol,
        strategy: BOOT.settings.engine,
        unit: BOOT.settings.unit,
        interval: BOOT.settings.interval,
        capital: Number($('#btCacheCapital')?.value) || 100000,
        qty: 10,
        use_cache: true,
      });
    });
    on($('#btForm'), 'submit', (event) => {
      event.preventDefault();
      const payload = {
        symbol: ($('#btSymbol')?.value || '').trim().toUpperCase(),
        manual_key: ($('#btManualKey')?.value || '').trim(),
        from: $('#btFrom')?.value,
        to: $('#btTo')?.value,
        capital: Number($('#btCapital')?.value) || 100000,
        qty: Number($('#btQty')?.value) || 10,
        no_cache: Boolean($('#btNoCache')?.checked),
        strategy: BOOT.settings.engine,
        unit: BOOT.settings.unit,
        interval: BOOT.settings.interval,
      };
      if (!payload.symbol) { toast('Enter a symbol.', 'warn'); return; }
      runBacktest(payload);
    });
  }

  pageInit.backtest = initBacktest;

  // ── API monitor ───────────────────────────────────────────────────────
  const ApiMonitor = { filterType: 'All', filterSymbol: 'All' };

  function apiFilterRows() {
    const table = $('#apiCallsTable');
    if (!table) return;
    $$('tbody tr', table).forEach((row) => {
      const typeOk = ApiMonitor.filterType === 'All' || row.dataset.type === ApiMonitor.filterType;
      const symbolOk = ApiMonitor.filterSymbol === 'All' || row.dataset.symbol === ApiMonitor.filterSymbol;
      row.classList.toggle('row-hidden', !(typeOk && symbolOk));
    });
  }

  function datasetHtml(data) {
    if (!data.ok) return `<p class="muted">${fmt.esc(data.error || 'Dataset unavailable.')}</p>`;
    const summary = data.summary || {};
    const audit = data.audit || {};
    const rows = (data.rows || []).map((row) => `<tr>${(data.columns || []).map((column) => `<td class="mono">${fmt.esc(row[column] ?? '')}</td>`).join('')}</tr>`).join('');
    return `
      <div class="dataset-summary">
        ${metricHtml('Rows', fmt.num(summary.rows), data.source, 'blue', '🧮')}
        ${metricHtml('Latest close', fmt.price(summary.latest_close), '', 'pos', '💰')}
        ${metricHtml('Range', `${fmt.price(summary.low)} – ${fmt.price(summary.high)}`, '', 'gold', '📏')}
        ${metricHtml('From', summary.from || 'N/A', '', 'cyan', '📅')}
        ${metricHtml('To', summary.to || 'N/A', '', 'violet', '📅')}
      </div>
      <div class="dataset-audit">
        <span class="chip chip-${audit.nulls ? 'sl' : 'profit'}">Nulls ${audit.nulls}</span>
        <span class="chip chip-${audit.duplicates ? 'sl' : 'profit'}">Duplicate TS ${audit.duplicates}</span>
        <span class="chip chip-open">${fmt.esc(audit.timezone || 'IST')}</span>
        <span class="chip chip-${audit.sorted ? 'profit' : 'sl'}">Sorted ${audit.sorted ? 'yes' : 'no'}</span>
        <button class="btn btn-sm" type="button" id="datasetFullBtn">${data.full ? 'Show head & tail' : 'Show all rows'}</button>
      </div>
      ${data.truncated ? '<p class="preview-note">Full view is capped to the first and last 1,000 rows; the CSV cache on disk keeps everything.</p>' : ''}
      <h3 class="sub-head">📈 Close price trend</h3>
      <div class="mini-chart" id="datasetTrend" data-height="220"></div>
      <div class="table-wrap" style="margin-top:10px"><table class="data-table compact-table"><thead><tr>${(data.columns || []).map((column) => `<th>${fmt.esc(column)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`;
  }

  async function loadDataset(name, full = false) {
    const panel = $('#datasetPanel');
    if (!panel || !name) return;
    panel.innerHTML = '<div class="chart-loading"><span class="job-spinner"></span>Loading dataset…</div>';
    try {
      const data = await api(`/api/api-monitor/dataset?name=${encodeURIComponent(name)}${full ? '&full=1' : ''}`);
      panel.innerHTML = datasetHtml(data);
      if (data.ok && data.trend && data.trend.length) {
        DeskCharts.lineChart($('#datasetTrend'), {
          labels: data.trend.map((row) => row.t),
          values: data.trend.map((row) => row.c),
        }, { height: 220, color: 'auto' });
      }
      on($('#datasetFullBtn'), 'click', () => loadDataset(name, !full));
    } catch (err) {
      panel.innerHTML = `<p class="muted">${fmt.esc(err.message)}</p>`;
    }
  }

  function initApiMonitor() {
    on($('#apiTestBtn'), 'click', async () => {
      const button = $('#apiTestBtn');
      if (button) button.disabled = true;
      const result = $('#apiTestResult');
      try {
        const data = await api('/api/api-monitor/test', {
          method: 'POST',
          body: {
            symbol: $('#apiTestSymbol')?.value,
            unit: $('#apiTestUnit')?.value,
            interval: Number($('#apiTestInterval')?.value) || 1,
          },
        });
        if (result) {
          result.hidden = false;
          result.className = `result-line ${data.ok ? 'ok' : 'err'}`;
          result.innerHTML = data.ok
            ? `✅ ${fmt.esc(data.message)} <button class="btn btn-sm" type="button" id="apiReloadAfterTest">Reload log</button>`
            : `⛔ ${fmt.esc(data.error || 'Test failed.')}`;
          const reload = $('#apiReloadAfterTest');
          if (reload) on(reload, 'click', () => location.reload());
        }
      } catch (err) {
        if (result) { result.hidden = false; result.className = 'result-line err'; result.textContent = err.message; }
      } finally {
        if (button) button.disabled = false;
      }
    });

    on($('#apiFilterType'), 'change', (event) => { ApiMonitor.filterType = event.target.value; apiFilterRows(); });
    on($('#apiFilterSymbol'), 'change', (event) => { ApiMonitor.filterSymbol = event.target.value; apiFilterRows(); });

    on($('#apiExportBtn'), 'click', () => {
      const table = $('#apiCallsTable');
      if (!table) { toast('No API calls to export.', 'warn'); return; }
      const headers = $$('thead th', table).map((th) => th.textContent.trim());
      const rows = $$('tbody tr', table).filter((row) => !row.classList.contains('row-hidden')).map((row) => $$('td', row).map((td) => td.textContent.trim()));
      downloadCsv('upstox_api_calls_log.csv', headers, rows);
    });

    on($('#apiClearBtn'), 'click', async () => {
      if (!window.confirm('Clear the in-memory API call log?')) return;
      await api('/api/api-monitor/clear', { method: 'POST', body: {} });
      toast('API call log cleared.', 'success');
      setTimeout(() => location.reload(), 350);
    });

    on($('#datasetLoadBtn'), 'click', () => loadDataset($('#datasetSelect')?.value, false));
  }

  pageInit['api-monitor'] = initApiMonitor;

  // ── Strategies manager ────────────────────────────────────────────────
  const StrategyStudio = {
    presets: parseScript('strategyPresets') || [],
    idTouched: false,
    currentPreset: null,
  };

  function slugify(text) {
    return String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
  }

  function presetByName(name) {
    return StrategyStudio.presets.find((preset) => preset.name === name) || null;
  }

  function strategySource() {
    const name = ($('#newStratName')?.value || '').trim() || 'My Strategy';
    const description = ($('#newStratDesc')?.value || '').trim() || 'Custom strategy.';
    const imports = ($('#newStratImports')?.value || '').trim();
    const params = ($('#newStratParams')?.value || '').trim();
    const logic = ($('#newStratLogic')?.value || '').replace(/\s+$/, '');
    const sl = Number($('#newStratSL')?.value) || 3;
    const tp = Number($('#newStratTP')?.value) || 8;
    const mc = Number($('#newStratMC')?.value) || 50;
    const indented = logic.split('\n').map((line) => (line.startsWith('    ') ? line : `    ${line}`)).join('\n');
    return `"""${name}\n${description}\n"""\n${imports}\n\nSTOP_LOSS_PCT   = ${(sl / 100).toFixed(4)}   # ${sl.toFixed(1)}%\nTAKE_PROFIT_PCT = ${(tp / 100).toFixed(4)}  # ${tp.toFixed(1)}%\nMIN_CANDLES     = ${Math.round(mc)}\n${params ? `${params}\n` : ''}\n\ndef signal(df):\n    """Evaluate the last row of df. Returns 'BUY', 'SELL', or None."""\n    if len(df) < MIN_CANDLES:\n        return None\n    close = df["close"]\n\n${indented}\n`;
  }

  function updateStrategyPreview() {
    const preview = $('#newStratPreview');
    if (preview) preview.textContent = strategySource();
  }

  function fillPreset(name) {
    const preset = presetByName(name);
    if (!preset) return;
    StrategyStudio.currentPreset = preset;
    if ($('#newStratDesc')) $('#newStratDesc').value = preset.desc;
    if ($('#newStratImports')) $('#newStratImports').value = preset.imports;
    if ($('#newStratParams')) $('#newStratParams').value = preset.params;
    if ($('#newStratLogic')) $('#newStratLogic').value = preset.logic;
    if ($('#newStratMC')) $('#newStratMC').value = preset.min_candles;
    updateStrategyPreview();
  }

  function initStrategies() {
    $$('[data-strategy-tab]').forEach((tab) => {
      on(tab, 'click', () => {
        $$('[data-strategy-tab]').forEach((item) => item.classList.toggle('active', item === tab));
        $$('[data-strategy-panel]').forEach((panel) => panel.classList.toggle('hidden', panel.dataset.strategyPanel !== tab.dataset.strategyTab));
      });
    });

    const presetSelect = $('#newStratPreset');
    if (presetSelect) {
      fillPreset(presetSelect.value);
      on(presetSelect, 'change', () => fillPreset(presetSelect.value));
    }
    const nameInput = $('#newStratName');
    const idInput = $('#newStratId');
    on(nameInput, 'input', () => {
      if (!StrategyStudio.idTouched && idInput) idInput.value = slugify(nameInput.value);
      updateStrategyPreview();
    });
    on(idInput, 'input', () => { StrategyStudio.idTouched = Boolean(idInput.value); updateStrategyPreview(); });
    ['#newStratDesc', '#newStratImports', '#newStratParams', '#newStratLogic', '#newStratSL', '#newStratTP', '#newStratMC'].forEach((selector) => {
      on($(selector), 'input', updateStrategyPreview);
    });
    on($('#newStratPreviewBtn'), 'click', updateStrategyPreview);

    on($('#newStratSaveBtn'), 'click', async () => {
      const button = $('#newStratSaveBtn');
      const result = $('#newStratResult');
      if (button) button.disabled = true;
      try {
        const data = await api('/api/strategies', {
          method: 'POST',
          body: {
            name: $('#newStratName')?.value,
            id: $('#newStratId')?.value,
            description: $('#newStratDesc')?.value,
            stop_loss: Number($('#newStratSL')?.value),
            take_profit: Number($('#newStratTP')?.value),
            min_candles: Number($('#newStratMC')?.value),
            imports: $('#newStratImports')?.value,
            params: $('#newStratParams')?.value,
            logic: $('#newStratLogic')?.value,
          },
        });
        if (data.ok) {
          toast(data.message || 'Strategy saved.', 'success');
          if (result) {
            result.hidden = false;
            result.innerHTML = `<div class="notice info">✅ ${fmt.esc(data.message)} The registry has been patched — reloading to show it in the engine picker.</div><pre class="code-block" style="margin-top:8px">${fmt.esc(data.source)}</pre>`;
          }
          setTimeout(() => location.reload(), 2200);
        } else {
          throw new Error(data.error || 'Could not save the strategy.');
        }
      } catch (err) {
        if (result) { result.hidden = false; result.innerHTML = `<div class="notice" style="border-color:rgba(244,63,94,.4);color:#fda4af">⛔ ${fmt.esc(err.message)}</div>`; }
        toast(err.message, 'error', 8000);
      } finally {
        if (button) button.disabled = false;
      }
    });

    const inspectForm = $('#inspectForm');
    on(inspectForm, 'submit', async (event) => {
      event.preventDefault();
      const host = $('#inspectResult');
      if (!host) return;
      host.hidden = false;
      host.innerHTML = '<div class="chart-loading"><span class="job-spinner"></span>Inspecting live state…</div>';
      try {
        const data = await api('/api/strategies/inspect', {
          method: 'POST',
          body: {
            strategy: inspectForm.dataset.strategy,
            symbol: $('#inspectSymbol')?.value,
            unit: $('#inspectUnit')?.value,
            interval: Number($('#inspectInterval')?.value) || 5,
          },
        });
        if (!data.ok) throw new Error(data.error || 'Inspection failed.');
        const recent = (data.recent || []).map((row) => `<tr><td class="mono">${fmt.esc(row.timestamp)}</td><td class="num">${fmt.price(row.open)}</td><td class="num">${fmt.price(row.high)}</td><td class="num">${fmt.price(row.low)}</td><td class="num">${fmt.price(row.close)}</td><td>${fmt.esc(row.volume)}</td><td>${fmt.esc(row.colour)}</td></tr>`).join('');
        host.innerHTML = `
          <div class="inspect-cards">
            ${metricHtml('Current state', fmt.esc(data.state || '—'), `${data.candles} candles`, data.state === 'ARMED' ? 'gold' : 'cyan', '🔄')}
            ${metricHtml('Trigger level', fmt.price(data.trigger_price), '', 'cyan', '🎯')}
            ${metricHtml('Pullback extreme', fmt.price(data.pullback_extreme), '', 'neg', '🛑')}
            ${metricHtml('Active signal', fmt.esc(data.signal || 'None'), '', data.signal === 'BUY' ? 'pos' : 'flat', '🔔')}
          </div>
          <div class="notice info" style="margin-top:9px">${fmt.esc(data.message || '')}</div>
          <details class="mini-details"><summary>🕯️ Recent candles</summary>
            <div class="table-wrap" style="margin-top:6px"><table class="data-table compact-table"><thead><tr><th>Time</th><th class="num">Open</th><th class="num">High</th><th class="num">Low</th><th class="num">Close</th><th class="num">Volume</th><th>Colour</th></tr></thead><tbody>${recent}</tbody></table></div>
          </details>`;
      } catch (err) {
        host.innerHTML = `<div class="notice" style="border-color:rgba(244,63,94,.4);color:#fda4af">⛔ ${fmt.esc(err.message)}</div>`;
      }
    });
  }

  pageInit.strategies = initStrategies;

  // ── Theme Studio ──────────────────────────────────────────────────────
  const ThemeStudio = { theme: BOOT.theme || {} };

  function hexToRgb(hex) {
    const text = String(hex || '').replace('#', '');
    const full = text.length === 3 ? text.split('').map((c) => c + c).join('') : text;
    if (!/^[0-9a-f]{6}$/i.test(full)) return [15, 23, 42];
    return [parseInt(full.slice(0, 2), 16), parseInt(full.slice(2, 4), 16), parseInt(full.slice(4, 6), 16)];
  }

  function mixHex(a, b, ratio) {
    const [r1, g1, b1] = hexToRgb(a);
    const [r2, g2, b2] = hexToRgb(b);
    const t = Math.max(0, Math.min(1, ratio));
    return `#${[r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t].map((value) => Math.round(value).toString(16).padStart(2, '0')).join('')}`;
  }

  function luminance(hex) {
    const [r, g, b] = hexToRgb(hex).map((value) => {
      const channel = value / 255;
      return channel <= 0.03928 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }

  function contrastRatio(a, b) {
    const l1 = luminance(a);
    const l2 = luminance(b);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  }

  function themeCss(theme) {
    const bg = theme.bg;
    const surface = theme.surface;
    const accent = theme.accent;
    const glow = theme.glow;
    const text = theme.text;
    const rgb = (hex) => hexToRgb(hex).join(',');
    const light = luminance(bg) > 0.55;
    const atmosphere = theme.atmosphere
      || (theme.preset === 'Cyber Terminal' ? 'cyber' : theme.preset === 'Daylight Terminal' || light ? 'daylight' : 'midnight');
    // Fallback semantic table — must mirror ``semantic`` in services/theme.py.
    // The light values are *text* colours (PASS/BLOCK/warn/info), so they are
    // the darker tokens that clear WCAG AA 4.5:1 on the white card.
    const fallbackSemantic = light
      ? { green: '#065f46', greenSoft: '#047857', red: '#9f1239', redSoft: '#be123c', amber: '#92400e', amberSoft: '#a34d0a', purple: '#9333ea', purpleSoft: '#7e22ce' }
      : { green: '#10b981', greenSoft: '#34d399', red: '#f43f5e', redSoft: '#fb7185', amber: '#f59e0b', amberSoft: '#fbbf24', purple: '#b07af7', purpleSoft: '#c084fc' };
    // The server theme is authoritative: BOOT.theme.semantic ships the tokens in
    // snake_case and setAtmosphere() -> DeskTheme.apply() re-applies them, so a
    // stale client table would silently undo the server's contrast fix. A live
    // studio preview can flip the background before the server re-derives the
    // tokens, so they are only trusted while the payload's mode still matches.
    const serverMode = theme.mode === 'light' || theme.mode === 'dark' ? theme.mode : null;
    const serverTrusted = serverMode === null || serverMode === (light ? 'light' : 'dark');
    const serverSemantic = serverTrusted && theme.semantic && typeof theme.semantic === 'object' ? theme.semantic : {};
    const semanticFor = (snake, camel) => {
      const supplied = serverSemantic[snake];
      return typeof supplied === 'string' && supplied ? supplied : fallbackSemantic[camel];
    };
    const semantic = {
      green: semanticFor('green', 'green'),
      greenSoft: semanticFor('green_soft', 'greenSoft'),
      red: semanticFor('red', 'red'),
      redSoft: semanticFor('red_soft', 'redSoft'),
      amber: semanticFor('amber', 'amber'),
      amberSoft: semanticFor('amber_soft', 'amberSoft'),
      purple: semanticFor('purple', 'purple'),
      purpleSoft: semanticFor('purple_soft', 'purpleSoft'),
    };
    // ``--muted2`` / ``--text-dim`` mix ratio mirrors services/theme.py
    // (mix(text, surface, 0.36) light / 0.42 dark); the server value wins.
    const muted2 = serverTrusted && typeof theme.muted2 === 'string' && theme.muted2
      ? theme.muted2
      : mixHex(text, surface, light ? 0.36 : 0.42);
    return {
      '--bg': bg,
      '--bg-rgb': rgb(bg),
      '--surface': surface,
      '--surface-rgb': rgb(surface),
      '--surface-2': mixHex(bg, '#ffffff', 0.028),
      '--panel': mixHex(bg, '#ffffff', 0.038),
      '--accent': accent,
      '--accent-rgb': rgb(accent),
      '--accent-2': mixHex(accent, '#ffffff', 0.22),
      '--accent-3': mixHex(accent, '#ffffff', 0.46),
      '--glow': glow,
      '--glow-rgb': rgb(glow),
      '--text': text,
      '--text-strong': text,
      '--text-soft': mixHex(text, surface, 0.16),
      '--muted': mixHex(text, surface, 0.38),
      '--muted2': muted2,
      '--on-accent': luminance(accent) >= 0.3 ? '#0b1220' : '#f8fafc',
      '--text-main': text,
      '--text-muted': mixHex(text, surface, 0.38),
      '--text-dim': muted2,
      '--card-bg': surface,
      '--card-border': light ? 'rgba(148,163,184,0.28)' : 'rgba(148,163,184,0.16)',
      '--control-bg': light ? '#f1f5f9' : mixHex(surface, accent, 0.10),
      '--control-hover': light ? '#e2e8f0' : mixHex(surface, accent, 0.18),
      '--control-border': light ? 'rgba(148,163,184,0.35)' : 'rgba(148,163,184,0.20)',
      '--chart-bg': light ? '#f8fafc' : mixHex(bg, '#ffffff', 0.02),
      '--chart-grid': light ? 'rgba(71,85,105,0.12)' : 'rgba(148,163,184,0.08)',
      '--chart-axis-bg': light ? '#f1f5f9' : 'rgba(15,23,42,0.75)',
      '--chart-border': `rgba(${rgb(accent)}, ${light ? 0.32 : 0.22})`,
      '--pos': semantic.green,
      '--pos-soft': semantic.greenSoft,
      '--neg': semantic.red,
      '--neg-soft': semantic.redSoft,
      '--warn': semantic.amber,
      '--warn-soft': semantic.amberSoft,
      '--violet': semantic.purple,
      '--violet-soft': semantic.purpleSoft,
      '--info': accent,
      '--shadow-rgb': light ? '148,163,184' : '2,6,23',
      '--backdrop-rgb': light ? '15,23,42' : '2,6,23',
      '--grid-dot': `rgba(${rgb(accent)}, ${light ? 0.10 : 0.055})`,
      '--aurora-1': `rgba(${rgb(accent)}, 0.08)`,
      '--aurora-2': `rgba(${rgb(glow)}, ${light ? 0.06 : 0.08})`,
      '__atmosphere': atmosphere,
      '__mode': light ? 'light' : 'dark',
    };
  }

  function applyThemeDom(theme) {
    ThemeStudio.theme = theme;
    BOOT.theme = theme;
    const vars = themeCss(theme);
    const atmosphere = vars.__atmosphere || 'midnight';
    const mode = vars.__mode || 'dark';
    delete vars.__atmosphere;
    delete vars.__mode;
    const style = document.documentElement.style;
    Object.entries(vars).forEach(([key, value]) => style.setProperty(key, value));
    document.body.classList.toggle('compact', Boolean(theme.compact));
    document.body.classList.toggle('no-ambient', !theme.ambient);
    document.body.classList.toggle('sidebar-hover', Boolean(theme.hover_sidebar));
    document.body.classList.toggle('theme-light', mode === 'light');
    document.body.classList.toggle('theme-dark', mode !== 'light');
    document.body.dataset.themeAtmosphere = atmosphere;
    document.body.classList.forEach((name) => { if (name.startsWith('atmo-')) document.body.classList.remove(name); });
    document.body.classList.add(`atmo-${atmosphere}`);
    if (window.DeskCharts) DeskCharts.applyThemeToAll();
    if (window.NiftyDesk && typeof window.NiftyDesk.syncAtmosphere === 'function') window.NiftyDesk.syncAtmosphere();
    const name = $('#themeCurrentName');
    if (name) name.textContent = theme.preset || 'Custom';
    const contrast = contrastRatio(theme.text, theme.bg);
    const contrastEl = $('#themeContrast');
    if (contrastEl) contrastEl.textContent = contrast.toFixed(2);
    const warning = $('#contrastWarning');
    if (warning) warning.classList.toggle('hidden', contrast >= 4.5);
    $$('[data-swatch]').forEach((swatch) => {
      const key = swatch.dataset.swatch;
      swatch.style.background = theme[key] || theme.bg;
    });
    if ($('#themeBg')) $('#themeBg').value = theme.bg;
    if ($('#themeSurface')) $('#themeSurface').value = theme.surface;
    if ($('#themeAccent')) $('#themeAccent').value = theme.accent;
    if ($('#themeGlow')) $('#themeGlow').value = theme.glow;
    if ($('#themeText')) $('#themeText').value = theme.text;
    const pairs = { Bg: theme.bg, Surface: theme.surface, Accent: theme.accent, Glow: theme.glow, Text: theme.text };
    Object.entries(pairs).forEach(([key, value]) => {
      const el = document.getElementById(`theme${key}Hex`);
      if (el) el.textContent = value;
    });
    const presetSelect = $('#themePresetSelect');
    if (presetSelect && Array.from(presetSelect.options).some((option) => option.value === theme.preset)) presetSelect.value = theme.preset;
    $$('[data-theme-preset]').forEach((button) => button.classList.toggle('active', button.dataset.themePreset === theme.preset));
  }

  window.DeskTheme = {
    apply: applyThemeDom,
    css: themeCss,
    get theme() { return ThemeStudio.theme; },
  };

  function themeFromInputs() {
    return {
      bg: $('#themeBg')?.value || ThemeStudio.theme.bg,
      surface: $('#themeSurface')?.value || ThemeStudio.theme.surface,
      accent: $('#themeAccent')?.value || ThemeStudio.theme.accent,
      glow: $('#themeGlow')?.value || ThemeStudio.theme.glow,
      text: $('#themeText')?.value || ThemeStudio.theme.text,
    };
  }

  function previewThemeFromInputs() {
    const palette = themeFromInputs();
    const theme = { ...ThemeStudio.theme, ...palette, preset: 'Custom' };
    // The preview edits text/surface, so the server's --muted2 mix is stale:
    // let themeCss() recompute it from the edited palette instead of freezing
    // the dim text token at the last saved value.
    delete theme.muted2;
    const vars = themeCss(theme);
    const atmosphere = vars.__atmosphere || 'midnight';
    const mode = vars.__mode || 'dark';
    delete vars.__atmosphere;
    delete vars.__mode;
    Object.entries(vars).forEach(([key, value]) => document.documentElement.style.setProperty(key, value));
    document.body.classList.toggle('theme-light', mode === 'light');
    document.body.classList.toggle('theme-dark', mode !== 'light');
    document.body.dataset.themeAtmosphere = atmosphere;
    document.body.classList.forEach((name) => { if (name.startsWith('atmo-')) document.body.classList.remove(name); });
    document.body.classList.add(`atmo-${atmosphere}`);
    const contrast = contrastRatio(theme.text, theme.bg);
    if ($('#themeContrast')) $('#themeContrast').textContent = contrast.toFixed(2);
    if ($('#contrastWarning')) $('#contrastWarning').classList.toggle('hidden', contrast >= 4.5);
    if ($('#themeCurrentName')) $('#themeCurrentName').textContent = 'Custom';
    $$('[data-swatch]').forEach((swatch) => { if (palette[swatch.dataset.swatch]) swatch.style.background = palette[swatch.dataset.swatch]; });
    Object.entries({ Bg: palette.bg, Surface: palette.surface, Accent: palette.accent, Glow: palette.glow, Text: palette.text }).forEach(([key, value]) => {
      const el = document.getElementById(`theme${key}Hex`);
      if (el) el.textContent = value;
    });
    if ($('#themePresetSelect')) $('#themePresetSelect').value = 'Custom';
    $$('[data-theme-preset]').forEach((button) => button.classList.remove('active'));
  }

  function renderSavedThemes(saved) {
    const host = $('#savedThemes');
    if (!host) return;
    const entries = Object.entries(saved || {});
    if (!entries.length) {
      host.innerHTML = '<p class="muted" id="noSavedThemes">No saved palettes yet. Dial in the colours on the left, then save the palette below.</p>';
      return;
    }
    host.innerHTML = entries.map(([name, spec]) => `
      <div class="saved-theme" data-saved-theme="${fmt.esc(name)}">
        <div><b>${fmt.esc(name)}</b>
          <div class="theme-swatches small">
            <span class="swatch" style="background:${spec.bg}"></span>
            <span class="swatch" style="background:${spec.surface}"></span>
            <span class="swatch" style="background:${spec.accent}"></span>
            <span class="swatch" style="background:${spec.glow}"></span>
            <span class="swatch" style="background:${spec.text}"></span>
          </div>
        </div>
        <div class="row-actions">
          <button class="btn btn-sm" type="button" data-theme-apply="${fmt.esc(name)}">Apply</button>
          <button class="btn btn-sm btn-danger" type="button" data-theme-delete="${fmt.esc(name)}">🗑</button>
        </div>
      </div>`).join('');
  }

  async function applyNamedTheme(name) {
    try {
      const data = await api('/api/theme/apply', { method: 'POST', body: { name } });
      ThemeStudio.theme = data.theme;
      applyThemeDom(data.theme);
      renderSavedThemes(data.theme.saved_themes || {});
      toast(data.message || `Applied ${name}.`, 'success', 2600);
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function initTheme() {
    ['#themeBg', '#themeSurface', '#themeAccent', '#themeGlow', '#themeText'].forEach((selector) => {
      on($(selector), 'input', previewThemeFromInputs);
    });

    on($('#themePresetSelect'), 'change', (event) => {
      if (event.target.value === 'Custom') return;
      applyNamedTheme(event.target.value);
    });

    document.addEventListener('click', (event) => {
      const preset = event.target.closest('[data-theme-preset]');
      if (preset) { applyNamedTheme(preset.dataset.themePreset); return; }
      const apply = event.target.closest('[data-theme-apply]');
      if (apply) { applyNamedTheme(apply.dataset.themeApply); return; }
      const remove = event.target.closest('[data-theme-delete]');
      if (remove) {
        api('/api/theme/delete', { method: 'POST', body: { name: remove.dataset.themeDelete } })
          .then((data) => {
            ThemeStudio.theme = data.theme;
            applyThemeDom(data.theme);
            renderSavedThemes(data.theme.saved_themes || {});
            showThemeNotice(data.message, data.saved_ok ? 'success' : 'error');
          })
          .catch((err) => toast(err.message, 'error'));
      }
    });

    on($('#themeApplyPalette'), 'click', async () => {
      try {
        const data = await api('/api/theme', { method: 'POST', body: themeFromInputs() });
        ThemeStudio.theme = data.theme;
        applyThemeDom(data.theme);
        renderSavedThemes(data.theme.saved_themes || {});
        toast('Palette applied to every page.', 'success');
      } catch (err) {
        toast(err.message, 'error');
      }
    });

    on($('#themeSaveBtn'), 'click', async () => {
      const name = ($('#themeSaveName')?.value || '').trim();
      try {
        const data = await api('/api/theme/save', { method: 'POST', body: { name } });
        ThemeStudio.theme = data.theme;
        applyThemeDom(data.theme);
        renderSavedThemes(data.theme.saved_themes || {});
        showThemeNotice(data.message, data.saved_ok ? 'success' : 'error');
        if (data.saved_ok && $('#themeSaveName')) $('#themeSaveName').value = '';
      } catch (err) {
        toast(err.message, 'error');
      }
    });

    on($('#themeReset'), 'click', async () => {
      const data = await api('/api/theme/reset', { method: 'POST', body: {} });
      ThemeStudio.theme = data.theme;
      applyThemeDom(data.theme);
      renderSavedThemes(data.theme.saved_themes || {});
      toast(data.message || 'Theme reset.', 'success');
    });

    ['#themeAmbient', '#themeCompact', '#themeHoverSidebar'].forEach((selector) => {
      on($(selector), 'change', async () => {
        const patch = {
          ambient: $('#themeAmbient').checked,
          compact: $('#themeCompact').checked,
          hover_sidebar: $('#themeHoverSidebar').checked,
        };
        document.body.classList.toggle('compact', patch.compact);
        document.body.classList.toggle('no-ambient', !patch.ambient);
        document.body.classList.toggle('sidebar-hover', patch.hover_sidebar);
        try {
          const data = await api('/api/theme', { method: 'POST', body: patch });
          ThemeStudio.theme = data.theme;
        } catch (err) { toast(err.message, 'error'); }
      });
    });

    applyThemeDom(ThemeStudio.theme);
  }

  function showThemeNotice(message, kind = 'info') {
    const host = $('#themeNotice');
    if (!host) return;
    host.hidden = false;
    host.textContent = message;
    host.className = `hint ${kind === 'success' ? 'pos' : kind === 'error' ? 'warn' : ''}`;
    setTimeout(() => { host.hidden = true; }, 5000);
  }

  pageInit.theme = initTheme;

  // ── Nifty Live Desk ───────────────────────────────────────────────────
  const ATMOSPHERE_THEMES = {
    midnight: 'Midnight Terminal',
    cyber: 'Cyber Terminal',
    daylight: 'Daylight Terminal',
  };
  const CHARACTER_LABELS = {
    all: 'All sessions',
    trend_up: 'Trend up',
    trend_down: 'Trend down',
    range: 'Range',
    gap_up: 'Gap up',
    gap_down: 'Gap down',
    high_vol: 'High volatility',
  };
  // Replay scenario ids served by ``_SCENARIOS`` in services/nifty_desk.py.
  // The payload also ships the same labels in ``options.scenarios``; this map is
  // the fallback for a payload without the embedded catalog.
  const SCENARIO_LABELS = {
    mixed: 'Mixed',
    put_buildup: 'Put buildup',
    call_buildup: 'Call buildup',
    unwind: 'Unwind',
    expiry_pin: 'Expiry pin',
    shock: 'Shock',
  };
  // Session count each chart range pill promises; ``all`` covers whatever the
  // payload carries. The server caps the number of bars it returns, so a pill
  // may ask for more sessions than are loaded.
  const NIFTY_RANGE_SESSIONS = { today: 1, '2d': 2, '4d': 4, '8d': 8, all: Infinity };

  function niftyRangeSessions(range) {
    const value = NIFTY_RANGE_SESSIONS[range];
    return value === undefined ? Infinity : value;
  }

  function niftyMaybeNumber(value) {
    if (value == null || value === '') return NaN;
    const n = Number(value);
    return isFinite(n) ? n : NaN;
  }

  function niftyNumber(value, digits = 2) {
    if (value == null || value === '') return '—';
    const n = Number(value);
    if (!isFinite(n)) return '—';
    return n.toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }

  function niftySigned(value, digits = 2) {
    if (value == null || value === '') return '—';
    const n = Number(value);
    if (!isFinite(n)) return '—';
    return `${n > 0 ? '+' : ''}${niftyNumber(n, digits)}`;
  }

  function niftyVolume(value) {
    const n = Number(value);
    if (!isFinite(n) || n <= 0) return '—';
    if (n >= 10000000) return `${(n / 10000000).toFixed(2)}Cr`;
    if (n >= 100000) return `${(n / 100000).toFixed(1)}L`;
    if (n >= 1000) return `${(n / 1000).toFixed(1)}K`;
    return n.toFixed(0);
  }

  function niftyStamp(value) {
    if (!value) return '—';
    // Python's ISO formatter emits microseconds (six fractional digits) and
    // ``new Date(string)`` is only specified for three: truncate to
    // milliseconds before parsing so non-V8 engines do not return Invalid Date.
    const text = typeof value === 'number' ? value : String(value).replace(/(\.\d{3})\d+/, '$1');
    const date = new Date(text);
    if (!isFinite(date.getTime())) return '—';
    return new Intl.DateTimeFormat('en-IN', {
      timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short',
      hour: '2-digit', minute: '2-digit', hour12: false,
    }).format(date) + ' IST';
  }

  function setTonedText(id, text, tone) {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = text;
    el.classList.remove('pos', 'neg', 'warn', 'violet', 'info', 'muted');
    if (tone) el.classList.add(tone);
  }

  function niftyDayKey(time) {
    if (typeof time === 'string') return time;
    const epoch = Number(time);
    return isFinite(epoch) ? new Date(epoch * 1000).toISOString().slice(0, 10) : '';
  }

  // A true session-anchored VWAP needs traded volume. The NIFTY index feed
  // reports zero volume for every bar, so bars whose session has (yet) no
  // volume are skipped instead of falling back to a plain cumulative mean —
  // a cumulative average is not a VWAP and must not be labelled as one.
  function computeNiftyVwap(candles, volume) {
    const volByTime = new Map();
    (volume || []).forEach((bar) => { volByTime.set(String(bar.time), Math.max(0, Number(bar.value) || 0)); });
    let session = null;
    let pv = 0;
    let vol = 0;
    const points = [];
    candles.forEach((bar) => {
      const day = niftyDayKey(bar.time);
      if (day !== session) {
        session = day;
        pv = 0;
        vol = 0;
      }
      const typical = (bar.high + bar.low + bar.close) / 3;
      const barVolume = volByTime.get(String(bar.time)) || 0;
      pv += typical * barVolume;
      vol += barVolume;
      if (vol > 0) points.push({ time: bar.time, value: Number((pv / vol).toFixed(2)) });
    });
    return points;
  }

  function computeNiftyEma(candles, period) {
    const k = 2 / (period + 1);
    let previous = null;
    const points = [];
    candles.forEach((bar, index) => {
      const close = Number(bar.close);
      if (previous === null) previous = close;
      else previous = close * k + previous * (1 - k);
      if (index >= Math.min(period - 1, 4)) points.push({ time: bar.time, value: Number(previous.toFixed(2)) });
    });
    return points;
  }

  function niftySessions(candles) {
    const seen = new Set();
    const order = [];
    candles.forEach((bar) => {
      const day = niftyDayKey(bar.time);
      if (!seen.has(day)) { seen.add(day); order.push(day); }
    });
    return order;
  }

  // The server accepts the public ids from ``_SCENARIOS`` in
  // services/nifty_desk.py (`_normalise_scenario` falls back to 'mixed' for
  // anything else). 'pin' is the *internal* key, so a picker that sends it would
  // silently replay 'mixed'; normalise it to the public 'expiry_pin' instead.
  const REPLAY_SCENARIO_ALIASES = { pin: 'expiry_pin' };

  function normaliseReplayScenario(value) {
    const key = String(value || '').trim().toLowerCase();
    if (!key) return 'mixed';
    return REPLAY_SCENARIO_ALIASES[key] || key;
  }

  function replayScenarioLabel(replay, options) {
    const key = String((replay && replay.scenario) || '').trim().toLowerCase();
    if (!key) return '—';
    const catalog = (options && Array.isArray(options.scenarios)) ? options.scenarios : [];
    const entry = catalog.find((item) => String(item && item.id).toLowerCase() === key);
    return String((entry && entry.label) || SCENARIO_LABELS[key] || key);
  }

  function nearestNiftyLevels(levels, price, count = 6) {
    const numeric = (levels || []).filter((level) => isFinite(Number(level.price)));
    numeric.sort((a, b) => Math.abs(Number(a.price) - price) - Math.abs(Number(b.price) - price));
    return numeric.slice(0, count).sort((a, b) => Number(a.price) - Number(b.price));
  }

  function sparklineSvg(values, color, width = 260, height = 30) {
    const points = (values || []).map(Number).filter((value) => isFinite(value));
    if (points.length < 2) return '<svg viewBox="0 0 260 30" preserveAspectRatio="none"><line x1="0" y1="15" x2="260" y2="15" stroke="rgba(148,163,184,0.4)" stroke-width="1"/></svg>';
    const min = Math.min(...points);
    const max = Math.max(...points);
    const span = max - min || 1;
    const path = points.map((value, index) => `${((index / (points.length - 1)) * width).toFixed(1)},${(height - 3 - ((value - min) / span) * (height - 6)).toFixed(1)}`).join(' ');
    const lastX = width;
    const lastY = height - 3 - ((points[points.length - 1] - min) / span) * (height - 6);
    return `<svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none"><polyline points="${path}" fill="none" stroke="${color}" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"/><circle cx="${lastX}" cy="${lastY.toFixed(1)}" r="2.2" fill="${color}"/></svg>`;
  }

  const NiftyDesk = {
    live: null,
    options: null,
    replay: null,
    replayIndex: 0,
    // Replay scenario id (services/nifty_desk.py `_SCENARIOS`); the markup has
    // no picker yet, so the transport uses this state and defaults to 'mixed'.
    replayScenario: 'mixed',
    // Replay mirrors the live desk's Phase-1/2/3 controls. Replay owns its own
    // values so experimenting with a historical session never rewrites the
    // live desk's basis/threshold or the saved Phase-1 track settings.
    replayTriggerBasis: 'close',
    replayOiThreshold: 12,
    replayTracks: ['auto'],
    replayLevelsState: null,
    replayLevelEditorOpen: false,
    replayLevelBusy: false,
    replayChartStyle: 'candles',
    replayOverlays: { vwap: false, ema20: false, ema50: false, zones: true, volume: false },
    replayDrawingTool: 'cursor',
    replayPinnedStrike: null,
    replayEvents: [],
    replayEventFilter: 'all',
    replayEventTrackFilter: 'all',
    replayTraceTrackFilter: 'all',
    initialized: false,
    loading: false,
    pendingLive: false,
    pendingLiveForce: false,
    pollTimer: null,
    playTimer: null,
    eventFilter: 'all',
    eventTrackFilter: 'all',
    triggerBasis: 'intrabar',
    oiThreshold: 12,
    traces: null,
    traceFilter: 'all',
    traceTrackFilter: 'all',
    tracks: ['auto'],
    trackLockUntil: 0,
    levelsState: null,
    levelEditorOpen: false,
    levelBusy: false,
    selectedTraceId: null,
    replayTraceFilter: 'all',
    selectedReplayTraceId: null,
    events: [],
    chartFull: null,
    chartRange: 'today',
    chartStyle: 'candles',
    // Default view: zones only. VWAP/EMA/volume are opt-in from the chart head.
    overlays: { vwap: false, ema20: false, ema50: false, zones: true, volume: false },
    drawingTool: 'cursor',
    pinnedStrike: null,
    speed: 1,
    sessionMap: {},

    /* ── boot / polling ───────────────────────────────────────────────── */
    init() {
      if (this.initialized) return;
      this.initialized = true;

      $$('.atmo-btn[data-atmosphere]').forEach((button) => {
        on(button, 'click', () => this.setAtmosphere(button.dataset.atmosphere));
      });
      const triggerSelect = $('#phase2Trigger');
      if (triggerSelect) {
        this.triggerBasis = this.readTriggerBasis();
        triggerSelect.value = this.triggerBasis;
        on(triggerSelect, 'change', () => {
          this.triggerBasis = triggerSelect.value === 'close' ? 'close' : 'intrabar';
          try {
            localStorage.setItem('niftyTriggerBasis', this.triggerBasis);
          } catch (err) { /* private mode */ }
          // Selector change is a pure recompute over the cached frame; only the
          // Refresh button should force an Upstox refetch.
          this.loadLive({ force: false });
        });
      }
      const thresholdSelect = $('#phase3Threshold');
      if (thresholdSelect) {
        this.oiThreshold = this.readOiThreshold();
        thresholdSelect.value = String(this.oiThreshold);
        on(thresholdSelect, 'change', () => {
          this.oiThreshold = Number(thresholdSelect.value) === 15 ? 15 : 12;
          try {
            localStorage.setItem('niftyOiThreshold', String(this.oiThreshold));
          } catch (err) { /* private mode */ }
          // Threshold change is a recompute only — do not refetch the feed.
          this.loadLive({ force: false });
        });
      }

      // The replay desk opens on the live desk's current basis/threshold, then
      // keeps its own copies: experimenting with a historical session must not
      // rewrite the live preference.
      this.replayTriggerBasis = this.triggerBasis;
      this.replayOiThreshold = this.oiThreshold;
      this.syncReplayBasisInputs();
      this.syncReplayThresholdInputs();

      const configured = Array.isArray(BOOT.settings?.nifty_level_tracks)
        ? BOOT.settings.nifty_level_tracks
        : ['auto'];
      this.tracks = configured.filter((track) => track === 'auto' || track === 'curated');
      if (!this.tracks.length) this.tracks = ['auto'];
      this.syncTrackControls();
      // The replay desk starts on the same tracks as the live desk but keeps
      // its own toggles: changing them must not rewrite the saved settings.
      this.replayTracks = this.tracks.slice();
      this.syncReplayTrackControls();
      this.syncReplayChartButtons();
      this.syncReplayDrawingButtons('cursor');
      this.syncReplayEventFilterButtons();

      $$('.track-btn[data-track]').forEach((button) => {
        on(button, 'click', () => this.toggleTrack(button.dataset.track));
      });
      on($('#levelEditorBtn'), 'click', () => this.toggleLevelEditor());
      on($('#levelEditorClose'), 'click', () => this.closeLevelEditor());
      on($('#levelSyncBtn'), 'click', () => this.syncLevels());
      on($('#levelResetBtn'), 'click', () => this.resetLevels());
      on($('#levelAddForm'), 'submit', (event) => {
        event.preventDefault();
        this.addLevel();
      });
      on($('#curatedLevelList'), 'click', (event) => this.handleLevelListClick(event));
      on($('#curatedLevelList'), 'change', (event) => this.handleLevelPriceChange(event));
      on($('#curatedLevelList'), 'keydown', (event) => {
        if (!event.target.matches('input[data-level-price]')) return;
        if (event.key === 'Enter') {
          event.preventDefault();
          this.handleLevelPriceChange(event);
        } else if (event.key === 'Escape') {
          event.preventDefault();
          event.target.blur();
          this.renderLevelsState(true);
        }
      });
      on($('#eventTrackFilter'), 'change', (event) => {
        this.eventTrackFilter = String(event.target.value || 'all');
        this.renderEvents();
      });
      on($('#traceTrackFilter'), 'change', (event) => {
        this.traceTrackFilter = String(event.target.value || 'all');
        this.renderTraces();
      });
      on($('#niftyTelegram'), 'change', () => {
        this.saveNotifySettings({ nifty_telegram_enabled: $('#niftyTelegram').checked });
      });
      on($('#niftyNotifyBasis'), 'change', () => {
        this.saveNotifySettings({ nifty_notify_basis: $('#niftyNotifyBasis').value });
      });
      on($('#niftyNotifyInterval'), 'change', () => {
        this.saveNotifySettings({ nifty_notify_interval_minutes: Number($('#niftyNotifyInterval').value) || 1 });
      });
      on($('#niftyTelegramTest'), 'click', () => this.sendTelegramTest());

      on($('#niftyMenuBtn'), 'click', openMobileNav);
      on($('#niftyRefreshBtn'), 'click', () => this.loadLive({ force: true }));
      on($('#niftyAutoPoll'), 'change', () => this.syncPolling());
      on($('#niftyPollInterval'), 'change', () => this.syncPolling());
      on($('#niftyNoticeClose'), 'click', () => {
        const notice = $('#niftyNotice');
        if (notice) notice.remove();
      });

      $$('[data-chart-style]').forEach((button) => {
        on(button, 'click', () => this.setChartStyle(button.dataset.chartStyle));
      });
      $$('[data-overlay]').forEach((button) => {
        on(button, 'click', () => this.toggleOverlay(button.dataset.overlay));
      });
      on($('#niftyChartReset'), 'click', () => {
        DeskCharts.resetView($('#niftyChart'));
      });
      $$('[data-draw-tool]').forEach((button) => {
        on(button, 'click', () => this.setDrawingTool(button.dataset.drawTool));
      });
      on($('#niftyDrawUndo'), 'click', () => DeskCharts.undoDrawing($('#niftyChart')));
      on($('#niftyDrawClear'), 'click', () => {
        DeskCharts.clearDrawings($('#niftyChart'));
        toast('Drawings cleared.', 'info', 1600);
      });
      on(document, 'desk:drawing-complete', () => this.syncDrawingButtons('cursor'));
      on(document, 'desk:drawing-tool-reset', () => this.syncDrawingButtons('cursor'));
      // Scope every desk toolbar query to #page-nifty: the generic chart panels
      // of other pages also use data-range / data-tool attributes.
      $$('#page-nifty [data-range]').forEach((button) => {
        on(button, 'click', () => this.setRange(button.dataset.range));
      });

      $$('#page-nifty [data-event-filter]').forEach((button) => {
        on(button, 'click', () => {
          this.eventFilter = button.dataset.eventFilter;
          this.syncEventFilterButtons();
          this.renderEvents();
        });
      });

      on($('#traceFilter'), 'change', (event) => {
        this.traceFilter = String(event.target.value || 'all');
        this.renderTraces();
      });
      on($('#traceCsvBtn'), 'click', () => this.downloadTraceCsv());
      on($('#setupTraceList'), 'click', (event) => {
        const button = event.target.closest('[data-trace-view]');
        if (!button) return;
        this.toggleLiveTraceView(button.dataset.traceView);
      });
      on($('#traceClearBtn'), 'click', () => this.clearTraceView());
      on($('#replayTraceFilter'), 'change', (event) => {
        this.replayTraceFilter = String(event.target.value || 'all');
        this.renderReplayTraces();
      });
      on($('#replayTraceList'), 'click', (event) => {
        const button = event.target.closest('[data-trace-view]');
        if (!button) return;
        this.viewReplayTrace(button.dataset.traceView);
      });
      on($('#replayTraceClearBtn'), 'click', () => this.clearReplayTraceView());
      on($('#replayTraceCsvBtn'), 'click', () => this.downloadTraceCsv('replay'));
      on($('#replayTraceTrackFilter'), 'change', (event) => {
        this.replayTraceTrackFilter = String(event.target.value || 'all');
        this.renderReplayTraces();
      });

      /* Replay Phase-1 tracks / level editor: the same controls and behaviour
         as the live desk, bound to the replayed session's curated ladder. */
      $$('[data-replay-track]').forEach((button) => {
        on(button, 'click', () => this.toggleReplayTrack(button.dataset.replayTrack));
      });
      on($('#replayLevelEditorBtn'), 'click', () => this.toggleReplayLevelEditor());
      on($('#replayLevelEditorClose'), 'click', () => this.closeReplayLevelEditor());
      on($('#replayLevelSyncBtn'), 'click', () => this.syncReplayLevels());
      on($('#replayLevelResetBtn'), 'click', () => this.resetReplayLevels());
      on($('#replayLevelAddForm'), 'submit', (event) => {
        event.preventDefault();
        this.addReplayLevel();
      });
      on($('#replayCuratedLevelList'), 'click', (event) => this.handleReplayLevelListClick(event));
      on($('#replayCuratedLevelList'), 'change', (event) => this.handleReplayLevelPriceChange(event));
      on($('#replayCuratedLevelList'), 'keydown', (event) => {
        if (!event.target.matches('input[data-level-price]')) return;
        if (event.key === 'Enter') {
          event.preventDefault();
          this.handleReplayLevelPriceChange(event);
        } else if (event.key === 'Escape') {
          event.preventDefault();
          event.target.blur();
          this.renderReplayLevelsState(true);
        }
      });

      /* Replay Phase 2/3 knobs: changing either re-runs the loaded session. */
      on($('#replayPhase2Trigger'), 'change', (event) => {
        this.replayTriggerBasis = String(event.target.value || 'close') === 'intrabar' ? 'intrabar' : 'close';
        if (this.replay) this.loadReplay({ keepIndex: this.replayIndex });
      });
      on($('#replayPhase3Select'), 'change', (event) => {
        this.replayOiThreshold = Number(event.target.value) === 15 ? 15 : 12;
        if (this.replay) this.loadReplay({ keepIndex: this.replayIndex });
      });

      /* Replay event log filters. */
      $$('[data-replay-event-filter]').forEach((button) => {
        on(button, 'click', () => {
          this.replayEventFilter = button.dataset.replayEventFilter;
          this.syncReplayEventFilterButtons();
          this.renderReplayEvents();
        });
      });
      on($('#replayEventTrackFilter'), 'change', (event) => {
        this.replayEventTrackFilter = String(event.target.value || 'all');
        this.renderReplayEvents();
      });

      /* Replay chart controls mirror the live chart head/tool row. */
      $$('[data-replay-chart-style]').forEach((button) => {
        on(button, 'click', () => this.setReplayChartStyle(button.dataset.replayChartStyle));
      });
      $$('[data-replay-overlay]').forEach((button) => {
        on(button, 'click', () => this.toggleReplayOverlay(button.dataset.replayOverlay));
      });
      on($('#replayChartReset'), 'click', () => DeskCharts.resetView($('#replayChart')));
      $$('[data-replay-draw-tool]').forEach((button) => {
        on(button, 'click', () => this.setReplayDrawingTool(button.dataset.replayDrawTool));
      });
      on($('#replayDrawUndo'), 'click', () => DeskCharts.undoDrawing($('#replayChart')));
      on($('#replayDrawClear'), 'click', () => {
        DeskCharts.clearDrawings($('#replayChart'));
        toast('Replay drawings cleared.', 'info', 1600);
      });
      on(document, 'desk:drawing-complete', () => this.syncReplayDrawingButtons('cursor'));
      on(document, 'desk:drawing-tool-reset', () => this.syncReplayDrawingButtons('cursor'));

      /* Replay option chain: click a strike to pin it on the replay chart. */
      on($('#replayChainTbody'), 'click', (event) => {
        const row = event.target.closest('tr[data-strike]');
        if (!row) return;
        const strike = Number(row.dataset.strike);
        if (!isFinite(strike)) return;
        const same = this.replayPinnedStrike === strike;
        this.replayPinnedStrike = same ? null : strike;
        $$('#replayChainTbody tr').forEach((item) => item.classList.toggle('strike-selected', !same && Number(item.dataset.strike) === strike));
        DeskCharts.pinStrike($('#replayChart'), this.replayPinnedStrike);
      });

      on($('#optionChainTbody'), 'click', (event) => {
        const row = event.target.closest('tr[data-strike]');
        if (!row) return;
        const strike = Number(row.dataset.strike);
        if (!isFinite(strike)) return;
        const same = this.pinnedStrike === strike;
        this.pinnedStrike = same ? null : strike;
        $$('#optionChainTbody tr').forEach((item) => item.classList.toggle('strike-selected', !same && Number(item.dataset.strike) === strike));
        DeskCharts.pinStrike($('#niftyChart'), this.pinnedStrike);
      });

      on($('#replayLoadBtn'), 'click', () => this.loadReplay());
      on($('#replayPlayBtn'), 'click', () => this.togglePlay());
      on($('#replayStepBtn'), 'click', () => { this.stopPlay(); this.stepReplay(this.replayIndex + 1); });
      on($('#replayResetBtn'), 'click', () => { this.stopPlay(); this.stepReplay(0); });
      on($('#replayScrubber'), 'input', (event) => {
        this.stopPlay();
        this.stepReplay(Number(event.target.value));
      });
      $$('[data-speed]').forEach((button) => {
        on(button, 'click', () => this.setSpeed(Number(button.dataset.speed) || 1));
      });
      // Optional replay OI scenario picker (#replayScenarioPicker, distinct from
      // the #replayScenarioSelect session picker); changing it only re-runs a
      // session that is already loaded — it never auto-loads one.
      const scenarioPicker = $('#replayScenarioPicker');
      if (scenarioPicker) {
        on(scenarioPicker, 'change', () => {
          this.replayScenario = normaliseReplayScenario(scenarioPicker.value || 'mixed');
          if (this.replay) this.loadReplay();
        });
      }
      this.syncReplayScenarioPicker();

      this.syncAtmosphere();
      this.syncChartGroups();
      this.syncChartButtons();
      this.syncRangeButtons();
      this.syncDrawingButtons(this.drawingTool);
      this.syncEventFilterButtons();
      this.syncSpeedButtons();
      this.syncVwapToggle();
      this.syncLevelEditorButton();
      this.loadOptions();
      this.loadLive();
      this.refreshTelegramStatus();
      this.syncPolling();
    },

    activate() {
      // init() already starts the first desk load, and the cold build is the
      // most expensive request the desk makes. Re-entering while it is in
      // flight must not queue a second copy (that also left the first payload
      // un-reconciled because pendingLive was set).
      if (this.initialized && !this.live && !this.loading) this.loadLive();
      this.syncChartGroups();
      this.syncReplayScenarioPicker();
      this.syncPolling();
    },

    // Leaving the page must stop the replay transport: the play timer is not
    // page-guarded and would keep stepping/mounting the hidden replay chart.
    deactivate() {
      this.stopPlay();
    },

    readTriggerBasis() {
      try {
        return localStorage.getItem('niftyTriggerBasis') === 'close' ? 'close' : 'intrabar';
      } catch (err) {
        return 'intrabar';
      }
    },

    readOiThreshold() {
      try {
        return Number(localStorage.getItem('niftyOiThreshold')) === 15 ? 15 : 12;
      } catch (err) {
        return 12;
      }
    },

    async saveNotifySettings(patch) {
      const data = await saveSettings(patch, { reload: false });
      const toggle = $('#niftyTelegram');
      if (!data) {
        if (toggle) toggle.checked = !!BOOT.settings.nifty_telegram_enabled;
        return;
      }
      toast('Notification setting saved.', 'success', 1800);
      this.refreshTelegramStatus();
    },

    async refreshTelegramStatus() {
      const chip = $('#niftyTelegramState');
      if (!chip) return;
      try {
        const data = await api('/api/telegram/status');
        const telegram = data.telegram || {};
        const notifier = data.notifier || {};
        const scheduler = data.scheduler || {};
        if (!telegram.configured) {
          chip.className = 'soft-pill warn';
          chip.textContent = 'Add Telegram keys to .env';
        } else if (!notifier.enabled) {
          chip.className = 'soft-pill muted';
          chip.textContent = 'Telegram paused';
        } else {
          chip.className = 'soft-pill pos';
          chip.textContent = scheduler.running
            ? `Armed · every ${notifier.interval_minutes || 1}m`
            : 'Armed · scheduler off';
        }
      } catch (err) {
        chip.className = 'soft-pill muted';
        chip.textContent = 'Status unavailable';
      }
    },

    async sendTelegramTest() {
      const button = $('#niftyTelegramTest');
      if (button) button.disabled = true;
      try {
        await api('/api/telegram/test', { method: 'POST', body: {} });
        toast('Test message sent to Telegram.', 'success');
      } catch (err) {
        const detail = (err.data && err.data.error) || err.message;
        toast(`Telegram test failed: ${detail}`, 'error', 8000);
      } finally {
        if (button) button.disabled = false;
        this.refreshTelegramStatus();
      }
    },

    syncPolling() {
      if (this.pollTimer) clearInterval(this.pollTimer);
      this.pollTimer = null;
      const toggle = $('#niftyAutoPoll');
      if (!toggle || !toggle.checked) return;
      const seconds = Number($('#niftyPollInterval')?.value) || 30;
      this.pollTimer = setInterval(() => {
        if (currentPage() !== 'nifty') return;
        if (document.visibilityState !== 'visible') return;
        this.loadLive({ silent: true });
      }, Math.max(10, seconds) * 1000);
    },

    /* ── live snapshot ────────────────────────────────────────────────── */
    async loadOptions() {
      try {
        const data = await api('/api/nifty/replay/options');
        this.options = data;
        const sessions = (data.sessions || []).slice().sort((a, b) => String(b.date).localeCompare(String(a.date))).slice(0, 24);
        this.sessionMap = {};
        sessions.forEach((session) => { this.sessionMap[String(session.date)] = session; });
        const select = $('#replayScenarioSelect');
        if (select) {
          if (sessions.length) {
            select.innerHTML = sessions.map((session) => {
              const character = CHARACTER_LABELS[session.character] || session.character || 'Session';
              return `<option value="${fmt.esc(session.date)}">${fmt.esc(session.label || session.date)} · ${fmt.esc(character)}</option>`;
            }).join('');
            setTimeout(() => { if (!this.replay) this.loadReplay({ initial: true, silent: true }); }, 60);
          } else {
            select.innerHTML = '<option value="">No cached sessions</option>';
          }
        }
      } catch (err) {
        toast(`Nifty replay catalog unavailable: ${err.message}`, 'warn');
      }
    },

    async loadLive({ force = false, silent = false } = {}) {
      if (this.loading) {
        // A refresh requested while a poll is in flight (level edit, track
        // toggle, explicit Refresh) must not be dropped: queue it and replay it
        // in the finally. A non-forced call during the *first* load is the
        // activate()/boot double-fire — never stack a second cold build.
        if (this.live || force) this.pendingLive = true;
        if (force) this.pendingLiveForce = true;
        return;
      }
      this.loading = true;
      const refreshIcon = $('#niftyRefreshBtn')?.querySelector('i');
      if (refreshIcon) refreshIcon.classList.add('fa-spin');
      try {
        const params = new URLSearchParams();
        if (force) params.set('force', '1');
        params.set('trigger', this.triggerBasis || 'intrabar');
        params.set('oi_threshold', String(this.oiThreshold || 12));
        params.set('tracks', this.tracks.join(','));
        const data = await api(`/api/nifty/live?${params.toString()}`);
        if (!data.ok) throw new Error(data.error || 'Nifty desk unavailable.');
        this.live = data;
        this.renderLive(data);
      } catch (err) {
        this.setDataStatus(this.live ? 'Refresh failed · previous snapshot' : 'Data unavailable', true);
        if (!silent) toast(`Nifty desk: ${err.message}`, 'error', 7000);
      } finally {
        this.loading = false;
        if (refreshIcon) refreshIcon.classList.remove('fa-spin');
        if (this.pendingLive) {
          const forceNext = this.pendingLiveForce;
          this.pendingLive = false;
          this.pendingLiveForce = false;
          setTimeout(() => this.loadLive({ force: forceNext }), 0);
        }
      }
    },

    renderLive(payload) {
      const chainSource = payload.chain?.source || payload.ticker?.oi_source || '';
      const candleSource = payload.ticker?.candle_source || payload.source || '';
      const degraded = payload.oi_gate?.usable === false || chainSource === 'synthetic' || chainSource === 'stale' || chainSource === 'none' || candleSource === 'none' || (candleSource === 'cache' && payload.market_open);
      this.setDataStatus(degraded ? 'Limited data' : 'Data ready', degraded);
      if (!this.pendingLive) {
        const basis = String(payload.trigger?.basis || '').toLowerCase();
        if (basis) {
          this.triggerBasis = basis === 'close' ? 'close' : 'intrabar';
          const select = $('#phase2Trigger');
          if (select && select.value !== this.triggerBasis) select.value = this.triggerBasis;
        }
        const oiThreshold = Number(payload.oi_gate?.threshold);
        if (isFinite(oiThreshold) && (oiThreshold === 12 || oiThreshold === 15)) {
          this.oiThreshold = oiThreshold;
          const select = $('#phase3Threshold');
          if (select && Number(select.value) !== oiThreshold) select.value = String(oiThreshold);
        }
      }
      this.renderTicker(payload.ticker || {}, payload);
      this.renderChain(payload.chain || {});
      this.renderTracks(payload);
      this.events = payload.events || [];
      this.renderEvents();
      this.traces = payload.traces || null;
      this.renderTraces();
      this.chartFull = this.normalizeChart(payload.chart, 'NIFTY 50');
      this.renderChart();
    },

    renderTracks(payload) {
      const trackMap = payload.tracks && typeof payload.tracks === 'object' ? payload.tracks : null;
      const enabled = trackMap && Array.isArray(trackMap.enabled) && trackMap.enabled.length
        ? trackMap.enabled.filter((track) => track === 'auto' || track === 'curated')
        : this.tracks;
      const sameSet = enabled.length === this.tracks.length
        && enabled.every((track) => this.tracks.includes(track));
      if (sameSet) this.trackLockUntil = 0;
      // A toggle click owns the state for a few seconds while its settings
      // round-trip and the next live poll arrive; don't let a stale payload
      // re-enable a track the user just switched off.
      if (enabled.length && Date.now() >= (this.trackLockUntil || 0)) {
        this.tracks = enabled;
      }
      this.levelsState = payload.levels_state || null;
      this.syncTrackControls();

      // Keep the raw value: Number(null) would become 0 and fabricate a
      // proximity reading; renderPhasePanels() treats null as missing.
      const spot = payload.ticker?.spot;
      if (trackMap && (trackMap.auto || trackMap.curated)) {
        const autoPayload = trackMap.auto || null;
        const curatedPayload = trackMap.curated || null;
        this.renderPhasePanels(autoPayload ? autoPayload.phases || {} : {}, {
          prefix: '',
          spot,
          levels: autoPayload?.levels?.items || [],
        });
        this.renderPhasePanels(curatedPayload ? curatedPayload.phases || {} : {}, {
          prefix: 'curated',
          spot,
          levels: curatedPayload?.levels?.items || [],
        });
        this.renderPaperTracks(trackMap);
      } else {
        // Older desk payloads still carry the single-track keys.
        this.renderPhasePanels(payload.phases || {}, { spot });
        this.renderPaper(payload.paper || {});
      }

      const counts = payload.levels_state?.counts || {};
      const levelText = this.tracks.length > 1
        ? `${counts.auto ?? 0} A + ${counts.curated ?? 0} C levels`
        : `${this.tracks[0] === 'curated' ? (counts.curated ?? 0) : (counts.auto ?? 0)} Levels Active`;
      setTonedText('niftyLevelCount', levelText);
      this.renderLevelsState();
    },

    syncTrackControls() {
      const active = Array.isArray(this.tracks) ? this.tracks : ['auto'];
      this.syncPressedState('#page-nifty .track-btn[data-track]', (button) => active.includes(button.dataset.track));
      $$('.track-panel[data-track-panel]').forEach((panel) => {
        panel.hidden = !active.includes(panel.dataset.trackPanel);
      });
      $$('.paper-track[data-paper-track]').forEach((panel) => {
        panel.hidden = !active.includes(panel.dataset.paperTrack);
      });
      $$('.phase-bodies:not(.replay-phase-bodies)').forEach((body) => {
        body.classList.toggle('single-track', active.length === 1);
      });
      // The paper grid needs the same collapse as the phase grid, otherwise the
      // surviving account keeps a half-width column (CSS: .paper-tracks.single-track).
      $$('.paper-tracks:not(.replay-paper-tracks)').forEach((tracks) => {
        tracks.classList.toggle('single-track', active.length === 1);
      });
      const autoOption = $('#eventTrackFilter')?.querySelector('option[value="auto"]');
      const curatedOption = $('#eventTrackFilter')?.querySelector('option[value="curated"]');
      if (autoOption) autoOption.disabled = !active.includes('auto');
      if (curatedOption) curatedOption.disabled = !active.includes('curated');
      const traceAuto = $('#traceTrackFilter')?.querySelector('option[value="auto"]');
      const traceCurated = $('#traceTrackFilter')?.querySelector('option[value="curated"]');
      if (traceAuto) traceAuto.disabled = !active.includes('auto');
      if (traceCurated) traceCurated.disabled = !active.includes('curated');
      if (this.eventTrackFilter !== 'all' && !active.includes(this.eventTrackFilter)) {
        this.eventTrackFilter = 'all';
        const select = $('#eventTrackFilter');
        if (select) select.value = 'all';
        this.renderEvents();
      }
      if (this.traceTrackFilter !== 'all' && !active.includes(this.traceTrackFilter)) {
        this.traceTrackFilter = 'all';
        const select = $('#traceTrackFilter');
        if (select) select.value = 'all';
        this.renderTraces();
      }
    },

    async toggleTrack(track) {
      if (track !== 'auto' && track !== 'curated') return;
      const next = this.tracks.includes(track)
        ? this.tracks.filter((item) => item !== track)
        : [...this.tracks, track];
      const ordered = ['auto', 'curated'].filter((item) => next.includes(item));
      if (!ordered.length) {
        toast('Keep at least one Phase-1 track enabled.', 'warn');
        return;
      }
      this.tracks = ordered;
      this.trackLockUntil = Date.now() + 5000;
      this.syncTrackControls();
      const data = await saveSettings({ nifty_level_tracks: ordered }, { reload: false });
      if (!data) {
        return;
      }
      toast(`Phase-1 tracks: ${ordered.map((item) => item.toUpperCase()).join(' + ')}`, 'success', 1800);
      this.loadLive({ force: false });
    },

    /* ── Phase-1 level editor ─────────────────────────────────────────── */
    toggleLevelEditor() {
      if (this.levelEditorOpen) this.closeLevelEditor();
      else this.openLevelEditor();
    },

    openLevelEditor() {
      const card = $('#levelEditorCard');
      if (!card) return;
      if (!this.levelsState) {
        toast('Levels are not loaded yet — refresh the desk first.', 'warn', 2600);
        return;
      }
      this.levelEditorOpen = true;
      card.hidden = false;
      this.syncLevelEditorButton();
      this.renderLevelsState(true);
      try { card.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } catch (err) { /* older browsers */ }
    },

    closeLevelEditor() {
      this.levelEditorOpen = false;
      const card = $('#levelEditorCard');
      if (card) card.hidden = true;
      this.syncLevelEditorButton();
    },

    // Disclosure state for the level-editor toggle (markup owns the label).
    syncLevelEditorButton() {
      const button = $('#levelEditorBtn');
      if (!button) return;
      button.setAttribute('aria-controls', 'levelEditorCard');
      button.setAttribute('aria-expanded', this.levelEditorOpen ? 'true' : 'false');
    },

    renderLevelsState(force = false) {
      const card = $('#levelEditorCard');
      if (!card || card.hidden) return;
      const focused = document.activeElement;
      if (!force && focused && card.contains(focused) && focused.tagName === 'INPUT') return;
      const state = this.levelsState;
      if (!state) {
        const host = $('#curatedLevelList');
        if (host) host.innerHTML = '<div class="event-empty">Levels unavailable.</div>';
        return;
      }
      const counts = state.counts || {};
      setTonedText('levelEditorRevision', `rev ${state.revision ?? 0}`);
      const seededAt = String(state.seeded_at || '').slice(11, 16);
      setTonedText(
        'levelEditorSeeded',
        state.seeded ? `Seeded${seededAt ? ` ${seededAt}` : ''}` : 'Not seeded',
        state.seeded ? 'pos' : 'warn',
      );
      setTonedText(
        'autoLevelMeta',
        `${state.auto?.count || 0} levels${state.spot != null ? ` · spot ${niftyNumber(state.spot, 2)}` : ''}`,
      );
      setTonedText(
        'curatedLevelMeta',
        `${state.curated?.count || 0} levels · ${counts.locked || 0} locked · ${counts.manual || 0} manual`,
      );

      const autoHost = $('#autoLevelList');
      if (autoHost) {
        const rows = state.auto?.items || [];
        autoHost.innerHTML = rows.length
          ? rows.map((row) => this.autoLevelRow(row)).join('')
          : '<div class="event-empty">No Auto levels for this session.</div>';
      }

      const curatedHost = $('#curatedLevelList');
      if (curatedHost) {
        const items = state.curated?.items || [];
        const removed = state.curated?.removed || [];
        if (!state.curated?.seeded) {
          curatedHost.innerHTML = '<div class="event-empty">Curated levels are not seeded yet.</div>';
        } else if (!items.length && !removed.length) {
          curatedHost.innerHTML = '<div class="event-empty">No curated levels. Add one below.</div>';
        } else {
          curatedHost.innerHTML = [
            ...items.map((row) => this.curatedLevelRow(row)),
            ...removed.map((row) => this.removedLevelRow(row)),
          ].join('');
        }
      }
    },

    autoLevelRow(row) {
      const bits = [];
      if (row.touches) bits.push(`${row.touches} touches`);
      if (row.major) bits.push('MAJOR');
      return `<div class="level-row auto">
        <span class="level-tag">${fmt.esc(row.tag || '—')}</span>
        <b class="level-price num">${niftyNumber(row.price, 2)}</b>
        <span class="level-meta">${fmt.esc(bits.join(' · '))}</span>
      </div>`;
    },

    curatedLevelRow(row) {
      const locked = Boolean(row.locked);
      const edited = Boolean(row.edited);
      const originPrice = row.origin_price != null ? Number(row.origin_price) : null;
      const delta = edited && originPrice != null ? Number(row.price) - originPrice : null;
      return `<div class="level-row curated${locked ? ' is-locked' : ''}" data-level-row="${fmt.esc(row.id)}">
        <button type="button" class="level-lock-btn${locked ? ' is-locked' : ''}" data-level-lock="${fmt.esc(row.id)}" data-locked="${locked}" title="${locked ? 'Unlock level' : 'Lock level'}" aria-label="${locked ? 'Unlock level' : 'Lock level'}"><i class="fa-solid ${locked ? 'fa-lock' : 'fa-lock-open'}"></i></button>
        <input class="input level-price-input" type="number" step="0.05" inputmode="decimal" value="${fmt.esc(row.price)}" data-level-price="${fmt.esc(row.id)}" ${locked ? 'disabled' : ''} aria-label="Level price">
        <span class="level-tag">${fmt.esc(row.tag || '—')}</span>
        <span class="level-source ${row.origin === 'manual' ? 'manual' : 'auto'}">${row.origin === 'manual' ? 'MANUAL' : 'AUTO'}${edited ? ' · EDITED' : ''}</span>
        ${delta != null ? `<span class="level-delta ${delta >= 0 ? 'pos' : 'neg'}">${delta >= 0 ? '+' : ''}${niftyNumber(delta, 2)}</span>` : ''}
        <button type="button" class="level-remove-btn" data-level-remove="${fmt.esc(row.id)}" title="Remove level" aria-label="Remove level"><i class="fa-solid fa-xmark"></i></button>
      </div>`;
    },

    removedLevelRow(row) {
      return `<div class="level-row removed">
        <span class="level-tag">${fmt.esc(row.tag || '—')}</span>
        <b class="level-price num">${niftyNumber(row.price, 2)}</b>
        <span class="level-meta">REMOVED</span>
        <button type="button" class="btn btn-sm" data-level-restore="${fmt.esc(row.id)}"><i class="fa-solid fa-rotate-left"></i> Restore</button>
      </div>`;
    },

    handleLevelListClick(event) {
      const lock = event.target.closest('[data-level-lock]');
      if (lock) {
        this.setLevelLock(lock.dataset.levelLock, lock.dataset.locked !== 'true');
        return;
      }
      const remove = event.target.closest('[data-level-remove]');
      if (remove) {
        this.removeLevel(remove.dataset.levelRemove);
        return;
      }
      const restore = event.target.closest('[data-level-restore]');
      if (restore) this.restoreLevel(restore.dataset.levelRestore);
    },

    handleLevelPriceChange(event) {
      const input = event.target.closest('input[data-level-price]');
      if (!input) return;
      const id = input.dataset.levelPrice;
      const price = Number(input.value);
      if (!isFinite(price) || price <= 0) {
        toast('Enter a valid level price.', 'warn');
        this.renderLevelsState(true);
        return;
      }
      const row = (this.levelsState?.curated?.items || []).find((item) => String(item.id) === String(id));
      if (row && Math.abs(Number(row.price) - price) < 0.001) return;
      this.updateLevelPrice(id, price);
    },

    async postLevels(action, body = {}) {
      if (this.levelBusy) return null;
      this.levelBusy = true;
      try {
        const data = await api(`/api/nifty/levels/${action}`, {
          method: 'POST',
          body: { session: this.levelsState?.session, ...body },
        });
        if (data?.levels_state) {
          this.levelsState = data.levels_state;
          this.renderLevelsState(true);
        }
        if (data?.warning) toast(data.warning, 'warn', 3200);
        this.loadLive({ force: false });
        return data;
      } catch (err) {
        toast(`Levels: ${err.message}`, 'error', 5200);
        this.renderLevelsState(true);
        return null;
      } finally {
        this.levelBusy = false;
      }
    },

    async setLevelLock(id, locked) {
      const data = await this.postLevels('lock', { id, locked });
      if (data) toast(locked ? 'Level locked.' : 'Level unlocked.', 'info', 1600);
    },

    async updateLevelPrice(id, price) {
      const data = await this.postLevels('update', { id, price });
      if (data) toast('Level updated.', 'success', 1600);
    },

    async removeLevel(id) {
      const data = await this.postLevels('remove', { id });
      if (data) toast('Level removed from the curated track.', 'info', 1800);
    },

    async restoreLevel(id) {
      const data = await this.postLevels('restore', { id });
      if (data) toast('Level restored.', 'success', 1800);
    },

    async addLevel() {
      const priceInput = $('#levelAddPrice');
      const tagInput = $('#levelAddTag');
      const price = Number(priceInput?.value);
      if (!isFinite(price) || price <= 0) {
        toast('Enter a valid level price.', 'warn');
        priceInput?.focus();
        return;
      }
      const data = await this.postLevels('add', { price, tag: tagInput?.value || '' });
      if (!data) return;
      if (priceInput) priceInput.value = '';
      if (tagInput) tagInput.value = '';
      toast('Level added to the curated track.', 'success', 2000);
    },

    async syncLevels() {
      const data = await this.postLevels('sync');
      if (!data) return;
      toast(`Synced · +${data.added || 0} added · ${data.updated || 0} updated · ${data.removed || 0} dropped`, 'success', 3200);
    },

    async resetLevels() {
      if (!window.confirm('Reset the curated ladder to the Auto ladder for this session?')) return;
      const data = await this.postLevels('reset');
      if (data) toast('Curated levels reset to Auto.', 'success', 2200);
    },

    setDataStatus(message, warning = false) {
      const status = $('#niftyDataStatus');
      const label = $('#niftyDataStatusText');
      if (label) label.textContent = message;
      if (status) status.classList.toggle('is-warning', warning);
    },

    renderTicker(ticker, payload) {
      setTonedText('heroSpotPrice', ticker.spot != null ? niftyNumber(ticker.spot, 2) : '—');
      const change = ticker.change == null ? NaN : Number(ticker.change);
      const pct = ticker.change_pct == null ? NaN : Number(ticker.change_pct);
      const changeTone = isFinite(pct) ? (pct >= 0 ? 'pos' : 'neg') : '';
      setTonedText('heroChange', `${isFinite(change) ? niftySigned(change) : '—'} (${isFinite(pct) ? fmt.pct(pct) : '—'})`, changeTone);
      const high = ticker.day_high == null ? NaN : Number(ticker.day_high);
      const low = ticker.day_low == null ? NaN : Number(ticker.day_low);
      const spot = ticker.spot == null ? NaN : Number(ticker.spot);
      setTonedText('heroDayRange', isFinite(high) && isFinite(low) ? `${niftyNumber(low, 1)} - ${niftyNumber(high, 1)}` : '—');
      const position = isFinite(spot) && isFinite(high) && isFinite(low) && high > low ? Math.max(0, Math.min(100, ((spot - low) / (high - low)) * 100)) : 0;
      const rangeBar = $('#heroRangeBar');
      if (rangeBar) rangeBar.style.width = `${position.toFixed(1)}%`;
      setTonedText('heroVix', ticker.vix != null ? niftyNumber(ticker.vix, 2) : '—', 'warn');
      const oiSource = payload.chain?.source || ticker.oi_source || '';
      const syntheticOi = oiSource === 'synthetic';
      setTonedText('heroPcrLabel', syntheticOi ? 'PCR (synthetic)' : 'PCR (OI)');
      setTonedText('heroMaxPainLabel', syntheticOi ? 'Max Pain (synthetic)' : 'Max Pain');
      setTonedText('heroPcr', ticker.pcr != null ? niftyNumber(ticker.pcr, 2) : '—', syntheticOi ? 'warn' : ticker.pcr >= 1 ? 'pos' : 'neg');
      const pcrTag = $('#heroPcrTag');
      if (pcrTag) {
        const pcr = ticker.pcr == null ? NaN : Number(ticker.pcr);
        const bullish = isFinite(pcr) && pcr >= 1.2;
        const bearish = isFinite(pcr) && pcr <= 0.8;
        pcrTag.textContent = syntheticOi ? 'Simulated' : !isFinite(pcr) ? '—' : bullish ? 'Bullish' : bearish ? 'Bearish' : 'Neutral';
        pcrTag.classList.toggle('neg', bearish);
        pcrTag.classList.toggle('warn', syntheticOi);
      }
      setTonedText('heroMaxPain', ticker.max_pain != null ? niftyNumber(ticker.max_pain, 0) : '—', 'violet');
      setTonedText('heroExpiry', ticker.expiry || '—');
      const candleStamp = ticker.candle_as_of ? niftyStamp(ticker.candle_as_of) : (ticker.as_of || '—');
      const oiStamp = ticker.oi_as_of ? niftyStamp(ticker.oi_as_of) : '—';
      setTonedText('heroCandleAsOf', `Candle ${candleStamp} · ${ticker.candle_source || payload.source || 'unknown'}`);
      setTonedText('heroOiAsOf', `OI ${oiStamp} · ${oiSource || 'unknown'}`);
      const flag = $('#heroMarketStatus');
      if (flag) {
        const open = Boolean(payload.market_open);
        flag.textContent = open ? 'MARKET OPEN' : (ticker.status || 'MARKET CLOSED');
        flag.classList.toggle('open', open);
      }
      setTonedText('chainMaxPainChip', `${syntheticOi ? 'Synthetic ' : ''}Max Pain: ${ticker.max_pain != null ? niftyNumber(ticker.max_pain, 0) : '—'}`, syntheticOi ? 'warn' : 'violet');
      setTonedText('phasePcrChip', `${syntheticOi ? 'Synthetic ' : ''}PCR: ${ticker.pcr != null ? niftyNumber(ticker.pcr, 2) : '—'}`, syntheticOi ? 'warn' : 'info');
      const levelsCount = ((this.live?.chart || {}).levels || []).length;
      setTonedText('niftyLevelCount', `${levelsCount} Levels Active`);
    },

    /* ── chart ────────────────────────────────────────────────────────── */
    normalizeChart(chart, label = 'NIFTY 50') {
      const volume = ((chart && chart.volume) || []).map((bar) => ({ time: bar.time, value: Number(bar.value) || 0, color: bar.color }));
      const volByTime = new Map(volume.map((bar) => [String(bar.time), bar.value]));
      // Volume rides on the candle so the OHLCV HUD can read it; zero stays 0
      // and niftyVolume() renders '—'.
      const candles = ((chart && chart.candles) || [])
        .map((bar) => ({
          time: bar.time,
          open: Number(bar.open),
          high: Number(bar.high),
          low: Number(bar.low),
          close: Number(bar.close),
          volume: Number(bar.volume) || volByTime.get(String(bar.time)) || 0,
        }))
        .filter((bar) => isFinite(bar.close));
      const vwapAvailable = volume.some((bar) => Number(bar.value) > 0);
      const first = candles.length ? candles[0].close : null;
      const last = candles.length ? candles[candles.length - 1].close : null;
      const highs = candles.map((bar) => bar.high).filter((value) => isFinite(value));
      const lows = candles.map((bar) => bar.low).filter((value) => isFinite(value));
      return {
        ok: candles.length > 0,
        symbol: label,
        unit: 'minutes',
        interval: 5,
        timeframe: '5m',
        candles,
        volume,
        levels: (chart && chart.levels) || [],
        markers: (chart && chart.markers) || [],
        vwap: vwapAvailable ? computeNiftyVwap(candles, volume) : [],
        vwapAvailable,
        ema20: computeNiftyEma(candles, 20),
        ema50: computeNiftyEma(candles, 50),
        meta: {
          bars: candles.length,
          last,
          first,
          change_pct: first ? ((last - first) / first) * 100 : 0,
          high: highs.length ? Math.max(...highs) : null,
          low: lows.length ? Math.min(...lows) : null,
          intraday: true,
        },
      };
    },

    renderChart({ fit = false } = {}) {
      if (!this.chartFull) return;
      const host = $('#niftyChart');
      if (!host) return;
      const sessions = niftySessions(this.chartFull.candles);
      const keep = Math.min(niftyRangeSessions(this.chartRange), sessions.length);
      const cutoff = keep >= sessions.length ? null : new Set(sessions.slice(-keep));
      const candles = cutoff ? this.chartFull.candles.filter((bar) => cutoff.has(niftyDayKey(bar.time))) : this.chartFull.candles;
      if (!candles.length) {
        host.innerHTML = '<div class="chart-error">No NIFTY candles available.</div>';
        return;
      }
      const volume = this.chartFull.volume.filter((bar) => candles.some((candle) => candle.time === bar.time));
      const payload = this.normalizeChart({ candles, volume, levels: this.chartFull.levels, markers: this.chartFull.markers }, 'NIFTY 50');
      const spot = candles[candles.length - 1].close;
      payload.levels = nearestNiftyLevels(this.chartFull.levels, spot, 6);
      // Zones draw the primary track only (Auto when enabled); markers for
      // both tracks are still rendered above the candles.
      const primaryTrack = this.tracks.includes('auto') ? 'auto' : 'curated';
      const primaryLevels = this.chartFull.levels.filter(
        (level) => String(level.variant || 'auto') === primaryTrack,
      );
      payload.zoneLevels = nearestNiftyLevels(primaryLevels, spot, 6);
      DeskCharts.mountWithPayload(host, payload, {
        minimal: true,
        priceLines: false,
        height: 460,
        showDrawings: true,
        chartStyle: this.chartStyle,
        overlays: this.overlays,
        fit,
        onHud: (candle) => this.updateHud(candle),
      });
      DeskCharts.setChartStyle(host, this.chartStyle);
      Object.entries(this.overlays).forEach(([key, value]) => DeskCharts.setOverlay(host, key, value));
      if (this.pinnedStrike !== null) DeskCharts.pinStrike(host, this.pinnedStrike);
      this.updateHud(candles[candles.length - 1]);
      this.syncVwapToggle();
      this.syncChartButtons();
      this.syncRangeButtons();
    },

    updateHud(candle) {
      if (!candle) return;
      const open = Number(candle.open);
      const close = Number(candle.close);
      const chg = open ? ((close - open) / open) * 100 : 0;
      setTonedText('hudO', niftyNumber(open, 2));
      setTonedText('hudH', niftyNumber(candle.high, 2), 'pos');
      setTonedText('hudL', niftyNumber(candle.low, 2), 'neg');
      setTonedText('hudC', niftyNumber(close, 2), chg >= 0 ? 'pos' : 'neg');
      setTonedText('hudV', niftyVolume(candle.volume), 'info');
      setTonedText('hudChg', fmt.pct(chg), chg >= 0 ? 'pos' : 'neg');
      // Accessible text alternative to the pointer-only HUD (markup: #niftyChartHint).
      const summary = document.getElementById('niftyChartOhlcSummary');
      if (summary) {
        summary.textContent = `O ${niftyNumber(open, 2)} · H ${niftyNumber(candle.high, 2)} · L ${niftyNumber(candle.low, 2)} · C ${niftyNumber(close, 2)} · Vol ${niftyVolume(candle.volume)}`;
      }
    },

    setChartStyle(style) {
      this.chartStyle = style;
      DeskCharts.setChartStyle($('#niftyChart'), style);
      this.syncChartButtons();
    },

    toggleOverlay(key) {
      if (!(key in this.overlays)) return;
      if (key === 'vwap' && this.chartFull && this.chartFull.vwapAvailable === false) {
        toast('VWAP needs traded volume; this index feed reports none, so the line is unavailable.', 'warn', 5200);
        return;
      }
      this.overlays[key] = !this.overlays[key];
      DeskCharts.setOverlay($('#niftyChart'), key, this.overlays[key]);
      this.syncChartButtons();
    },

    setRange(range) {
      if (this.selectedTraceId) this.clearTraceView({ silent: true });
      const wanted = niftyRangeSessions(range);
      const sessions = niftySessions((this.chartFull || {}).candles || []);
      if (isFinite(wanted) && sessions.length && sessions.length < wanted) {
        const pill = $(`#page-nifty [data-range="${range}"]`);
        const label = pill ? pill.textContent.trim() : range;
        toast(`${label} needs ${wanted} sessions; the loaded chart window has ${sessions.length}. Showing all loaded sessions.`, 'warn', 5200);
        range = 'all';
      }
      this.chartRange = range;
      // Switching the visible window is an explicit view change, so re-fit.
      this.renderChart({ fit: true });
    },

    /* Toggle buttons expose their state: one helper keeps aria-pressed (and the
       .active styling) in sync with the desk state at init and on every change. */
    syncPressedState(selector, isActive, attribute = 'aria-pressed') {
      $$(selector).forEach((button) => {
        const on = Boolean(isActive(button));
        button.classList.toggle('active', on);
        button.setAttribute(attribute, on ? 'true' : 'false');
      });
    },

    syncChartButtons() {
      this.syncPressedState('#page-nifty [data-chart-style]', (button) => button.dataset.chartStyle === this.chartStyle);
      this.syncPressedState('#page-nifty [data-overlay]', (button) => Boolean(this.overlays[button.dataset.overlay]));
    },

    /* The two `.segmented` toggle clusters have no group semantics in the
       markup (owned elsewhere), so name the groups programmatically for AT. */
    syncChartGroups() {
      $$('#page-nifty .segmented').forEach((group) => {
        const label = group.querySelector('[data-chart-style]') ? 'Chart style'
          : group.querySelector('[data-overlay]') ? 'Chart overlays'
            : '';
        if (!label) return;
        if (!group.hasAttribute('role')) group.setAttribute('role', 'group');
        if (!group.hasAttribute('aria-label')) group.setAttribute('aria-label', label);
      });
    },

    syncRangeButtons() {
      const sessions = niftySessions((this.chartFull || {}).candles || []);
      // Before the first payload there is no coverage to judge: show the default
      // range as selected, keep the pills enabled and say the chart is loading.
      // (Otherwise every pill claimed "needs 1 sessions" and none was active.)
      if (!this.chartFull) {
        $$('#page-nifty [data-range]').forEach((button) => {
          button.title = 'Loading chart…';
          button.setAttribute('aria-disabled', 'false');
        });
        this.syncPressedState('#page-nifty [data-range]', (button) => button.dataset.range === this.chartRange);
        return;
      }
      const coverable = {};
      $$('#page-nifty [data-range]').forEach((button) => {
        const wanted = niftyRangeSessions(button.dataset.range);
        const available = !isFinite(wanted) || sessions.length >= wanted;
        coverable[button.dataset.range] = available;
        button.title = available
          ? ''
          : `${button.textContent.trim()} needs ${wanted} session${wanted === 1 ? '' : 's'}; the loaded window has ${sessions.length}.`;
        button.setAttribute('aria-disabled', available ? 'false' : 'true');
      });
      // A pill is only "active" when the payload can actually cover it.
      this.syncPressedState('#page-nifty [data-range]', (button) => Boolean(coverable[button.dataset.range]) && button.dataset.range === this.chartRange);
    },

    // The VWAP toggle is pointless without traded volume: grey it out and say
    // why instead of drawing a cumulative mean labelled "VWAP".
    syncVwapToggle() {
      const button = $('#page-nifty [data-overlay="vwap"]');
      if (!button) return;
      const available = !(this.chartFull && this.chartFull.vwapAvailable === false);
      button.disabled = !available;
      button.style.opacity = available ? '' : '0.45';
      button.title = available
        ? 'Session-anchored VWAP on the typical price'
        : 'VWAP unavailable: the NIFTY index feed carries no traded volume.';
      button.setAttribute('aria-disabled', available ? 'false' : 'true');
    },

    syncEventFilterButtons() {
      this.syncPressedState('#page-nifty [data-event-filter]', (button) => button.dataset.eventFilter === this.eventFilter);
    },

    syncSpeedButtons() {
      this.syncPressedState('#page-nifty [data-speed]', (button) => Number(button.dataset.speed) === this.speed);
    },

    setDrawingTool(tool) {
      this.drawingTool = tool;
      this.syncDrawingButtons(tool);
      DeskCharts.setDrawingTool($('#niftyChart'), tool);
    },

    syncDrawingButtons(tool) {
      this.drawingTool = tool;
      this.syncPressedState('#page-nifty [data-draw-tool]', (button) => button.dataset.drawTool === tool);
    },

    /* ── option chain ─────────────────────────────────────────────────── */
    // Shared by the live chain and the replay mirror; ``ids`` maps the block to
    // the other card's element ids and ``pinned`` selects which strike is
    // highlighted (the two charts keep separate pinned strikes).
    renderChain(chain, { ids = null, pinned } = {}) {
      const map = ids || {
        title: 'chainTitle',
        sub: 'chainExpirySub',
        body: 'optionChainTbody',
        callTotal: 'chainCallTotal',
        putTotal: 'chainPutTotal',
        pcr: 'chainPcr',
        ratioCall: 'chainRatioCall',
        ratioPut: 'chainRatioPut',
      };
      // ``undefined`` means "the live desk's pinned strike"; an explicit null
      // means this chart has no pinned strike (the replay mirror passes it).
      const pinnedStrike = pinned === undefined ? this.pinnedStrike : pinned;
      const body = document.getElementById(map.body);
      if (!body) return;
      const source = String(chain.source || '');
      const title = source === 'synthetic' ? 'Synthetic OI · illustration' : source === 'stale' ? 'Stale Option Chain' : source === 'live' ? 'Live Option Chain' : 'Option Chain';
      setTonedText(map.title, title);
      const chainDescription = chain.note || `${chain.expiry || '—'} · OI in lakh contracts`;
      setTonedText(map.sub, `${chainDescription} · Click strike to highlight`);
      if (map.maxPain) {
        setTonedText(
          map.maxPain,
          `Max Pain: ${chain.max_pain != null ? niftyNumber(chain.max_pain, 0) : '—'}`,
          source === 'synthetic' ? 'warn' : 'violet',
        );
      }
      const rows = (chain.rows || []).slice().sort((a, b) => Number(a.strike) - Number(b.strike));
      if (!rows.length) {
        body.innerHTML = '<tr><td colspan="5" class="chain-empty">No option-chain snapshot available.</td></tr>';
      } else {
        body.innerHTML = rows.map((row) => {
          const callChg = row.call_oi_chg == null ? NaN : Number(row.call_oi_chg);
          const putChg = row.put_oi_chg == null ? NaN : Number(row.put_oi_chg);
          const callDelta = `<span class="oi-delta ${callChg > 0 ? 'up' : callChg < 0 ? 'down' : ''}">${isFinite(callChg) ? niftySigned(callChg, 2) : '—'}</span>`;
          const putDelta = `<span class="oi-delta ${putChg > 0 ? 'up' : putChg < 0 ? 'down' : ''}">${isFinite(putChg) ? niftySigned(putChg, 2) : '—'}</span>`;
          const classes = [row.atm ? 'atm' : '', row.max_pain ? 'max-pain' : '', pinnedStrike === Number(row.strike) ? 'strike-selected' : ''].filter(Boolean).join(' ');
          return `<tr data-strike="${Number(row.strike)}" class="${classes}">
            <td class="left"><span class="oi-cell"><span class="call-oi">${niftyNumber(row.call_oi, 2)}</span>${callDelta}</span></td>
            <td>${niftyNumber(row.call_ltp, 2)}</td>
            <td class="strike">${niftyNumber(row.strike, 0)}${row.max_pain ? ' <span class="strike-tag">★</span>' : ''}${row.atm ? '<span class="strike-tag">ATM</span>' : ''}</td>
            <td class="left">${niftyNumber(row.put_ltp, 2)}</td>
            <td class="right"><span class="oi-cell">${putDelta}<span class="put-oi">${niftyNumber(row.put_oi, 2)}</span></span></td>
          </tr>`;
        }).join('');
      }
      const totals = chain.totals || {};
      const callOi = totals.call_oi == null ? NaN : Number(totals.call_oi);
      const putOi = totals.put_oi == null ? NaN : Number(totals.put_oi);
      setTonedText(map.callTotal, isFinite(callOi) ? `${niftyNumber(callOi, 2)}L` : '—');
      setTonedText(map.putTotal, isFinite(putOi) ? `${niftyNumber(putOi, 2)}L` : '—');
      setTonedText(map.pcr, chain.pcr != null ? niftyNumber(chain.pcr, 2) : '—', (chain.pcr || 0) >= 1 ? 'pos' : 'neg');
      const total = (isFinite(callOi) ? callOi : 0) + (isFinite(putOi) ? putOi : 0);
      const callWidth = total ? (callOi / total) * 100 : 50;
      const callBar = document.getElementById(map.ratioCall);
      const putBar = document.getElementById(map.ratioPut);
      if (callBar) callBar.style.width = `${callWidth.toFixed(1)}%`;
      if (putBar) putBar.style.width = `${(100 - callWidth).toFixed(1)}%`;
      if (pinnedStrike === null) {
        const selected = body.querySelector('tr.strike-selected');
        if (selected) selected.classList.remove('strike-selected');
      }
    },

    /* ── phases / events / paper ──────────────────────────────────────── */
    renderPhases(phases) {
      this.renderPhasePanels(phases || {}, {
        spot: this.live?.ticker?.spot,
        levels: (this.live?.chart || {}).levels || [],
      });
    },

    /* Shared Phase 1/2/3 card renderer. The replay desk uses the same markup
       and wording as the live desk, only with a ``replay`` element prefix. */
    renderPhasePanels(phases, { prefix = '', spot = null, levels = [] } = {}) {
      const payload = phases || {};
      const idFor = (name) => (prefix ? `${prefix}${name.charAt(0).toUpperCase()}${name.slice(1)}` : name);
      const set = (name, value, tone) => setTonedText(idFor(name), value, tone);
      const setFlag = (name, text, tone) => {
        const el = document.getElementById(idFor(name));
        if (!el) return;
        el.textContent = text;
        el.className = `phase-flag ${tone || ''}`.trim();
      };
      const levelList = Array.isArray(levels) ? levels : [];
      const spotNum = niftyMaybeNumber(spot);
      const phase1 = payload.phase1 || {};
      // A genuinely missing level is JSON null; Number(null) is 0, which used to
      // print a fabricated "0.00" support/resistance and a bogus proximity.
      const support = niftyMaybeNumber(phase1.support);
      const resistance = niftyMaybeNumber(phase1.resistance);
      set('phaseSupport', isFinite(support) ? niftyNumber(support, 2) : '—', 'pos');
      set('phaseResistance', isFinite(resistance) ? niftyNumber(resistance, 2) : '—', 'neg');
      set('phaseBuild', phase1.build_ms != null ? `Build: ${niftyNumber(phase1.build_ms, 0)} ms` : 'Build: —');
      set('phaseLevelCount', `${phase1.level_count != null ? phase1.level_count : levelList.length} active`);
      const tagFor = (price) => {
        if (!isFinite(price)) return '';
        const nearest = levelList.slice().sort((a, b) => Math.abs(Number(a.price) - price) - Math.abs(Number(b.price) - price))[0];
        if (!nearest || Math.abs(Number(nearest.price) - price) > Math.max(5, price * 0.001)) return '';
        return String(nearest.title || '').trim().split(/\s+/)[0] || '';
      };
      const supportTag = document.getElementById(idFor('phaseSupportTag'));
      if (supportTag) supportTag.textContent = tagFor(support) ? `(${tagFor(support)})` : '';
      const resistanceTag = document.getElementById(idFor('phaseResistanceTag'));
      if (resistanceTag) resistanceTag.textContent = tagFor(resistance) ? `(${tagFor(resistance)})` : '';
      if (isFinite(support)) set('phaseSupportLabel', `Support (${niftyNumber(support, 0)})`);
      else set('phaseSupportLabel', 'Support');
      if (isFinite(resistance)) set('phaseResistanceLabel', `Resistance (${niftyNumber(resistance, 0)})`);
      else set('phaseResistanceLabel', 'Resistance');
      const proximity = isFinite(support) && isFinite(resistance) && isFinite(spotNum) && resistance > support;
      const pct = proximity ? Math.max(0, Math.min(100, ((spotNum - support) / (resistance - support)) * 100)) : null;
      const dot = document.getElementById(idFor('phaseProximityDot'));
      if (dot) {
        dot.style.display = proximity ? '' : 'none';
        if (proximity) dot.style.left = `${pct.toFixed(1)}%`;
      }
      // The track fill mirrors the dot for all three prefixes (live auto, live
      // curated, replay); it used to be a static 100% bar carrying no value.
      const fill = document.getElementById(idFor('phaseProximityFill'));
      if (fill) fill.style.width = proximity ? `${pct.toFixed(1)}%` : '0%';

      const phase2 = payload.phase2 || {};
      const stateTone = (state) => {
        const key = String(state || '').toLowerCase();
        if (key === 'armed') return 'warn';
        if (key === 'breakout' || key === 'triggered' || key === 'trigger') return 'pos';
        if (key === 'blocked' || key === 'invalidated') return 'neg';
        if (key === 'expired') return 'muted';
        if (key === 'wick') return 'warn';
        return '';
      };
      const stateFlag = (state) => {
        const key = String(state || '').toLowerCase();
        if (key === 'armed') return 'ARMED';
        if (key === 'breakout') return 'BREAKOUT';
        if (key === 'triggered' || key === 'trigger') return 'TRIGGER';
        if (key === 'blocked') return 'BLOCKED';
        if (key === 'expired') return 'EXPIRED';
        if (key === 'invalidated') return 'INVALID';
        if (key === 'wick') return 'WICK';
        return '';
      };
      const setSetup = (side) => {
        const data = phase2[side] || {};
        const label = data.label || 'Idle';
        const state = String(data.state || 'idle').toLowerCase();
        const tone = stateTone(state);
        const upper = side.toUpperCase();
        set(`pattern${upper}State`, label, tone);
        let detail = data.detail || 'No active breakout';
        if (data.active && data.since) detail = `${detail} · since ${data.since}`;
        set(`pattern${upper}Detail`, detail);
        setFlag(`pattern${upper}Flag`, stateFlag(state), tone);
      };
      setSetup('ce');
      setSetup('pe');

      const statusPill = document.getElementById(idFor('phase2Status'));
      if (statusPill) {
        const active = Array.isArray(phase2.active_sides) ? phase2.active_sides : [];
        let text = 'Scanning';
        let tone = '';
        if (active.length) {
          text = active.map((side) => {
            const item = phase2[String(side).toLowerCase()] || {};
            return `${side} ${item.state === 'armed' ? 'ARMED' : 'BREAKOUT'}`;
          }).join(' + ');
          tone = 'pos';
        } else {
          const latest = [['CE', phase2.ce], ['PE', phase2.pe]]
            .filter(([, item]) => item && item.last)
            .sort((a, b) => String(b[1].last.time || '').localeCompare(String(a[1].last.time || '')))[0];
          if (latest) {
            const [side, item] = latest;
            text = [side, item.label || item.last.kind, item.last.time].filter(Boolean).join(' ');
            tone = stateTone(item.state);
          }
        }
        statusPill.textContent = text;
        statusPill.className = `soft-pill ${tone}`.trim();
      }

      const setGate = (side) => {
        const data = (payload.phase3 || {})[side] || {};
        const gate = String(data.gate || 'WAITING').toUpperCase();
        const tone = gate === 'PASS' ? 'pos' : gate === 'BLOCK' ? 'neg' : 'warn';
        const upper = side.toUpperCase();
        set(`gate${upper}State`, gate, tone);
        const bits = [];
        if (data.strike != null) bits.push(`strike ${niftyNumber(data.strike, 0)}`);
        if (data.diff != null) bits.push(`diff ${niftyNumber(data.diff, 2)}`);
        if (data.threshold != null) bits.push(`min ${niftyNumber(data.threshold, 1)}`);
        set(`gate${upper}Detail`, data.detail || bits.join(' · ') || '—');
        const scope = String(data.scope || 'none');
        setFlag(
          `gate${upper}Flag`,
          scope === 'live' ? 'LIVE' : scope === 'last' ? 'LAST' : 'WAIT',
          scope === 'live' ? 'pos' : scope === 'last' ? 'warn' : '',
        );
      };
      setGate('ce');
      setGate('pe');
      const phase3 = payload.phase3 || {};
      const scopes = [phase3.ce?.scope, phase3.pe?.scope].filter(Boolean);
      const scope = scopes.includes('live') ? 'LIVE OI' : scopes.includes('last') ? 'LAST SETUP' : 'WAITING';
      set('phaseGateScope', scope, scope === 'LIVE OI' ? 'pos' : scope === 'LAST SETUP' ? 'warn' : '');
    },

    renderReplayPhases(step) {
      const phases = (step && step.phases) || {};
      const levels = ((step && step.levels) || []).filter((level) => String(level.style || 'solid') === 'solid');
      this.renderPhasePanels(phases, { prefix: 'replay', spot: step ? step.price : null, levels });
      const phase3 = phases.phase3 || {};
      const threshold = phase3.ce?.threshold != null ? Number(phase3.ce.threshold) : Number(phase3.pe?.threshold);
      setTonedText('replayPhase3Threshold', isFinite(threshold) ? `${niftyNumber(threshold, 0)}L` : '—', 'warn');
      const pcr = step && step.chain ? Number(step.chain.pcr) : NaN;
      setTonedText('replayPhasePcr', `PCR: ${isFinite(pcr) ? niftyNumber(pcr, 2) : '—'}`, 'info');
    },

    renderEvents() {
      this.renderEventBuckets(this.events || [], {
        filter: this.eventFilter,
        track: this.eventTrackFilter || 'all',
        logPrefix: 'phaseLog',
        metaPrefix: 'phaseLogMeta',
      });
    },

    /* Shared 01/02/03 event-log buckets. ``logPrefix`` lets the replay desk
       reuse the exact live wording/rows with its own element ids. */
    renderEventBuckets(events, { filter = 'all', track = 'all', logPrefix = 'phaseLog', metaPrefix = 'phaseLogMeta' } = {}) {
      const query = filter;
      const trackShort = (variant) => (String(variant || 'auto') === 'curated' ? 'C' : 'A');
      const trackLabel = (variant) => (String(variant || 'auto') === 'curated' ? 'CURATED' : 'AUTO');
      const tagFor = (event) => {
        const kind = String(event.kind || 'gate').toLowerCase();
        const status = String(event.status || '').toUpperCase();
        if (kind === 'gate') {
          if (status === 'PASS') return { label: 'PASS', tone: 'pass' };
          if (status === 'BLOCK') return { label: 'BLOCK', tone: 'block' };
          return { label: 'GATE', tone: 'gate' };
        }
        const tags = {
          levels: { label: 'LEVELS', tone: 'levels' },
          breakout: { label: 'BREAKOUT', tone: 'breakout' },
          armed: { label: 'ARMED', tone: 'armed' },
          trigger: { label: 'TRIGGER', tone: 'trigger' },
          blocked: { label: 'BLOCKED', tone: 'blocked' },
          expired: { label: 'EXPIRED', tone: 'expired' },
          wick: { label: 'WICK', tone: 'wick' },
          invalidated: { label: 'INVALID', tone: 'invalidated' },
        };
        return tags[kind] || { label: kind.toUpperCase(), tone: 'gate' };
      };
      const buckets = { 1: [], 2: [], 3: [] };
      (events || []).forEach((event) => {
        const kind = String(event.kind || '').toLowerCase();
        const variant = String(event.variant || 'auto');
        if (track !== 'all' && variant !== track) return;
        if (query !== 'all' && kind !== query) return;
        const fallback = kind === 'gate' ? 3 : kind === 'levels' ? 1 : 2;
        const phase = Number(event.phase) || fallback;
        if (!buckets[phase]) buckets[phase] = [];
        buckets[phase].push(event);
      });

      [1, 2, 3].forEach((phase) => {
        const list = buckets[phase] || [];
        const listHost = document.getElementById(`${logPrefix}${phase}`);
        const meta = document.getElementById(`${metaPrefix}${phase}`);
        const tag = list.length ? tagFor(list[list.length - 1]) : null;
        if (meta) {
          if (!list.length) {
            meta.textContent = query === 'all' ? 'No events' : 'No matches';
          } else {
            meta.textContent = `${list.length} event${list.length === 1 ? '' : 's'} · last ${list[list.length - 1].time || '—'} ${tag.label}`;
          }
        }
        if (!listHost) return;
        if (!list.length) {
          const suffix = track === 'all' ? '' : ` for ${trackLabel(track)}`;
          listHost.innerHTML = `<div class="event-empty">${query === 'all' ? `No events for this phase yet${suffix}.` : `No events for this filter${suffix}.`}</div>`;
          return;
        }
        listHost.innerHTML = list.slice().reverse().slice(0, 40).map((event) => {
          const itemTag = tagFor(event);
          const variant = String(event.variant || 'auto');
          return `<div class="event-row">
            <span class="track-badge ${fmt.esc(variant)}" title="${fmt.esc(trackLabel(variant))}">${trackShort(variant)}</span>
            <time>${fmt.esc(event.time || '—')} IST</time>
            <span class="event-text">${fmt.esc(event.text || '')}</span>
            <span class="event-tag ${fmt.esc(itemTag.tone)}">${fmt.esc(itemTag.label)}</span>
          </div>`;
        }).join('');
      });
    },

    renderTraces() {
      const host = $('#setupTraceList');
      if (!host) return;
      const payload = this.traces;
      if (!payload || !Array.isArray(payload.items)) {
        const basisChip = $('#traceBasisChip');
        if (basisChip) {
          basisChip.textContent = '—';
          basisChip.className = 'soft-pill';
        }
        const summary = $('#traceSummary');
        if (summary) {
          summary.textContent = 'Restart server';
          summary.className = 'soft-pill warn';
        }
        host.innerHTML = '<div class="event-empty">The desk backend is running an older build. Restart the Flask server to load the Setup Trace Log data.</div>';
        return;
      }
      const all = payload.items;
      const counts = payload.counts || {};
      const track = this.traceTrackFilter || 'all';
      const traceThreshold = Number(payload.oi_threshold || this.oiThreshold || 12);
      const basis = `${payload.basis_label || (this.triggerBasis === 'close' ? 'Bar close' : 'Intrabar')} · OI ${isFinite(traceThreshold) ? traceThreshold : 12}L`;
      const basisChip = $('#traceBasisChip');
      if (basisChip) {
        basisChip.textContent = basis;
        basisChip.className = `soft-pill ${this.triggerBasis === 'close' ? 'warn' : 'violet'}`.trim();
      }
      const summary = $('#traceSummary');
      if (summary) {
        if (!all.length) {
          summary.textContent = 'No setups yet';
          summary.className = 'soft-pill';
        } else {
          const noTrigger = (counts.expired || 0) + (counts.invalidated || 0);
          const parts = [
            `${counts.total || all.length} setup${(counts.total || all.length) === 1 ? '' : 's'}`,
            `${counts.passed || 0} pass`,
            `${counts.blocked || 0} blocked`,
            `${noTrigger} not triggered`,
          ];
          const byVariant = payload.by_variant || {};
          if (byVariant.auto || byVariant.curated) {
            const variantBits = [];
            if (byVariant.auto) variantBits.push(`A ${byVariant.auto.total || 0}`);
            if (byVariant.curated) variantBits.push(`C ${byVariant.curated.total || 0}`);
            if (variantBits.length) parts.unshift(variantBits.join(' / '));
          }
          if (counts.unknown) parts.push(`${counts.unknown} unknown`);
          if (counts.pending) parts.push(`${counts.pending} pending`);
          summary.textContent = parts.join(' · ');
          summary.className = `soft-pill ${counts.blocked ? 'neg' : counts.passed ? 'pos' : ''}`.trim();
        }
      }

      if (this.selectedTraceId && !all.some((trace) => String(trace.id) === String(this.selectedTraceId))) {
        this.selectedTraceId = null;
        DeskCharts.clearFocus($('#niftyChart'));
        this.syncTraceFocusChip();
      }
      const items = this.filterTraces(all, this.traceFilter, track);
      this.renderTraceRows(host, items, all.length, {
        viewable: true,
        selectedId: this.selectedTraceId,
        emptyMessage: 'No setups traced yet for this session. The first Phase-2 breakout will start one.',
      });
      this.syncTraceFocusChip();
    },

    filterTraces(items, filter, track = 'all') {
      const query = filter || 'all';
      return (items || []).filter((trace) => {
        if (track !== 'all' && String(trace.variant || 'auto') !== track) return false;
        if (query === 'all') return true;
        if (query === 'pass') return trace.result === 'PASS';
        if (query === 'block') return trace.result === 'BLOCK';
        if (query === 'pending') return trace.result === 'PENDING';
        if (query === 'not_triggered') return !trace.reached_phase3 && trace.result !== 'PENDING';
        return true;
      });
    },

    renderTraceRows(host, items, total, { viewable = false, selectedId = null, emptyMessage = '' } = {}) {
      if (!host) return;
      if (!items.length) {
        const message = total ? 'No setups match this filter.' : (emptyMessage || 'No setups traced yet.');
        host.innerHTML = `<div class="event-empty">${fmt.esc(message)}</div>`;
        return;
      }
      host.innerHTML = items.map((trace) => this.traceCard(trace, {
        viewable,
        selected: String(trace.id) === String(selectedId),
      })).join('');
    },

    syncTraceFocusChip() {
      const chip = $('#traceFocusChip');
      const clear = $('#traceClearBtn');
      const items = Array.isArray(this.traces?.items) ? this.traces.items : [];
      const trace = this.selectedTraceId
        ? items.find((item) => String(item.id) === String(this.selectedTraceId))
        : null;
      if (chip) {
        if (trace) {
          const p2 = trace.phase2 || {};
          const trigger = p2.trigger || {};
          const end = p2.end || {};
          const breakout = p2.breakout || {};
          const variant = String(trace.variant || 'auto') === 'curated' ? 'CURATED' : 'AUTO';
          const bits = [`${variant} · Viewing #${String(trace.seq || 0).padStart(2, '0')} ${trace.side}`];
          if (trigger.time) bits.push(`trigger ${trigger.time}`);
          else if (end.time) bits.push(`${end.kind || 'end'} ${end.time}`);
          else if (breakout.time) bits.push(`breakout ${breakout.time}`);
          const gate = String((trace.phase3 || {}).gate || '');
          if (gate && gate !== 'NOT_REACHED') bits.push(gate);
          chip.textContent = bits.join(' · ');
          chip.hidden = false;
        } else {
          chip.textContent = '—';
          chip.hidden = true;
        }
      }
      if (clear) clear.hidden = !trace;
    },

    traceCard(trace, { viewable = false, selected = false } = {}) {
      const esc = (value) => fmt.esc(value == null ? '' : String(value));
      const p1 = trace.phase1 || {};
      const p2 = trace.phase2 || {};
      const p3 = trace.phase3 || {};
      const paper = trace.paper || null;
      const side = String(trace.side || '').toUpperCase();
      const variant = String(trace.variant || 'auto');
      const variantLabel = variant === 'curated' ? 'CURATED' : 'AUTO';
      const sideClass = side === 'CE' ? 'ce' : 'pe';
      const result = String(trace.result || 'PENDING');
      const tone = String(trace.result_tone || '').toLowerCase();
      const seq = String(trace.seq || 0).padStart(2, '0');
      const breakout = p2.breakout || {};
      const armed = p2.armed || {};
      const trigger = p2.trigger || {};
      const wick = p2.wick || {};
      const end = p2.end || {};
      const startTime = breakout.time || '—';
      const finishTime = trigger.time || end.time || '';
      const range = finishTime ? `${startTime} → ${finishTime}` : `${startTime} → open`;
      const resultBits = [trace.result_label || result];

      const p1Title = p1.level != null ? niftyNumber(p1.level, 2) : '—';
      const p1Meta = [
        p1.tag,
        p1.kind,
        p1.level_count ? `${p1.level_count} levels` : '',
        p1.built_at ? `built ${p1.built_at}` : '',
      ].filter(Boolean).join(' · ') || 'No level context';

      let p2Title = 'Watching breakout';
      if (trigger.time) p2Title = `Trigger ${trigger.time} @ ${niftyNumber(trigger.entry, 2)}`;
      else if (end.time) p2Title = `${end.kind === 'expired' ? 'Expired' : 'Invalidated'} ${end.time}`;
      else if (armed.time) p2Title = `Armed ${armed.time}`;
      let p2Meta = '';
      if (trigger.time) {
        p2Meta = [
          trace.trigger_basis === 'close' ? 'Bar close' : 'Intrabar',
          armed.pullback != null ? `pullback ${niftyNumber(armed.pullback, 2)}` : '',
          `entry ${niftyNumber(trigger.entry, 2)}`,
        ].filter(Boolean).join(' · ');
      } else if (wick.time) {
        p2Meta = wick.text || `Wick ${wick.time}`;
      } else if (end.text) {
        p2Meta = end.text;
      } else if (armed.pullback != null) {
        p2Meta = `Trigger ${side === 'CE' ? 'above' : 'below'} ${niftyNumber(armed.trigger_level, 2)}`;
      } else {
        p2Meta = 'Waiting for pullback';
      }

      const gate = String(p3.gate || 'NOT_REACHED');
      const gateTone = gate === 'PASS' ? 'pass' : gate === 'BLOCK' ? 'block' : gate === 'UNKNOWN' ? 'unknown' : 'muted';
      const gateTitle = gate === 'NOT_REACHED' ? 'Not reached' : gate === 'UNKNOWN' ? 'Gate unknown' : gate;
      const sourceLabels = {
        live: `live ${p3.observed_at || ''}`,
        late_snapshot: `late snapshot ${p3.observed_at || ''}`,
        replay: `replay ${p3.observed_at || ''}`,
        none: 'not captured',
      };
      let gateMeta = sourceLabels[p3.source] || p3.source || '';
      if (p3.strike != null) gateMeta += ` · strike ${niftyNumber(p3.strike, 0)}`;
      if (p3.diff != null) gateMeta += ` · diff ${niftyNumber(p3.diff, 2)}L`;
      if (p3.threshold != null) gateMeta += ` · min ${niftyNumber(p3.threshold, 2)}L`;
      if (gate === 'NOT_REACHED') gateMeta = 'Phase 2 did not trigger';
      if (gate === 'UNKNOWN') gateMeta = p3.reason || gateMeta;

      let paperTitle = '—';
      let paperMeta = 'No paper trade';
      let paperTone = 'muted';
      if (paper) {
        const r = Number(paper.r);
        paperTitle = isFinite(r) ? `${r >= 0 ? '+' : ''}${r.toFixed(2)}R` : '—';
        paperTone = isFinite(r) ? (r >= 0 ? 'pass' : 'block') : 'muted';
        paperMeta = [
          paper.state === 'open' ? 'open mark' : 'closed',
          paper.reason || '',
          `${niftyNumber(paper.entry, 2)} → ${niftyNumber(paper.exit, 2)}`,
        ].filter(Boolean).join(' · ');
        if (paper.gate_applied === false) paperMeta += ' · phase-2 only';
      }

      const chips = (p2.events || []).map((event) => {
        const kind = String(event.kind || '').toLowerCase();
        return `<span class="trace-chip ${esc(kind)}">${esc(event.time || '—')} ${esc(kind)}</span>`;
      }).join('');

      const viewButton = viewable && trace.id != null
        ? `<button type="button" class="trace-view-btn${selected ? ' active' : ''}" data-trace-view="${esc(trace.id)}" title="Highlight this setup on the chart"><i class="fa-solid fa-crosshairs"></i>${selected ? 'Viewing' : 'View'}</button>`
        : '';
      return `<article class="trace-row${selected ? ' is-selected' : ''}" data-result="${esc(result)}" data-trace-id="${esc(trace.id)}">
        <div class="trace-row-head">
          <span class="trace-seq">#${esc(seq)}</span>
          <span class="trace-side ${sideClass}">${esc(side)}</span>
          <span class="track-badge ${esc(variant)}" title="${esc(variantLabel)} levels">${esc(variantLabel)}</span>
          <span class="trace-range">${esc(range)}</span>
          <span class="trace-result ${esc(tone)}">${esc(resultBits.join(' · '))}</span>
          ${viewButton}
        </div>
        <div class="trace-grid">
          <div class="trace-cell"><span>01 Levels</span><b>${esc(p1Title)}</b><small>${esc(p1Meta)}</small></div>
          <div class="trace-cell"><span>02 Pattern</span><b>${esc(p2Title)}</b><small>${esc(p2Meta)}</small></div>
          <div class="trace-cell"><span>03 OI Gate</span><b class="${gateTone}">${esc(gateTitle)}</b><small>${esc(gateMeta)}</small></div>
          <div class="trace-cell"><span>Paper</span><b class="${paperTone}">${esc(paperTitle)}</b><small>${esc(paperMeta)}</small></div>
        </div>
        <div class="trace-chip-row">${chips}</div>
      </article>`;
    },

    downloadTraceCsv(source = 'live') {
      const replayTraces = this.replay && this.replay.traces;
      const payload = (source === 'replay' ? replayTraces : this.traces) || {};
      const items = Array.isArray(payload.items) ? payload.items : [];
      if (!items.length) {
        toast(`No ${source === 'replay' ? 'replay ' : ''}setup traces to export yet.`, 'warn', 2600);
        return;
      }
      const header = [
        'date', 'id', 'seq', 'side', 'variant', 'result',
        'phase1_level', 'phase1_tag', 'phase1_kind', 'phase1_support', 'phase1_resistance', 'phase1_levels',
        'phase2_breakout', 'phase2_breakout_epoch', 'phase2_armed', 'phase2_armed_epoch', 'phase2_trigger', 'phase2_trigger_epoch', 'phase2_trigger_level', 'phase2_trigger_basis', 'phase2_outcome', 'phase2_wick', 'phase2_end', 'phase2_end_epoch',
        'phase3_gate', 'phase3_source', 'phase3_observed_at', 'phase3_strike', 'phase3_diff', 'phase3_threshold', 'phase3_reason',
        'paper_entry', 'paper_exit', 'paper_r', 'paper_reason', 'paper_state',
      ];
      const rows = items.map((trace) => {
        const p1 = trace.phase1 || {};
        const p2 = trace.phase2 || {};
        const p3 = trace.phase3 || {};
        const paper = trace.paper || {};
        const breakout = p2.breakout || {};
        const armed = p2.armed || {};
        const trigger = p2.trigger || {};
        const wick = p2.wick || {};
        const end = p2.end || {};
        return [
          trace.date, trace.id, trace.seq, trace.side, trace.variant || 'auto', trace.result,
          p1.level, p1.tag, p1.kind, p1.support, p1.resistance, p1.level_count,
          breakout.time, breakout.epoch, armed.time, armed.epoch, trigger.time, trigger.epoch, p2.trigger_level, trace.trigger_basis, p2.outcome, wick.text, end.text, end.epoch,
          p3.gate, p3.source, p3.observed_at, p3.strike, p3.diff, p3.threshold, p3.reason,
          paper.entry, paper.exit, paper.r, paper.reason, paper.state,
        ];
      });
      const cell = (value) => {
        let text = value == null ? '' : String(value);
        // User-editable level tags/notes reach this export: neutralise leading
        // spreadsheet formula characters so Excel/Sheets do not evaluate them.
        if (typeof value === 'string' && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
        return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
      };
      const csv = `\uFEFF${[header, ...rows].map((row) => row.map(cell).join(',')).join('\n')}`;
      const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      const prefix = source === 'replay' ? 'nifty-replay-setups' : 'nifty-setups';
      anchor.download = `${prefix}-${payload.date || payload.session_date || 'session'}-${payload.trigger_basis || 'intrabar'}.csv`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      toast(`Exported ${items.length} ${source === 'replay' ? 'replay ' : ''}setup traces.`, 'success', 2600);
    },

    /* ── setup trace → chart focus ────────────────────────────────────── */
    chartRangeCoversDate(date) {
      const day = String(date || '');
      if (!day) return true;
      const sessions = niftySessions((this.chartFull || {}).candles || []);
      if (!sessions.length) return false;
      const keep = Math.min(niftyRangeSessions(this.chartRange), sessions.length);
      return sessions.slice(-keep).includes(day);
    },

    chartFocusFromTrace(trace) {
      if (!trace) return null;
      const p1 = trace.phase1 || {};
      const p2 = trace.phase2 || {};
      const p3 = trace.phase3 || {};
      const side = String(trace.side || '').toUpperCase();
      const gate = String(p3.gate || '');
      const nodes = [p2.breakout, p2.armed, p2.wick, p2.trigger, p2.end].filter((node) => node && node.epoch != null);
      const epochs = nodes.map((node) => Number(node.epoch)).filter((value) => Number.isFinite(value));
      (Array.isArray(p2.events) ? p2.events : []).forEach((event) => {
        const value = Number(event && event.epoch);
        if (Number.isFinite(value)) epochs.push(value);
      });
      if (!epochs.length) return null;
      const start = Math.min(...epochs);
      const end = Math.max(...epochs);
      const levels = [];
      const pushLevel = (price, color, title, style, lineWidth) => {
        const value = Number(price);
        if (!Number.isFinite(value)) return;
        if (levels.some((level) => Math.abs(level.price - value) < 0.01)) return;
        levels.push({ price: value, color, title, style, lineWidth });
      };
      pushLevel(p1.level, '#38bdf8', `01 level ${p1.tag ? `${p1.tag} ` : ''}${niftyNumber(p1.level, 2)}`, 'solid', 2);
      pushLevel(p2.trigger_level, side === 'CE' ? '#22c55e' : '#ef4444', `02 trigger ${side}`, 'dashed', 1.5);
      pushLevel(p2.trigger && p2.trigger.entry, '#f59e0b', '02 trigger entry', 'dashed', 1.5);
      pushLevel(p3.strike, '#a78bfa', '03 gate strike', 'dashed', 1.5);

      const markers = [];
      const markerFor = (node, kind) => {
        if (!node || node.epoch == null) return;
        const time = Number(node.epoch);
        if (!Number.isFinite(time)) return;
        const shape = kind === 'breakout' || kind === 'trigger'
          ? (side === 'CE' ? 'arrowUp' : 'arrowDown')
          : (kind === 'expired' || kind === 'invalidated' ? 'square' : 'circle');
        const position = side === 'CE' ? 'belowBar' : 'aboveBar';
        const color = kind === 'trigger'
          ? (gate === 'PASS' ? '#22c55e' : gate === 'BLOCK' ? '#ef4444' : '#38bdf8')
          : (side === 'CE' ? '#22c55e' : '#ef4444');
        const labels = {
          breakout: 'BO',
          armed: 'AR',
          wick: 'WK',
          trigger: gate ? `TR ${gate}` : 'TR',
          expired: 'EXP',
          invalidated: 'INV',
        };
        markers.push({
          time,
          position,
          color,
          shape,
          text: labels[kind] || String(kind || 'END').toUpperCase().slice(0, 4),
        });
      };
      markerFor(p2.breakout, 'breakout');
      markerFor(p2.armed, 'armed');
      markerFor(p2.wick, 'wick');
      markerFor(p2.trigger, 'trigger');
      if (p2.end) markerFor(p2.end, String(p2.end.kind || 'end').toLowerCase());
      return { window: { from: start, to: end }, levels, markers };
    },

    toggleLiveTraceView(traceId) {
      if (this.selectedTraceId && String(this.selectedTraceId) === String(traceId)) {
        this.clearTraceView();
        return;
      }
      const items = Array.isArray(this.traces?.items) ? this.traces.items : [];
      const trace = items.find((item) => String(item.id) === String(traceId));
      if (!trace) return;
      const focus = this.chartFocusFromTrace(trace);
      if (!focus) {
        toast('This setup has no chart timestamps yet. Refresh the desk and try again.', 'warn', 4200);
        return;
      }
      const sessions = niftySessions((this.chartFull || {}).candles || []);
      if (trace.date && !sessions.includes(String(trace.date))) {
        toast('This setup is outside the loaded chart window.', 'warn', 4200);
        return;
      }
      if (!this.chartRangeCoversDate(trace.date)) {
        this.chartRange = 'all';
        this.renderChart();
      }
      this.selectedTraceId = trace.id;
      this.renderTraces();
      this.syncTraceFocusChip();
      DeskCharts.focusSetup($('#niftyChart'), focus);
      const chartCard = $('#niftyChart')?.closest('.nifty-chart-card');
      if (chartCard) chartCard.scrollIntoView({ behavior: 'smooth', block: 'center' });
      toast(`Setup #${String(trace.seq || 0).padStart(2, '0')} ${trace.side} highlighted on the live chart.`, 'info', 2400);
    },

    clearTraceView({ silent = false } = {}) {
      if (this.selectedTraceId) {
        this.selectedTraceId = null;
        DeskCharts.clearFocus($('#niftyChart'));
        this.renderTraces();
      }
      this.syncTraceFocusChip();
      if (!silent) toast('Setup highlight cleared.', 'info', 1800);
    },

    renderPaper(paper) {
      this.renderPaperPanel('', paper || {});
    },

    renderPaperTracks(trackMap) {
      const autoPaper = trackMap.auto?.paper || {};
      const curatedPaper = trackMap.curated?.paper || {};
      this.renderPaperPanel('', autoPaper);
      this.renderPaperPanel('curated', curatedPaper);
      const bits = [];
      if (trackMap.auto) bits.push(`A ${isFinite(Number(autoPaper.realized_r)) ? fmt.r(Number(autoPaper.realized_r)) : '—'}`);
      if (trackMap.curated) bits.push(`C ${isFinite(Number(curatedPaper.realized_r)) ? fmt.r(Number(curatedPaper.realized_r)) : '—'}`);
      const chip = $('#paperPnlChip');
      if (chip) {
        chip.textContent = `P&L: ${bits.join(' · ') || '—'}`;
        const a = Number(autoPaper.realized_r);
        const c = Number(curatedPaper.realized_r);
        chip.className = `soft-pill ${(a >= 0 && c >= 0) ? 'pos' : (a < 0 && c < 0) ? 'neg' : ''}`.trim();
      }
    },

    // ``ids`` lets the replay mirror reuse this renderer with its own element
    // ids; the live desk keeps the historical prefix-based scheme.
    renderPaperPanel(prefix, paper, ids = null) {
      const idFor = (name) => (prefix ? `${prefix}${name.charAt(0).toUpperCase()}${name.slice(1)}` : name);
      const map = ids || {
        open: idFor('paperOpen'),
        realized: idFor('paperRealized'),
        closed: idFor('paperClosed'),
        recent: idFor('paperRecent'),
        equity: idFor('paperEquity'),
        r: prefix ? idFor('paperR') : 'paperAutoR',
      };
      const open = paper.open_trade;
      const realized = Number(paper.realized_r);
      setTonedText(map.open, open ? `${open.side} @ ${niftyNumber(open.entry, 2)}` : '—');
      setTonedText(map.realized, isFinite(realized) ? fmt.r(realized) : '—', isFinite(realized) ? (realized >= 0 ? 'pos' : 'neg') : '');
      setTonedText(map.closed, paper.closed_trades != null ? String(paper.closed_trades) : '—');
      setTonedText(
        map.r,
        isFinite(realized) ? fmt.r(realized) : '—',
        isFinite(realized) ? (realized >= 0 ? 'pos' : 'neg') : '',
      );
      const host = document.getElementById(map.recent);
      if (host) {
        if (open) {
          host.innerHTML = `<div class="paper-recent">
            <div class="pr-head"><b class="pos"><span class="pulse-dot" style="display:inline-block;margin-right:4px"></span>${fmt.esc(open.side)} Trade Open</b><span class="num muted">${fmt.r(open.r)}</span></div>
            <div class="pr-rows"><span>Entry: ${niftyNumber(open.entry, 2)}</span><span>Stop-Loss: ${niftyNumber(open.stop, 2)}</span></div>
            <div class="pr-foot"><span class="muted">Target: ${niftyNumber(open.target, 2)}</span><span class="${(open.r || 0) >= 0 ? 'pos' : 'neg'}">${fmt.r(open.r)}</span></div>
          </div>`;
        } else if ((paper.trades || []).length) {
          const trade = paper.trades[paper.trades.length - 1];
          const r = Number(trade.r);
          host.innerHTML = `<div class="paper-recent">
            <div class="pr-head"><b class="${r >= 0 ? 'pos' : 'neg'}">${fmt.esc(trade.side)} Trade Closed</b><span class="num muted">${fmt.esc(trade.reason || '')}</span></div>
            <div class="pr-rows"><span>Entry: ${trade.entry != null ? niftyNumber(trade.entry, 2) : '—'}</span><span>Exit: ${trade.exit != null ? niftyNumber(trade.exit, 2) : '—'}</span></div>
            <div class="pr-foot"><span class="muted">Outcome: ${fmt.esc(trade.reason || 'closed')}</span><span class="${r >= 0 ? 'pos' : 'neg'}">${fmt.r(r)}</span></div>
          </div>`;
        } else {
          host.innerHTML = '<div class="paper-recent"><div class="pr-rows"><span class="muted">No paper trades in this session yet.</span></div></div>';
        }
      }
      const equityHost = document.getElementById(map.equity);
      if (equityHost) {
        const trades = paper.trades || [];
        let running = 0;
        const equity = [0, ...trades.map((trade) => { running += Number(trade.r) || 0; return running; })];
        const color = running >= 0 ? 'var(--pos)' : 'var(--neg)';
        equityHost.innerHTML = sparklineSvg(equity, color);
      }
    },

    /* ── replay setup trace log ───────────────────────────────────────── */
    renderReplayTraces() {
      const host = $('#replayTraceList');
      if (!host) return;
      const summary = $('#replayTraceSummary');
      const payload = this.replay && this.replay.traces;
      if (!this.replay) {
        if (summary) { summary.textContent = 'No replay loaded'; summary.className = 'soft-pill'; }
        host.innerHTML = '<div class="event-empty">Load a replay session to see its setups.</div>';
        this.syncReplayTraceFocusChip();
        return;
      }
      if (!payload || !Array.isArray(payload.items)) {
        if (summary) { summary.textContent = 'Unavailable'; summary.className = 'soft-pill warn'; }
        host.innerHTML = '<div class="event-empty">This replay payload has no setup traces.</div>';
        this.syncReplayTraceFocusChip();
        return;
      }
      const all = payload.items;
      const counts = payload.counts || {};
      if (summary) {
        if (!all.length) {
          summary.textContent = 'No setups in this session';
          summary.className = 'soft-pill';
        } else {
          const parts = [
            `${counts.total || all.length} setup${(counts.total || all.length) === 1 ? '' : 's'}`,
            `${counts.passed || 0} pass`,
            `${counts.blocked || 0} blocked`,
            `${(counts.expired || 0) + (counts.invalidated || 0)} not triggered`,
          ];
          const byVariant = payload.by_variant || {};
          if (byVariant.auto || byVariant.curated) {
            const variantBits = [];
            if (byVariant.auto) variantBits.push(`A ${byVariant.auto.total || 0}`);
            if (byVariant.curated) variantBits.push(`C ${byVariant.curated.total || 0}`);
            if (variantBits.length) parts.unshift(variantBits.join(' / '));
          }
          if (counts.unknown) parts.push(`${counts.unknown} unknown`);
          if (counts.pending) parts.push(`${counts.pending} pending`);
          summary.textContent = parts.join(' · ');
          summary.className = `soft-pill ${counts.blocked ? 'neg' : counts.passed ? 'pos' : ''}`.trim();
        }
      }
      setTonedText(
        'replayPhase2Basis',
        `${payload.basis_label || 'Bar close'} · OI ${Number(payload.oi_threshold || this.replayOiThreshold || 12)}L`,
      );
      if (this.selectedReplayTraceId && !all.some((trace) => String(trace.id) === String(this.selectedReplayTraceId))) {
        this.selectedReplayTraceId = null;
        DeskCharts.clearFocus($('#replayChart'));
      }
      const items = this.filterTraces(all, this.replayTraceFilter, this.replayTraceTrackFilter || 'all');
      this.renderTraceRows(host, items, all.length, {
        viewable: true,
        selectedId: this.selectedReplayTraceId,
        emptyMessage: 'No setups in this replay session yet.',
      });
      this.syncReplayTraceFocusChip();
    },

    syncReplayTraceFocusChip() {
      const chip = $('#replayTraceFocusChip');
      const clear = $('#replayTraceClearBtn');
      const items = Array.isArray(this.replay?.traces?.items) ? this.replay.traces.items : [];
      const trace = this.selectedReplayTraceId
        ? items.find((item) => String(item.id) === String(this.selectedReplayTraceId))
        : null;
      if (chip) {
        if (trace) {
          const p2 = trace.phase2 || {};
          const bits = [`Viewing #${String(trace.seq || 0).padStart(2, '0')} ${trace.side}`];
          if (p2.breakout && p2.breakout.time) bits.push(`BO ${p2.breakout.time}`);
          if (p2.trigger && p2.trigger.time) bits.push(`TR ${p2.trigger.time}`);
          else if (p2.end && p2.end.time) bits.push(`${p2.end.kind || 'end'} ${p2.end.time}`);
          const gate = String((trace.phase3 || {}).gate || '');
          if (gate && gate !== 'NOT_REACHED') bits.push(gate);
          chip.textContent = bits.join(' · ');
          chip.hidden = false;
        } else {
          chip.textContent = '—';
          chip.hidden = true;
        }
      }
      if (clear) clear.hidden = !trace;
    },

    replayTraceBar(trace) {
      const p2 = (trace && trace.phase2) || {};
      const nodes = [p2.trigger, p2.end, p2.armed, p2.breakout];
      const direct = nodes.find((node) => node && node.bar != null);
      if (direct) return Number(direct.bar);
      const steps = (this.replay && this.replay.steps) || [];
      for (const node of nodes) {
        if (!node || !node.time) continue;
        const index = steps.findIndex((step) => step.time === node.time);
        if (index >= 0) return index;
      }
      return null;
    },

    viewReplayTrace(traceId) {
      if (!this.replay) return;
      if (this.selectedReplayTraceId && String(this.selectedReplayTraceId) === String(traceId)) {
        this.clearReplayTraceView();
        return;
      }
      const items = Array.isArray(this.replay.traces?.items) ? this.replay.traces.items : [];
      const trace = items.find((item) => String(item.id) === String(traceId));
      if (!trace) return;
      const bar = this.replayTraceBar(trace);
      if (bar == null) {
        toast('This setup has no replay bar.', 'warn', 3200);
        return;
      }
      this.stopPlay();
      this.selectedReplayTraceId = trace.id;
      this.stepReplay(bar);
      const focus = this.chartFocusFromTrace(trace);
      if (focus) DeskCharts.focusSetup($('#replayChart'), focus);
      this.renderReplayTraces();
      const viewport = $('#replayChart')?.closest('.replay-viewport');
      if (viewport) viewport.scrollIntoView({ behavior: 'smooth', block: 'center' });
      const time = (this.replay.steps && this.replay.steps[bar] && this.replay.steps[bar].time) || '';
      toast(`Replay moved to ${time} · setup #${String(trace.seq || 0).padStart(2, '0')} ${trace.side} highlighted.`, 'info', 2600);
    },

    clearReplayTraceView({ silent = false } = {}) {
      if (this.selectedReplayTraceId) {
        this.selectedReplayTraceId = null;
        DeskCharts.clearFocus($('#replayChart'));
        this.renderReplayTraces();
      }
      this.syncReplayTraceFocusChip();
      if (!silent) toast('Replay setup highlight cleared.', 'info', 1800);
    },

    /* ── replay ───────────────────────────────────────────────────────── */
    // The replay OI scenario picker (#replayScenarioPicker, markup-owned) is
    // optional, so every access is null-guarded and the desk falls back to
    // `this.replayScenario`. NB: #replayScenarioSelect is the *session* select.
    readReplayScenario() {
      const picker = $('#replayScenarioPicker');
      if (!picker) return normaliseReplayScenario(this.replayScenario);
      return normaliseReplayScenario(picker.value || this.replayScenario);
    },

    syncReplayScenarioPicker() {
      const picker = $('#replayScenarioPicker');
      if (!picker) return;
      const scenario = normaliseReplayScenario(this.replayScenario);
      if (picker.value === scenario) return;
      const options = Array.from(picker.options || []);
      // Accept an option that spells the internal alias (e.g. value="pin").
      const match = options.find((option) => option.value === scenario)
        || options.find((option) => normaliseReplayScenario(option.value) === scenario);
      if (match) picker.value = match.value;
    },

    async loadReplay({ initial = false, silent = false, keepIndex = null } = {}) {
      const select = $('#replayScenarioSelect');
      const sessionDate = select?.value;
      if (!sessionDate) { if (!silent) toast('No replay session selected.', 'warn'); return; }
      const session = this.sessionMap[sessionDate] || {};
      const character = session.character || 'all';
      const button = $('#replayLoadBtn');
      if (button) button.disabled = true;
      try {
        const scenario = this.readReplayScenario();
        this.replayScenario = scenario;
        const params = new URLSearchParams({
          session: sessionDate,
          character,
          scenario,
          trigger: this.replayTriggerBasis === 'intrabar' ? 'intrabar' : 'close',
          oi_threshold: String(this.replayOiThreshold === 15 ? 15 : 12),
          tracks: (this.replayTracks.length ? this.replayTracks : ['auto']).join(','),
        });
        const data = await api(`/api/nifty/replay?${params.toString()}`);
        if (!data.ok) throw new Error(data.error || 'Replay unavailable.');
        this.stopPlay();
        const previousSession = this.replay?.session || null;
        this.replay = data;
        // Reflect the server's canonical ids in the pickers/telemetry.
        this.replayScenario = normaliseReplayScenario(data.scenario || scenario);
        this.syncReplayScenarioPicker();
        const basis = String(data.trigger?.basis || '').toLowerCase();
        if (basis) this.replayTriggerBasis = basis === 'intrabar' ? 'intrabar' : 'close';
        const servedThreshold = Number(data.oi_gate?.threshold);
        if (servedThreshold === 12 || servedThreshold === 15) this.replayOiThreshold = servedThreshold;
        const servedTracks = Array.isArray(data.tracks?.enabled)
          ? data.tracks.enabled.filter((track) => track === 'auto' || track === 'curated')
          : [];
        if (servedTracks.length) this.replayTracks = servedTracks;
        this.syncReplayBasisInputs();
        this.syncReplayThresholdInputs();
        this.syncReplayTrackControls();
        this.syncReplayChartButtons();
        this.selectedReplayTraceId = null;
        DeskCharts.clearFocus($('#replayChart'));
        this.syncReplayTraceFocusChip();
        const steps = data.steps || [];
        const sameSession = previousSession && previousSession === data.session;
        const startIndex = sameSession && keepIndex != null
          ? Math.max(0, Math.min(steps.length - 1, Number(keepIndex) || 0))
          : initial ? Math.min(45, Math.max(0, steps.length - 1)) : 0;
        const scrubber = $('#replayScrubber');
        if (scrubber) {
          scrubber.min = 0;
          scrubber.max = Math.max(0, steps.length - 1);
          scrubber.value = startIndex;
        }
        this.stepReplay(startIndex);
        this.renderReplayTraces();
        // A reload after a level edit must refresh the open editor's copy of
        // the curated ladder (the payload itself only carries level counts).
        if (this.replayLevelEditorOpen) this.loadReplayLevels({ silent: true });
        if (!silent) toast(`Replay loaded · ${data.session_label || data.session}.`, 'success', 2600);
      } catch (err) {
        if (!silent) toast(`Replay failed: ${err.message}`, 'error', 8000);
      } finally {
        if (button) button.disabled = false;
      }
    },

    stepReplay(index) {
      if (!this.replay || !(this.replay.steps || []).length) return;
      const steps = this.replay.steps;
      const bounded = Math.max(0, Math.min(steps.length - 1, index));
      this.replayIndex = bounded;
      const step = steps[bounded];
      const bars = (this.replay.bars || []).slice(0, bounded + 1);
      const payload = this.normalizeChart({ candles: bars, volume: [], levels: step.levels || [], markers: step.markers || [] }, 'NIFTY 50');
      // Zones follow the primary track (Auto when enabled), exactly like the
      // live chart; markers for both tracks still ride on the candles.
      const primaryVariant = this.replayTracks.includes('auto') ? 'auto' : 'curated';
      const primaryLevels = (step.tracks && step.tracks[primaryVariant] && step.tracks[primaryVariant].levels)
        || payload.levels;
      payload.zoneLevels = nearestNiftyLevels(primaryLevels, step.price, 6);
      const host = $('#replayChart');
      if (host) {
        DeskCharts.mountWithPayload(host, payload, {
          minimal: true,
          priceLines: false,
          height: 360,
          // Replay drawings use the same tools as the live desk, in their own
          // localStorage namespace so the two charts never share strokes.
          showDrawings: true,
          drawingNamespace: 'replay',
          chartStyle: this.replayChartStyle,
          overlays: this.replayOverlays,
          onHud: (candle) => this.updateReplayHud(candle),
        });
        DeskCharts.setChartStyle(host, this.replayChartStyle);
        Object.entries(this.replayOverlays).forEach(([key, value]) => DeskCharts.setOverlay(host, key, value));
        if (this.replayPinnedStrike !== null) DeskCharts.pinStrike(host, this.replayPinnedStrike);
      }
      setTonedText('replayBarNum', `${bounded + 1} / ${steps.length}`);
      setTonedText('replayPriceNum', step.price != null ? niftyNumber(step.price, 2) : '—', 'pos');
      const scrubber = $('#replayScrubber');
      if (scrubber) {
        scrubber.value = bounded;
        // U4: the scrubber's accessible name lives in the markup; its value text
        // is the simulated bar time, updated as the replay moves.
        scrubber.setAttribute('aria-valuetext', step.time ? `${step.time} IST` : `${bounded + 1}`);
      }
      if (steps.length) {
        setTonedText('replayStartLabel', steps[0].time || '09:15');
        setTonedText('replayEndLabel', steps[steps.length - 1].time || '15:30');
      }
      const phase3 = step.phases?.phase3 || {};
      const gateCE = String(phase3.ce?.gate || 'WAITING').toUpperCase();
      const gatePE = String(phase3.pe?.gate || 'WAITING').toUpperCase();
      // R4/W5: the row shows the replay *scenario* label (payload scenario id
      // through the options catalog) and keeps the session date visible.
      const scenarioLabel = replayScenarioLabel(this.replay, this.options || this.replay.options);
      const sessionLabel = this.replay.session_label || this.replay.session || '';
      setTonedText('telemetryScenario', [scenarioLabel, sessionLabel].filter(Boolean).join(' · ') || '—', 'violet');
      setTonedText('telemetryTime', step.time ? `${step.time} IST` : '—');
      setTonedText('telemetryPrice', step.price != null ? niftyNumber(step.price, 2) : '—', 'pos');
      setTonedText('telemetryCeGate', gateCE, gateCE === 'PASS' ? 'pos' : gateCE === 'BLOCK' ? 'neg' : 'warn');
      setTonedText('telemetryPeGate', gatePE, gatePE === 'PASS' ? 'pos' : gatePE === 'BLOCK' ? 'neg' : 'warn');
      const open = step.paper?.open_trade;
      setTonedText('telemetryTrade', open ? `Long ${open.side} @ ${niftyNumber(open.entry, 2)}` : '—', open ? 'pos' : '');
      const realized = Number(step.paper?.realized_r);
      const pnlEl = $('#telemetryPnl');
      if (pnlEl) {
        pnlEl.textContent = isFinite(realized) ? fmt.r(realized) : '—';
        pnlEl.classList.toggle('neg', isFinite(realized) && realized < 0);
      }
      this.renderReplayTracks(step);
      this.renderReplayChain(step.chain || {});
      this.renderReplayEvents(bounded);
      this.updateReplayLevelCount(step);
      this.setPlayButton(Boolean(this.playTimer));
      if (bounded >= steps.length - 1) this.stopPlay();
    },

    /* Replay Phase-1/2/3 mirror: the same Auto / Curated track panels as the
       live desk, driven by the replay step's per-track payload. */
    renderReplayTracks(step) {
      const tracks = (step && step.tracks) || null;
      const spot = step ? step.price : null;
      if (tracks && (tracks.auto || tracks.curated)) {
        const auto = tracks.auto || null;
        const curated = tracks.curated || null;
        this.renderPhasePanels(auto ? auto.phases || {} : {}, {
          prefix: 'replay',
          spot,
          levels: (auto && auto.levels) || [],
        });
        this.renderPhasePanels(curated ? curated.phases || {} : {}, {
          prefix: 'replayCurated',
          spot,
          levels: (curated && curated.levels) || [],
        });
      } else {
        this.renderReplayPhases(step);
      }

      const phases = (step && step.phases) || {};
      const phase3 = phases.phase3 || {};
      const threshold = phase3.ce?.threshold != null ? Number(phase3.ce.threshold) : Number(phase3.pe?.threshold);
      setTonedText('replayPhase3Threshold', isFinite(threshold) ? `${niftyNumber(threshold, 0)}L` : '—', 'warn');
      const pcr = step && step.chain ? Number(step.chain.pcr) : NaN;
      setTonedText('replayPhasePcr', `PCR: ${isFinite(pcr) ? niftyNumber(pcr, 2) : '—'}`, 'info');
      this.syncReplayBasisInputs();
      this.renderReplayPaper(step);
    },

    updateReplayLevelCount(step) {
      const tracks = (step && step.tracks) || {};
      const counts = {};
      ['auto', 'curated'].forEach((variant) => {
        const track = tracks[variant];
        if (!track) return;
        const count = track.level_count != null
          ? Number(track.level_count)
          : ((track.levels || []).length);
        counts[variant] = isFinite(count) ? count : 0;
      });
      const active = (this.replayTracks || []).filter((variant) => counts[variant] != null);
      if (active.length > 1) {
        setTonedText('replayLevelCount', `${counts.auto ?? 0} A + ${counts.curated ?? 0} C levels`);
      } else if (active.length === 1) {
        setTonedText('replayLevelCount', `${counts[active[0]] ?? 0} Levels Active`);
      } else {
        setTonedText('replayLevelCount', '0 Levels Active');
      }
    },

    syncReplayBasisInputs() {
      const select = $('#replayPhase2Trigger');
      const basis = this.replayTriggerBasis === 'intrabar' ? 'intrabar' : 'close';
      if (select && select.value !== basis) select.value = basis;
      setTonedText(
        'replayPhase2Basis',
        (this.replay && this.replay.trigger && this.replay.trigger.label)
          || (basis === 'close' ? 'Bar close' : 'Intrabar (wick break)'),
      );
    },

    syncReplayThresholdInputs() {
      const select = $('#replayPhase3Select');
      const threshold = this.replayOiThreshold === 15 ? 15 : 12;
      if (select && Number(select.value) !== threshold) select.value = String(threshold);
    },

    syncReplayTrackControls() {
      const active = Array.isArray(this.replayTracks) && this.replayTracks.length
        ? this.replayTracks
        : ['auto'];
      this.syncPressedState('[data-replay-track]', (button) => active.includes(button.dataset.replayTrack));
      $$('[data-replay-track-panel]').forEach((panel) => {
        panel.hidden = !active.includes(panel.dataset.replayTrackPanel);
      });
      $$('[data-replay-paper-track]').forEach((panel) => {
        panel.hidden = !active.includes(panel.dataset.replayPaperTrack);
      });
      $$('.replay-phase-bodies').forEach((body) => {
        body.classList.toggle('single-track', active.length === 1);
      });
      $$('.replay-paper-tracks').forEach((tracks) => {
        tracks.classList.toggle('single-track', active.length === 1);
      });
      ['auto', 'curated'].forEach((track) => {
        const option = $(`#replayEventTrackFilter option[value="${track}"]`);
        if (option) option.disabled = !active.includes(track);
        const traceOption = $(`#replayTraceTrackFilter option[value="${track}"]`);
        if (traceOption) traceOption.disabled = !active.includes(track);
      });
      if (this.replayEventTrackFilter !== 'all' && !active.includes(this.replayEventTrackFilter)) {
        this.replayEventTrackFilter = 'all';
        const select = $('#replayEventTrackFilter');
        if (select) select.value = 'all';
        this.renderReplayEvents();
      }
      if (this.replayTraceTrackFilter !== 'all' && !active.includes(this.replayTraceTrackFilter)) {
        this.replayTraceTrackFilter = 'all';
        const select = $('#replayTraceTrackFilter');
        if (select) select.value = 'all';
        this.renderReplayTraces();
      }
    },

    async toggleReplayTrack(track) {
      if (track !== 'auto' && track !== 'curated') return;
      const next = this.replayTracks.includes(track)
        ? this.replayTracks.filter((item) => item !== track)
        : [...this.replayTracks, track];
      const ordered = ['auto', 'curated'].filter((item) => next.includes(item));
      if (!ordered.length) {
        toast('Keep at least one replay Phase-1 track enabled.', 'warn');
        return;
      }
      this.replayTracks = ordered;
      this.syncReplayTrackControls();
      if (this.replay) await this.loadReplay({ silent: true, keepIndex: this.replayIndex });
      else this.stepReplay(this.replayIndex);
      toast(`Replay Phase-1 tracks: ${ordered.map((item) => item.toUpperCase()).join(' + ')}`, 'success', 1800);
    },

    /* ── replay Phase-1 level editor ──────────────────────────────────── */
    toggleReplayLevelEditor() {
      if (this.replayLevelEditorOpen) this.closeReplayLevelEditor();
      else this.openReplayLevelEditor();
    },

    openReplayLevelEditor() {
      const card = $('#replayLevelEditorCard');
      if (!card) return;
      if (!this.replay || !this.replay.session) {
        toast('Load a replay session before editing its levels.', 'warn', 2600);
        return;
      }
      this.replayLevelEditorOpen = true;
      card.hidden = false;
      this.syncReplayLevelEditorButton();
      if (this.replayLevelsState && this.replayLevelsState.session === this.replay.session) {
        this.renderReplayLevelsState(true);
      } else {
        this.loadReplayLevels();
      }
      try { card.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } catch (err) { /* older browsers */ }
    },

    closeReplayLevelEditor() {
      this.replayLevelEditorOpen = false;
      const card = $('#replayLevelEditorCard');
      if (card) card.hidden = true;
      this.syncReplayLevelEditorButton();
    },

    syncReplayLevelEditorButton() {
      const button = $('#replayLevelEditorBtn');
      if (!button) return;
      button.setAttribute('aria-controls', 'replayLevelEditorCard');
      button.setAttribute('aria-expanded', this.replayLevelEditorOpen ? 'true' : 'false');
    },

    async loadReplayLevels({ silent = false } = {}) {
      if (!this.replay || !this.replay.session) return null;
      try {
        const params = new URLSearchParams({ session: this.replay.session, source: 'replay' });
        const data = await api(`/api/nifty/levels?${params.toString()}`);
        if (!data.ok) throw new Error(data.error || 'Replay levels are unavailable.');
        this.replayLevelsState = data;
        this.renderReplayLevelsState(true);
        return data;
      } catch (err) {
        if (!silent) toast(`Replay levels: ${err.message}`, 'warn', 4200);
        const host = $('#replayCuratedLevelList');
        if (host && this.replayLevelEditorOpen) {
          host.innerHTML = '<div class="event-empty">Replay levels are unavailable for this session.</div>';
        }
        return null;
      }
    },

    renderReplayLevelsState(force = false) {
      const card = $('#replayLevelEditorCard');
      if (!card || card.hidden) return;
      const focused = document.activeElement;
      if (!force && focused && card.contains(focused) && focused.tagName === 'INPUT') return;
      const state = this.replayLevelsState;
      if (!state) {
        const host = $('#replayCuratedLevelList');
        if (host) host.innerHTML = '<div class="event-empty">Levels unavailable.</div>';
        return;
      }
      const counts = state.counts || {};
      setTonedText('replayLevelEditorRevision', `rev ${state.revision ?? 0}`);
      const seededAt = String(state.seeded_at || '').slice(11, 16);
      setTonedText(
        'replayLevelEditorSeeded',
        state.seeded ? `Seeded${seededAt ? ` ${seededAt}` : ''}` : 'Not seeded',
        state.seeded ? 'pos' : 'warn',
      );
      setTonedText(
        'replayAutoLevelMeta',
        `${state.auto?.count || 0} levels${state.spot != null ? ` · close ${niftyNumber(state.spot, 2)}` : ''}`,
      );
      setTonedText(
        'replayCuratedLevelMeta',
        `${state.curated?.count || 0} levels · ${counts.locked || 0} locked · ${counts.manual || 0} manual`,
      );

      const autoHost = $('#replayAutoLevelList');
      if (autoHost) {
        const rows = state.auto?.items || [];
        autoHost.innerHTML = rows.length
          ? rows.map((row) => this.autoLevelRow(row)).join('')
          : '<div class="event-empty">No Auto levels for this session.</div>';
      }

      const curatedHost = $('#replayCuratedLevelList');
      if (curatedHost) {
        const items = state.curated?.items || [];
        const removed = state.curated?.removed || [];
        if (!state.curated?.seeded) {
          curatedHost.innerHTML = '<div class="event-empty">Curated levels are not seeded yet.</div>';
        } else if (!items.length && !removed.length) {
          curatedHost.innerHTML = '<div class="event-empty">No curated levels. Add one below.</div>';
        } else {
          curatedHost.innerHTML = [
            ...items.map((row) => this.curatedLevelRow(row)),
            ...removed.map((row) => this.removedLevelRow(row)),
          ].join('');
        }
      }
    },

    handleReplayLevelListClick(event) {
      const lock = event.target.closest('[data-level-lock]');
      if (lock) {
        this.postReplayLevels('lock', { id: lock.dataset.levelLock, locked: lock.dataset.locked !== 'true' })
          .then((data) => { if (data) toast(lock.dataset.locked !== 'true' ? 'Replay level locked.' : 'Replay level unlocked.', 'info', 1600); });
        return;
      }
      const remove = event.target.closest('[data-level-remove]');
      if (remove) {
        this.postReplayLevels('remove', { id: remove.dataset.levelRemove })
          .then((data) => { if (data) toast('Replay level removed from the curated track.', 'info', 1800); });
        return;
      }
      const restore = event.target.closest('[data-level-restore]');
      if (restore) {
        this.postReplayLevels('restore', { id: restore.dataset.levelRestore })
          .then((data) => { if (data) toast('Replay level restored.', 'success', 1800); });
      }
    },

    handleReplayLevelPriceChange(event) {
      const input = event.target.closest('input[data-level-price]');
      if (!input) return;
      const id = input.dataset.levelPrice;
      const price = Number(input.value);
      if (!isFinite(price) || price <= 0) {
        toast('Enter a valid replay level price.', 'warn');
        this.renderReplayLevelsState(true);
        return;
      }
      const row = (this.replayLevelsState?.curated?.items || []).find((item) => String(item.id) === String(id));
      if (row && Math.abs(Number(row.price) - price) < 0.001) return;
      this.postReplayLevels('update', { id, price })
        .then((data) => { if (data) toast('Replay level updated.', 'success', 1600); });
    },

    async postReplayLevels(action, body = {}) {
      if (this.replayLevelBusy) return null;
      if (!this.replay || !this.replay.session) return null;
      this.replayLevelBusy = true;
      try {
        const data = await api(`/api/nifty/levels/${action}`, {
          method: 'POST',
          body: {
            session: this.replayLevelsState?.session || this.replay.session,
            source: 'replay',
            ...body,
          },
        });
        if (data?.levels_state) {
          this.replayLevelsState = data.levels_state;
          this.renderReplayLevelsState(true);
        }
        if (data?.warning) toast(data.warning, 'warn', 3200);
        await this.loadReplay({ silent: true, keepIndex: this.replayIndex });
        return data;
      } catch (err) {
        toast(`Replay levels: ${err.message}`, 'error', 5200);
        this.renderReplayLevelsState(true);
        return null;
      } finally {
        this.replayLevelBusy = false;
      }
    },

    async addReplayLevel() {
      const priceInput = $('#replayLevelAddPrice');
      const tagInput = $('#replayLevelAddTag');
      const price = Number(priceInput?.value);
      if (!isFinite(price) || price <= 0) {
        toast('Enter a valid replay level price.', 'warn');
        priceInput?.focus();
        return;
      }
      const data = await this.postReplayLevels('add', { price, tag: tagInput?.value || '' });
      if (!data) return;
      if (priceInput) priceInput.value = '';
      if (tagInput) tagInput.value = '';
      toast('Replay level added to the curated track.', 'success', 2000);
    },

    async syncReplayLevels() {
      const data = await this.postReplayLevels('sync');
      if (!data) return;
      toast(`Replay synced · +${data.added || 0} added · ${data.updated || 0} updated · ${data.removed || 0} dropped`, 'success', 3200);
    },

    async resetReplayLevels() {
      if (!window.confirm('Reset this replay session\'s curated ladder to its Auto ladder?')) return;
      const data = await this.postReplayLevels('reset');
      if (data) toast('Replay curated levels reset to Auto.', 'success', 2200);
    },

    /* ── replay chart controls ────────────────────────────────────────── */
    setReplayChartStyle(style) {
      this.replayChartStyle = style;
      DeskCharts.setChartStyle($('#replayChart'), style);
      this.syncReplayChartButtons();
    },

    toggleReplayOverlay(key) {
      if (!(key in this.replayOverlays)) return;
      if (key === 'vwap') {
        toast('VWAP needs traded volume; replayed NIFTY index bars report none, so the line is unavailable.', 'warn', 5200);
        return;
      }
      this.replayOverlays[key] = !this.replayOverlays[key];
      DeskCharts.setOverlay($('#replayChart'), key, this.replayOverlays[key]);
      this.syncReplayChartButtons();
    },

    syncReplayChartButtons() {
      this.syncPressedState('[data-replay-chart-style]', (button) => button.dataset.replayChartStyle === this.replayChartStyle);
      this.syncPressedState('[data-replay-overlay]', (button) => Boolean(this.replayOverlays[button.dataset.replayOverlay]));
      const vwap = $('#page-nifty [data-replay-overlay="vwap"]');
      if (vwap) {
        vwap.disabled = true;
        vwap.style.opacity = '0.45';
        vwap.title = 'VWAP unavailable: the NIFTY index feed carries no traded volume.';
        vwap.setAttribute('aria-disabled', 'true');
      }
    },

    setReplayDrawingTool(tool) {
      this.replayDrawingTool = tool;
      this.syncReplayDrawingButtons(tool);
      DeskCharts.setDrawingTool($('#replayChart'), tool);
    },

    syncReplayDrawingButtons(tool) {
      this.replayDrawingTool = tool;
      this.syncPressedState('[data-replay-draw-tool]', (button) => button.dataset.replayDrawTool === tool);
    },

    updateReplayHud(candle) {
      if (!candle) return;
      const open = Number(candle.open);
      const close = Number(candle.close);
      const chg = open ? ((close - open) / open) * 100 : 0;
      setTonedText('replayHudO', niftyNumber(open, 2));
      setTonedText('replayHudH', niftyNumber(candle.high, 2), 'pos');
      setTonedText('replayHudL', niftyNumber(candle.low, 2), 'neg');
      setTonedText('replayHudC', niftyNumber(close, 2), chg >= 0 ? 'pos' : 'neg');
      setTonedText('replayHudV', niftyVolume(candle.volume), 'info');
      setTonedText('replayHudChg', fmt.pct(chg), chg >= 0 ? 'pos' : 'neg');
      const summary = $('#replayChartOhlcSummary');
      if (summary) {
        summary.textContent = `O ${niftyNumber(open, 2)} · H ${niftyNumber(candle.high, 2)} · L ${niftyNumber(candle.low, 2)} · C ${niftyNumber(close, 2)} · Vol ${niftyVolume(candle.volume)}`;
      }
    },

    renderReplayChain(chain) {
      this.renderChain(chain || {}, {
        ids: {
          title: 'replayChainTitle',
          sub: 'replayChainExpirySub',
          body: 'replayChainTbody',
          callTotal: 'replayChainCallTotal',
          putTotal: 'replayChainPutTotal',
          pcr: 'replayChainPcr',
          ratioCall: 'replayChainRatioCall',
          ratioPut: 'replayChainRatioPut',
          maxPain: 'replayChainMaxPainChip',
        },
        pinned: this.replayPinnedStrike,
      });
    },

    renderReplayPaper(step) {
      const tracks = (step && step.tracks) || null;
      const auto = tracks && tracks.auto ? tracks.auto.paper || {} : null;
      const curated = tracks && tracks.curated ? tracks.curated.paper || {} : null;
      const autoIds = {
        open: 'replayPaperOpen',
        realized: 'replayPaperRealized',
        closed: 'replayPaperClosed',
        recent: 'replayPaperRecent',
        equity: 'replayPaperEquity',
        r: 'replayPaperAutoR',
      };
      const curatedIds = {
        open: 'replayCuratedPaperOpen',
        realized: 'replayCuratedPaperRealized',
        closed: 'replayCuratedPaperClosed',
        recent: 'replayCuratedPaperRecent',
        equity: 'replayCuratedPaperEquity',
        r: 'replayCuratedPaperR',
      };
      this.renderPaperPanel('', auto || (step && step.paper) || {}, autoIds);
      this.renderPaperPanel('', curated || {}, curatedIds);
      const bits = [];
      if (auto) bits.push(`A ${isFinite(Number(auto.realized_r)) ? fmt.r(Number(auto.realized_r)) : '—'}`);
      if (curated) bits.push(`C ${isFinite(Number(curated.realized_r)) ? fmt.r(Number(curated.realized_r)) : '—'}`);
      const chip = $('#replayPaperPnlChip');
      if (chip) {
        chip.textContent = `P&L: ${bits.join(' · ') || '—'}`;
        const a = Number(auto && auto.realized_r);
        const c = Number(curated && curated.realized_r);
        const tone = (a >= 0 && c >= 0 && bits.length) ? 'pos' : (a < 0 && c < 0 && bits.length) ? 'neg' : '';
        chip.className = `soft-pill ${tone}`.trim();
      }
    },

    syncReplayEventFilterButtons() {
      this.syncPressedState('[data-replay-event-filter]', (button) => button.dataset.replayEventFilter === this.replayEventFilter);
    },

    renderReplayEvents(index = this.replayIndex) {
      if (!this.replay) return;
      const steps = (this.replay && this.replay.steps) || [];
      const bounded = Math.max(0, Math.min(steps.length - 1, Number(index) || 0));
      this.replayEvents = [];
      for (let cursor = 0; cursor <= bounded; cursor += 1) {
        const events = (steps[cursor] && steps[cursor].events) || [];
        if (events.length) this.replayEvents = this.replayEvents.concat(events);
      }
      this.renderEventBuckets(this.replayEvents, {
        filter: this.replayEventFilter,
        track: this.replayEventTrackFilter || 'all',
        logPrefix: 'replayPhaseLog',
        metaPrefix: 'replayPhaseLogMeta',
        emptyMessage: 'Load a replay session to see its events.',
      });
    },


    /* U5: the play/pause icon and the accessible name must change together. */
    setPlayButton(playing) {
      const playButton = $('#replayPlayBtn');
      if (!playButton) return;
      playButton.innerHTML = playing ? '<i class="fa-solid fa-pause"></i>' : '<i class="fa-solid fa-play"></i>';
      playButton.setAttribute('aria-label', playing ? 'Pause replay' : 'Play replay');
      playButton.setAttribute('aria-pressed', playing ? 'true' : 'false');
    },

    togglePlay() {
      if (this.playTimer) { this.stopPlay(); return; }
      if (!this.replay) { this.loadReplay(); return; }
      const steps = this.replay.steps || [];
      if (!steps.length) return;
      // Play from the last bar restarts the session instead of flickering to a
      // no-op (the first tick used to hit stopPlay immediately).
      if (this.replayIndex >= steps.length - 1) this.stepReplay(0);
      const delay = { 1: 1000, 2: 500, 5: 200 }[this.speed] || 1000;
      this.playTimer = setInterval(() => {
        if (this.replayIndex >= (this.replay?.steps || []).length - 1) { this.stopPlay(); return; }
        this.stepReplay(this.replayIndex + 1);
      }, delay);
      this.setPlayButton(true);
    },

    stopPlay() {
      if (this.playTimer) clearInterval(this.playTimer);
      this.playTimer = null;
      this.setPlayButton(false);
    },

    setSpeed(speed) {
      this.speed = speed;
      this.syncSpeedButtons();
      if (this.playTimer) { this.stopPlay(); this.togglePlay(); }
    },

    /* ── atmosphere ───────────────────────────────────────────────────── */
    syncAtmosphere() {
      const active = BOOT.theme?.atmosphere || 'midnight';
      this.syncPressedState('#page-nifty .atmo-btn[data-atmosphere]', (button) => button.dataset.atmosphere === active);
      document.body.dataset.themeAtmosphere = active;
    },

    async setAtmosphere(key) {
      const name = ATMOSPHERE_THEMES[key];
      if (!name) return;
      try {
        const data = await api('/api/theme/apply', { method: 'POST', body: { name } });
        BOOT.theme = data.theme || BOOT.theme;
        if (window.DeskTheme && data.theme) window.DeskTheme.apply(data.theme);
        this.syncAtmosphere();
        if (window.DeskCharts) DeskCharts.applyThemeToAll();
        toast(`${name.replace(' Terminal', '')} atmosphere applied app-wide.`, 'success', 2400);
      } catch (err) {
        toast(err.message, 'error');
      }
    },
  };
  window.NiftyDesk = NiftyDesk;
  pageInit.nifty = () => NiftyDesk.init();

  // The Telegram settings page is self-contained in static/telegram.js.
  pageInit.telegram = () => {
    if (window.TelegramPage && typeof window.TelegramPage.init === 'function') {
      window.TelegramPage.init();
    }
  };
  pageInit.telegram.refresh = () => {
    if (window.TelegramPage && typeof window.TelegramPage.refresh === 'function') {
      window.TelegramPage.refresh();
    }
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
