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

