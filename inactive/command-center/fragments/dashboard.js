  // ── Command Center ────────────────────────────────────────────────────
  function initCommandCenter() {
    const select = $('#ccChartSymbol');
    on(select, 'change', () => {
      const el = document.getElementById('ccChart');
      if (el && select.value) DeskCharts.mount(el, { symbol: select.value, range: 'today', cached: true });
    });
  }

  pageInit['command-center'] = initCommandCenter;

