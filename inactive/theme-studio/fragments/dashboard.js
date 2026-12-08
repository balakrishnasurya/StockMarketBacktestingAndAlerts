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
