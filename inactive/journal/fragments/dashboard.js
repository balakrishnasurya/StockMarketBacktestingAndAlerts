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

