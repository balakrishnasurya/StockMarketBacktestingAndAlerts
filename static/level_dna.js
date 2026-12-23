(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  if (!$('dnaForm')) return;
  const num = (v, digits = 2) => v == null ? '—' : Number(v).toLocaleString('en-IN', {maximumFractionDigits: digits});
  const pct = v => v == null ? '—' : `${num(v * 100, 1)}%`;
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const status = (message, error = false) => { $('dnaStatus').textContent = message; $('dnaStatus').classList.toggle('error', error); };
  async function api(url, options) {
    const response = await fetch(url, options);
    const data = await response.json();
    if (!response.ok || data.ok === false) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
  }
  function table(id, headings, rows) {
    $(id).innerHTML = `<thead><tr>${headings.map(h => `<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(cells => `<tr>${cells.map(c => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody>`;
  }
  async function render(result) {
    if (!result) { status('Choose a date range and profile your 13 levels to create the first report.'); return; }
    const m = result.metadata;
    const best = result.benchmarks[m.best_detector];
    $('dnaResults').hidden = false;
    $('dnaStats').innerHTML = [[13,'Manual levels'],[num(result.touch_events,0),'Historical touching candles'],[pct(best.f1),'Best detector F1'],[30,'Non-level controls']].map(([value,label]) => `<div class="dna-stat"><b>${esc(value)}</b><small>${esc(label)}</small></div>`).join('');
    $('dnaCoverage').textContent = `As-of close: ${m.as_of} · 5m: ${m.provenance.minutes.rows} bars · ${m.provenance.minutes.first} → ${m.provenance.minutes.last} · Daily through ${m.provenance.days.last}`;
    $('dnaWarnings').replaceChildren(...m.warnings.map(w => {const p=document.createElement('div');p.textContent=w;return p;}));
    $('dnaChart').src = `/api/level-dna/files/chart_levels_overlay.html?t=${Date.now()}`;
    table('dnaLevels',['Level','Tag','Touches','Samples +12','Bounce','Breakout','MFE median','MAE median','Rejection win / n','Retest win / n'],result.levels.map(r => [
      `<b class="dna-${esc(r.tag)}">${num(r.price,0)}</b>`,esc(r.tag),num(r.touch_count,0),num(r.reaction_n_12,0),pct(r.bounce_rate_12),pct(r.breakout_rate_12),num(r.mfe_median_12),num(r.mae_median_12),`${pct(r.rejection_win_rate)} / ${num(r.rejection_setup_n,0)}`,`${pct(r.retest_win_rate)} / ${num(r.retest_setup_n,0)}`]));
    const top = result.ranking.filter(r => r.feature_role === 'historical_descriptor').slice(0,12);
    table('dnaRanking',['Feature','Manual median','Control median','Effect |δ|','BH q'],top.map(r => [esc(r.feature),num(r.manual_median),num(r.control_median),num(r.discrimination,3),num(r.q_value_bh,4)]));
    table('dnaDetectors',['Detector','Precision','Recall','F1','MAE','Matched / 13'],Object.entries(result.benchmarks).map(([name,r]) => [esc(name),pct(r.precision),pct(r.recall),pct(r.f1),num(r.mae_to_nearest_manual),`${r.matched.length} / 13`]));
    table('dnaReactions',['Feature','Bounce n','Breakout n','Bounce median','Breakout median','Signed effect δ','BH q'],(result.reaction_ranking || []).slice(0,12).map(r => [esc(r.feature),num(r.bounce_n,0),num(r.breakout_n,0),num(r.bounce_median),num(r.breakout_median),num(r.rank_biserial,3),num(r.q_value_bh,4)]));
    $('dnaDownloads').innerHTML = result.files.map(name => `<a href="/api/level-dna/files/${encodeURIComponent(name)}?download=1">↓ ${esc(name)}</a>`).join('');
    const response = await fetch('/api/level-dna/files/AI_INFERENCE_REPORT.md');
    if (!response.ok) throw new Error('Could not load the inference report.');
    $('dnaReport').textContent = await response.text();
    status(`Research ready · ${m.best_detector} matched ${best.matched.length} of 13 levels.`);
  }
  async function load() {
    const data = await api('/api/level-dna');
    $('dnaStart').value = data.defaults.start; $('dnaEnd').value = data.defaults.end;
    $('dnaStart').max = data.defaults.end; $('dnaEnd').max = data.defaults.end;
    await render(data.result);
  }
  $('dnaForm').addEventListener('submit', async event => {
    event.preventDefault(); $('dnaRun').disabled = true; $('dnaProgress').hidden = false; $('dnaProgress').value = 0;
    try {
      status('Starting research…');
      const data = await api('/api/level-dna/run', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({start:$('dnaStart').value,end:$('dnaEnd').value,offline:$('dnaSource').value==='offline',options:{zone_mode:$('dnaMode').value,fixed_tolerance:Number($('dnaTolerance').value),atr_multiplier:Number($('dnaAtr').value)}})});
      let job = data.job;
      while (job.status === 'running') {
        status(job.message); $('dnaProgress').value = job.progress;
        await new Promise(resolve => setTimeout(resolve,1000));
        job = (await api(`/api/jobs/${encodeURIComponent(job.id)}`)).job;
      }
      if (job.status !== 'done') throw new Error(job.error || 'Research failed.');
      await render((await api('/api/level-dna')).result);
    } catch (error) { status(error.message, true); }
    finally { $('dnaRun').disabled = false; $('dnaProgress').hidden = true; }
  });
  load().catch(error => status(error.message, true));
})();
