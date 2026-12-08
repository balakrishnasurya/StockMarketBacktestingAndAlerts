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

