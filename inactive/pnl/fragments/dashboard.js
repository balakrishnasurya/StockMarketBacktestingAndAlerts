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

