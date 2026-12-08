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

