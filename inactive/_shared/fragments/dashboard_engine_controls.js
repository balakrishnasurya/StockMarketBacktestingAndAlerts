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
