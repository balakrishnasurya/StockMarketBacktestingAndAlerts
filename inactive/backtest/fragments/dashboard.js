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

