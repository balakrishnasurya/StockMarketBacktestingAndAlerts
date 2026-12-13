/* Separate Phase 2 Lab page: case editor, engine playback, and review log. */
(function () {
  'use strict';
  const root = document.getElementById('page-phase2_lab');
  if (!root) return;
  const $ = (selector) => root.querySelector(selector);
  const state = { initialized: false, cases: [], rules: {}, defaults: {}, selected: null, caseData: null, draft: null, run: null, position: 0, previewFocus: null, timer: null, countdown: null, playing: false, playbackId: null, replayComplete: false, replaySendingId: null, replaySeen: new Set(), replayRows: [], replaySettings: null, chart: null, series: null, priceLines: [], chartViewportKey: null, dirty: false, source: null, codeFocusLine: null, codeView: 'full', engine: null, fixLabels: {}, comparison: null, baselineId: null, baselineManual: false, prompt: null, fixBusy: false, coverage: null, coverageFile: 'nifty_three_phase.py', coverageFilter: 'all', checkedHunks: new Set(), reviewedLines: new Set(), expectations: null };
  const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  const show = (message, kind = 'info') => window.DeskToast ? window.DeskToast(message, kind) : ($('#labEditHint').textContent = message);
  async function api(url, method = 'GET', body) {
    const options = { method, cache: 'no-store', headers: {} };
    if (body !== undefined) { options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(body); }
    const response = await fetch(url, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) {
      const error = new Error(data.error || `Request failed (${response.status})`);
      error.status = response.status;
      throw error;
    }
    return data;
  }
  const currentCase = () => state.cases.find((item) => item.id === state.selected);
  const num = (value) => Number(value).toLocaleString('en-IN', { maximumFractionDigits: 2 });
  const fixLabel = (status) => state.fixLabels[status] || ({ not_started: 'Not started', prompt_ready: 'Prompt ready', change_detected: 'Change detected', retest_passed: 'Retest passed', verified_fixed: 'Verified fixed', reopened: 'Reopened', reviewed_correct: 'Reviewed correct', documentation_verified: 'Documentation verified' })[status] || status || 'Not started';
  const shortHash = (value) => String(value || '').slice(0, 8) || '—';
  const currentFix = () => state.caseData?.fix || { status: 'not_started', status_label: 'Not started', allowed: [], stale: false };
  function setEngine(engine) {
    state.engine = engine || null;
    const banner = $('#labEngineBanner');
    if (!engine) { banner.hidden = true; return; }
    const restart = Boolean(engine.restart_required);
    banner.hidden = !restart;
    banner.classList.toggle('is-blocked', restart);
    $('#labEngineTitle').textContent = restart ? 'Restart required' : 'Engine matches disk';
    if (restart) {
      const changed = (engine.changed_files || []).map((item) => `${item.file}: loaded ${shortHash(item.loaded)}, disk ${shortHash(item.disk)}`).join(' · ');
      $('#labEngineText').textContent = `The Flask process is still running code loaded earlier. ${changed}. Restart the server, refresh this page, then run the case again.`;
    } else {
      const files = (engine.loaded || []).map((item) => `${item.file} ${shortHash(item.sha256)}`).join(' · ');
      $('#labEngineText').textContent = `Loaded engine ${files}.`;
    }
    const runButton = $('#labRunCase');
    runButton.disabled = restart;
    runButton.title = restart ? 'Restart the Flask server before running a new comparison' : '';
  }
  function setCompareBadge(label, tone = '') {
    const badge = $('#labCompareBadge');
    badge.textContent = label;
    badge.className = `lab-chip ${tone}`;
  }
  function reviewForRun(runId) {
    if (!runId) return null;
    if (state.caseData?.last_review?.run_id === runId) return state.caseData.last_review;
    return state.caseData?.last_review || null;
  }
  function activeReviewRunId() {
    if (!state.run) return null;
    if (state.caseData?.last_review?.run_id) return state.caseData.last_review.run_id;
    return state.run.id;
  }
  function markDirty() {
    state.dirty = true;
    $('#labCaseQuestion').textContent = $('#labQuestion').value.trim();
    $('#labCaseAssumption').textContent = 'These edits have not been run through the engine yet.';
    $('#labCaseChallenge').textContent = 'Save and run the case, then compare the edited candles with the code response.';
    $('#labCaseFocus').textContent = 'Unsaved edits · chart candle times still show the saved case.';
    $('#labEditHint').textContent = 'Unsaved edits';
    if (state.run) $('#labRunSummary').textContent = 'Unsaved edits — playback still shows the last saved run.';
    $('#labSaveReview').disabled = true;
    $('#labReviewJump').disabled = true;
    $('#labPromptPreview').disabled = true;
    $('#labCompareRun').disabled = true;
    $('#labFixStatus').disabled = true;
    $('#labSendTest').disabled = true;
    ['#labConfirmSuggestion', '#labMarkIncorrect', '#labAddNote'].forEach((selector) => { $(selector).disabled = true; });
    $('#labSignals').querySelectorAll('[data-send]').forEach((button) => { button.disabled = true; });
    if (state.comparison) $('#labCompareNotice').textContent = 'Unsaved case edits are not part of the compared fixture. Save the case and run it again before trusting this comparison.';
    renderCodeFocus();
  }
  function datePlusFive(value) {
    const match = String(value || '').match(/^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d)$/);
    if (!match) return '';
    const [, year, month, day, hour, minute] = match;
    return new Date(Date.UTC(+year, +month - 1, +day, +hour, +minute + 5)).toISOString().slice(0, 16).replace('T', ' ');
  }
  function suggestedEvents(bar) {
    return ['CE', 'PE'].flatMap((side) => String(bar[`expected_${side.toLowerCase()}`] || '').split(',').map((kind) => kind.trim()).filter(Boolean).map((kind) => `${side} ${kind}`));
  }
  function focusCandleIndex(caseData) {
    const bars = caseData.bars || [];
    if (!bars.length) return 0;
    const rule = caseData.rule;
    if (rule === 'session') return bars.length - 1;
    if (rule === 'cooldown') {
      const firstTrigger = bars.findIndex((bar) => suggestedEvents(bar).some((event) => event.endsWith(' trigger')));
      const laterBreakout = firstTrigger >= 0 ? bars.findIndex((bar, index) => index > firstTrigger && suggestedEvents(bar).some((event) => event.endsWith(' breakout'))) : -1;
      return laterBreakout >= 0 ? laterBreakout : bars.length - 1;
    }
    const wanted = { breakout: ['breakout'], multi_level: ['breakout'], pullback: ['armed'], invalidation: ['invalidated', 'expired'], trigger: ['trigger', 'wick'] }[rule] || [];
    const matches = bars.flatMap((bar, index) => suggestedEvents(bar).some((event) => wanted.some((kind) => event.endsWith(` ${kind}`))) ? [index] : []);
    return (rule === 'breakout' || rule === 'multi_level' ? matches[0] : matches.at(-1)) ?? bars.length - 1;
  }
  function caseDialogue(caseData) {
    const bars = caseData?.bars || [];
    const at = (index) => `${bars[index]?.time || 'the selected chart time'} IST`;
    const bar = (index) => bars[index] || {};
    const level = num(caseData.levels?.[0] ?? 0);
    const setting = (key) => caseData.settings?.[key] ?? state.defaults[key];
    const stories = {
      ce_clean: () => ({
        tester: `At ${at(1)} the green candle breaks ${level}; ${at(2)} pulls back in red; ${at(3)} trades above that pullback high. Is ${at(3)} the first valid CE call?`,
        assumption: 'The code waits for a level breakout, a qualifying red pullback, then a wick through the pullback high. Entry is that crossing price with the fixed 30-point stop and 45-point target.',
        challenge: 'Does this sequence match your entry rule? Compare the ARMED moment with the later TRIGGER alert in Play.',
      }),
      pe_clean: () => ({
        tester: `At ${at(1)} the red candle breaks below ${level}; ${at(2)} pulls back in green; ${at(3)} trades below that pullback low. Is ${at(3)} the first valid PE call?`,
        assumption: 'The code waits for a level breakdown, a qualifying green pullback, then a wick through the pullback low. Entry is that crossing price with the fixed 30-point stop and 45-point target.',
        challenge: 'Does the PE sequence mirror your intended rule, including when ARMED and TRIGGER alerts would arrive?',
      }),
      ce_wick: () => ({
        tester: `At ${at(3)} the high reaches ${num(bar(3).high)}, above the ${num(bar(2).high)} pullback high, but the close falls back to ${num(bar(3).close)}. Would you call this a trigger?`,
        assumption: 'The wick through the pullback high is the trigger. Entry is that crossing price with the fixed 30-point stop and 45-point target; no closing price is required.',
        challenge: 'Does the wick alone define the trigger, with the fixed stop/target plan?',
      }),
      pe_wick: () => ({
        tester: `At ${at(3)} the low reaches ${num(bar(3).low)}, below the ${num(bar(2).low)} pullback low, but the close returns to ${num(bar(3).close)}. Would you call this a trigger?`,
        assumption: 'The wick through the pullback low is the trigger. Entry is that crossing price with the fixed 30-point stop and 45-point target; no closing price is required.',
        challenge: 'Does the wick alone define the trigger, with the fixed stop/target plan?',
      }),
      pe_reclaim: () => ({
        tester: `At ${at(2)} the green pullback closes at ${num(bar(2).close)}, back above the broken ${level} level. Should the PE setup still arm, or does that close invalidate the idea?`,
        assumption: `A PE pullback may wick above ${level} by any amount, but a close back above ${level} invalidates the idea at ${at(2)}; the setup does not arm.`,
        challenge: 'Should a close back above the broken level cancel the setup, even when the wick goes much higher?',
      }),
      ce_retest: () => ({
        tester: `At ${at(2)} the red candle looks like a pullback, but its low is ${num(bar(2).low)} against the ${level} level. Should it arm CE?`,
        assumption: 'A pullback retest is not required: a shallow red candle that stays above the level still arms CE (Phase 2 Lab case #6).',
        challenge: 'Does the shallow pullback qualify, even though it never comes back to the level?',
      }),
      ce_rearm: () => ({
        tester: `At ${at(2)} a red pullback arms CE. At ${at(3)} another red candle makes a lower high (${num(bar(3).high)}). Should the trigger line move before ${at(4)}?`,
        assumption: 'The code replaces the pullback high with the lower high and uses that pullback high as the next trigger line. If enabled, the same breakout gets one TEST ARMED ticket.',
        challenge: 'Check whether the moved line and single ARMED alert reflect how you would manage this setup live.',
      }),
      ce_expiry: () => ({
        tester: `The breakout occurs at ${at(1)}, but no red pullback arrives by ${at(3)}. Should the CE setup expire?`,
        assumption: `The code allows ${num(setting('max_wait_pb'))} bar(s) after breakout for a qualifying pullback, then clears the setup.`,
        challenge: 'Is this the right last candle to wait, or should the setup remain available longer?',
      }),
      ce_invalidated: () => ({
        tester: `After the ${at(1)} breakout, the ${at(2)} candle closes at ${num(bar(2).close)}, far below ${level}. Is the CE idea already invalid?`,
        assumption: `Before a pullback arms, a close through ${level} invalidates the setup; the wick may pierce the level but the close may not cross it.`,
        challenge: 'This close cancels the CE idea immediately — no deeper close is required (case #9 revised 2026-12-11).',
      }),
      ce_exact_buffer: () => ({
        tester: `At ${at(3)} the high reaches ${num(bar(3).high)}, above the ${num(bar(2).high)} pullback high. Should the CE call fire with no +1 trigger buffer?`,
        assumption: 'The wick above the pullback high is the trigger with no +1 buffer; a wick that only touches the pullback high exactly stays untriggered (strict greater-than).',
        challenge: 'Should the break fire the call immediately, and should an exact touch still be excluded?',
      }),
      ce_outside_session: () => ({
        tester: `The CE setup is armed at ${at(2)}, then ${at(3)} crosses the trigger inside the extended session. Should the call go out?`,
        assumption: `The code permits calls inside ${String(setting('trade_session') || '0920-1515')} IST; this case's final candle is inside that window, so it triggers.`,
        challenge: 'Should a 15:05 trigger count, and should the session cut off at 15:15 instead of 15:00?',
      }),
      ce_two_levels: () => ({
        tester: `At ${at(1)} one green candle closes at ${num(bar(1).close)}, above both ${caseData.levels.map(num).join(' and ')}. Which level should own this CE setup?`,
        assumption: 'When one candle crosses multiple eligible manual levels, the code chooses the highest crossed CE level.',
        challenge: 'Check the breakout marker and later call. Would you use the higher level, the first crossed level, or two setups?',
      }),
      ce_cooldown: () => ({
        tester: `A CE call fires at ${at(3)}. Price resets, then ${at(5)} crosses the same level again. Should this become a new breakout?`,
        assumption: `A confirmed call puts that specific level on cooldown for ${num(setting('cooldown_bars'))} bar(s). A fresh cross during that span is ignored.`,
        challenge: 'Should the same level wait this long before opening another setup? The next case checks a different level.',
      }),
      pe_other_level_cooldown: () => ({
        tester: `A PE call fires on ${num(caseData.levels[1])} at ${at(4)}. At ${at(7)}, price breaks the separate ${num(caseData.levels[0])} level. Should that second level still arm while the first one is cooling?`,
        assumption: `The code tracks a ${num(setting('cooldown_bars'))}-bar cooldown for each level. Cooling ${num(caseData.levels[1])} does not block a new setup on ${num(caseData.levels[0])}.`,
        challenge: `Check whether ${at(7)} opens the second PE setup and ${at(9)} triggers it. Does that match your per-level rule?`,
      }),
    };
    if (caseData.origin === 'starter' && caseData.revision === 1 && stories[caseData.id]) return stories[caseData.id]();
    const title = String(caseData.title || '');
    if (title.startsWith('Edge: ')) {
      const side = caseData.side || 'CE';
      const buffer = num(caseData.settings?.brk_buf ?? state.defaults.brk_buf ?? 0);
      let assumption;
      let challenge;
      if (title.includes('breakout')) {
        assumption = `The current ${side} breakout rule requires a directional close strictly ${side === 'CE' ? 'above' : 'below'} level ${num(caseData.levels?.[0])} ${side === 'CE' ? 'plus' : 'minus'} the ${buffer}-point buffer. A wick touch or cross alone is not a breakout; equality at the close is also excluded.`;
        challenge = 'Should a forming-bar touch or wick cross start the setup, or should the completed candle close beyond the threshold? Where should equality fall?';
      } else if (title.includes('retest')) {
        assumption = `A tight ${side} pullback retest is not required (Phase 2 Lab cases #6 and #23). This exact-touch pullback arms, and the retest settings are retained only for older saved cases.`;
        challenge = 'This case was already reviewed. Case #6 covers the broader shallow-pullback rule; case #23 confirms an exact level touch still arms.';
      } else if (title.includes('one candle late')) {
        assumption = `The current ${side} setup can remain armed after the first post-pullback candle. With max_wait_trig = 0, a later wick cross can still trigger until another rule ends the setup (Phase 2 Lab cases #24 and #25 accepted the delayed CE/PE trigger).`;
        challenge = 'Cases #24/#25 confirmed a later cross still counts when max_wait_trig = 0 (CE and its PE mirror).';
      } else if (title.includes('trigger wick equals')) {
        assumption = 'The current PE trigger uses a strict low-below-pullback-low check. A wick that only touches the pullback low leaves the setup armed (Phase 2 Lab case #26 confirmed the strict check).';
        challenge = 'Case #26 confirmed an exact touch does not count; the wick must move below the pullback low.';
      }
      if (assumption) return { tester: caseData.question, assumption, challenge };
    }
    const focus = focusCandleIndex(caseData);
    const assumptions = {
      breakout: 'A directional close must cross an eligible manual level plus the breakout buffer.',
      pullback: 'The candle must have the required color and must not close through the broken level (a wick through the level is fine).',
      trigger: `The wick must cross the pullback level, with the required candle color. Entry is the crossing price with the fixed 30-point stop and 45-point target.`,
      invalidation: 'The setup expires after its wait limit or invalidates after a close past the failure threshold.',
      session: 'Calls require the trigger candle to fall inside the configured trading session.',
      cooldown: 'A confirmed call temporarily blocks another setup on the same level.',
      multi_level: 'If several eligible levels are crossed together, one level is selected for the setup.',
    };
    return {
      tester: caseData.question || `What should happen at ${at(focus)}?`,
      assumption: assumptions[caseData.rule] || 'Run this case to see which rule the engine applies.',
      challenge: `Inspect ${at(focus)} on the chart. Does the engine's decision at that candle match your rule, or reveal a gap?`,
    };
  }
  function renderBrief(caseData) {
    const dialogue = caseDialogue(caseData || {});
    $('#labCaseQuestion').textContent = dialogue.tester;
    $('#labCaseAssumption').textContent = dialogue.assumption;
    $('#labCaseChallenge').textContent = dialogue.challenge;
  }
  function markGuideCurrent() {
    const current = state.run ? state.position : state.previewFocus;
    $('#labCaseTimeline').querySelectorAll('[data-candle-index]').forEach((button) => button.classList.toggle('is-current', Number(button.dataset.candleIndex) === current));
  }
  function renderCaseTimeline(caseData) {
    const bars = caseData?.bars || [];
    const focus = focusCandleIndex(caseData || {});
    const focused = bars[focus];
    $('#labCaseFocus').textContent = focused ? `Focus Candle on Chart: ${focused.time} IST - times mark candle starts` : 'Focus Candle on Chart: times mark candle starts';
    const multipleDates = new Set(bars.map((bar) => String(bar.time).slice(0, 10))).size > 1;
    const selected = bars.map((bar, index) => index).filter((index) => bars.length <= 14 || index === 0 || index === focus || index === bars.length - 1 || suggestedEvents(bars[index]).length);
    $('#labCaseTimeline').innerHTML = selected.map((index) => {
      const bar = bars[index];
      const stamp = String(bar.time || '');
      const label = suggestedEvents(bar).join(', ') || (index === focus ? 'test candle' : index === 0 ? 'start' : 'no suggested event');
      const clock = multipleDates ? stamp.slice(5, 16) : stamp.slice(11, 16);
      return `<button type="button" class="lab-guide-candle ${index === focus ? 'is-key' : ''}" data-candle-index="${index}" title="${escapeHtml(stamp)} IST · ${escapeHtml(label)}"><time>${escapeHtml(clock)}</time><small>IST</small><span>${escapeHtml(label)}</span></button>`;
    }).join('');
    state.previewFocus = focus;
    markGuideCurrent();
  }
  function renderSettings(caseData) {
    const overrides = caseData.settings || {};
    $('#labSettings').innerHTML = Object.entries(state.defaults).map(([key, defaultValue]) => {
      const value = overrides[key] === undefined ? defaultValue : overrides[key];
      const label = key.replaceAll('_', ' ');
      if (typeof defaultValue === 'boolean') return `<label class="lab-field">${escapeHtml(label)}<select class="input" data-setting="${key}"><option value="true" ${value ? 'selected' : ''}>Yes</option><option value="false" ${!value ? 'selected' : ''}>No</option></select></label>`;
      return `<label class="lab-field">${escapeHtml(label)}<input class="input" data-setting="${key}" value="${escapeHtml(value)}" ${typeof defaultValue === 'number' ? 'type="number" step="any" min="0"' : 'type="text"'}></label>`;
    }).join('');
  }
  function renderBars(bars) {
    $('#labBarRows').innerHTML = bars.map((bar, index) => `<tr data-index="${index}">
      <td>${index + 1}</td>
      ${['time', 'open', 'high', 'low', 'close', 'expected_ce', 'expected_pe'].map((key) => `<td><input data-key="${key}" value="${escapeHtml(bar[key] ?? '')}" aria-label="Candle ${index + 1} ${key.replaceAll('_', ' ')}" ${key.startsWith('expected') ? 'placeholder="none"' : ''}></td>`).join('')}
      <td><button type="button" class="lab-remove" data-remove="${index}" aria-label="Remove candle ${index + 1}">✕</button></td></tr>`).join('');
  }
  function fillEditor(caseData) {
    state.draft = structuredClone(caseData);
    state.dirty = false;
    $('#labTitle').value = caseData.title || '';
    $('#labQuestion').value = caseData.question || '';
    $('#labSide').value = caseData.side || 'CE';
    $('#labRule').value = caseData.rule || 'trigger';
    $('#labLevels').value = (caseData.levels || []).join(', ');
    renderSettings(caseData);
    renderBars(caseData.bars || []);
    updateRuleCode();
    $('#labEditHint').textContent = caseData.origin === 'custom' ? `Custom case · revision ${caseData.revision || 1}` : `Starter case · revision ${caseData.revision || 1}`;
    const verdict = caseData.last_review?.verdict || 'unreviewed';
    $('#labCaseSelectedNumber').textContent = caseData.case_number || '—';
    $('#labCaseSelectedTitle').textContent = caseData.title || 'Untitled case';
    $('#labCaseSelectedRevision').textContent = `r${caseData.revision || 1}`;
    $('#labCasePickerLabel').textContent = caseData.case_number ? `Case ${caseData.case_number}` : 'Case';
    $('#labCaseStatus').textContent = verdictLabel(verdict);
    $('#labCaseStatus').className = `lab-chip ${verdictClass(verdict)}`;
    renderSetupTitle(caseData.title || '');
    renderFixControls();
    renderExpectations(caseData);
  }
  function renderSetupTitle(title) {
    const value = String(title || '').trim();
    const heading = $('#labPlaybackTitle');
    if (!heading) return;
    if (value) {
      heading.innerHTML = '';
      heading.append('The setup under review: ');
      const span = document.createElement('span');
      span.className = 'lab-setup-case';
      span.textContent = value;
      heading.append(span);
    } else {
      heading.textContent = 'The setup under review';
    }
  }
  function renderFixControls() {
    const caseData = state.caseData || currentCase() || {};
    const fix = caseData.fix || {};
    const verdict = caseData.last_review?.verdict || '';
    const select = $('#labFixStatus');
    const allowed = Array.isArray(fix.allowed) ? fix.allowed.slice() : [];
    if (fix.status && !allowed.includes(fix.status) && !['not_started', 'needs_evidence'].includes(fix.status)) allowed.unshift(fix.status);
    const blocked = state.dirty || Boolean(state.engine?.restart_required);
    if (!allowed.length) {
      select.innerHTML = `<option value="">${escapeHtml(verdict === 'needs_evidence' ? 'Need more data — no fix status' : 'Save a verdict first')}</option>`;
      select.disabled = true;
    } else {
      select.innerHTML = allowed.map((value) => `<option value="${escapeHtml(value)}" ${value === fix.status ? 'selected' : ''}>${escapeHtml(fixLabel(value))}</option>`).join('');
      select.disabled = blocked;
    }
    const stale = fix.stale ? ` · Stale: ${fix.stale_reason || 'source or case changed'}` : '';
    $('#labFixMeta').textContent = verdict
      ? `Fix status: ${fix.status_label || fixLabel(fix.status || 'not_started')}${stale}. This is separate from the verdict.`
      : 'Save a verdict before planning or verifying a fix.';
    $('#labFixMeta').dataset.tone = fix.stale ? 'bad' : '';
    $('#labPromptPreview').disabled = !caseData.last_review || state.dirty;
    $('#labPromptPreview').title = caseData.last_review ? 'Generate the prompt from the saved verdict and its baseline run' : 'Save a verdict first';
    const wrong = verdict === 'change_requested';
    const correct = verdict === 'correct';
    $('#labVerifyButton').hidden = !wrong;
    $('#labDocVerifyButton').hidden = !correct;
    $('#labVerifyPanel').hidden = !(wrong || correct);
    $('#labVerifyButton').disabled = !state.run || fix.status === 'verified_fixed' && !fix.stale;
    $('#labDocVerifyButton').disabled = !state.run || fix.status === 'documentation_verified' && !fix.stale;
    $('#labVerifyStatus').textContent = fix.stale ? `This verification is stale: ${fix.stale_reason}` : '';
    renderFixHistory(fix);
  }
  function renderFixHistory(fix) {
    const records = (fix?.history || []).slice().reverse();
    if (!records.length) {
      $('#labFixHistory').textContent = 'No fix status recorded yet.';
      return;
    }
    $('#labFixHistory').innerHTML = records.map((record) => {
      const verification = record.verification || {};
      return `<div class="lab-fix-history-row"><b>${escapeHtml(fixLabel(record.status))}</b><span>${escapeHtml(String(record.at || '').replace('T', ' ').slice(0, 16))} · ${escapeHtml(record.actor || 'reviewer')}</span>
        <small>${record.baseline_run_id ? `baseline ${escapeHtml(String(record.baseline_run_id).slice(0, 8))}` : 'no baseline'}${record.comparison_run_id ? ` → ${escapeHtml(String(record.comparison_run_id).slice(0, 8))}` : ''}${verification.at ? ` · verified ${escapeHtml(String(verification.at).replace('T', ' ').slice(0, 16))}` : ''}</small>
        ${record.note ? `<p>${escapeHtml(record.note)}</p>` : ''}${record.regressions ? `<p>Regressions: ${escapeHtml(record.regressions)}</p>` : ''}</div>`;
    }).join('');
  }
  function renderExpectations(caseData) {
    const bars = caseData?.bars || [];
    const saved = caseData?.reviewed_expectation;
    const usable = saved && !saved.stale && (saved.expectations || []).length === bars.length;
    const rows = usable ? saved.expectations : bars.map((bar) => ({
      time: bar.time, ce: bar.expected_ce || '', pe: bar.expected_pe || '',
      signal_ce: String(bar.expected_ce || '').split(',').includes('trigger'),
      signal_pe: String(bar.expected_pe || '').split(',').includes('trigger'),
    }));
    state.expectations = rows;
    $('#labExpectationRows').innerHTML = rows.map((item, index) => `<tr data-expectation="${index}">
      <td><time>${escapeHtml(item.time)}</time></td>
      <td><input class="input" data-exp="ce" value="${escapeHtml(item.ce || '')}" aria-label="Expected CE events at ${escapeHtml(item.time)}" placeholder="none"></td>
      <td><input class="input" data-exp="pe" value="${escapeHtml(item.pe || '')}" aria-label="Expected PE events at ${escapeHtml(item.time)}" placeholder="none"></td>
      <td><input type="checkbox" data-exp-signal="ce" ${item.signal_ce ? 'checked' : ''} aria-label="Expected CE signal at ${escapeHtml(item.time)}"></td>
      <td><input type="checkbox" data-exp-signal="pe" ${item.signal_pe ? 'checked' : ''} aria-label="Expected PE signal at ${escapeHtml(item.time)}"></td>
    </tr>`).join('');
    $('#labExpectationMeta').textContent = usable
      ? `Saved ${String(saved.saved_at || '').replace('T', ' ').slice(0, 16)} · ${saved.expectations.length} candles · fixture ${shortHash(saved.fixture_hash)}${saved.note ? ` · Note: ${saved.note}` : ''}`
      : saved?.stale
        ? `Your earlier expectation is stale: ${saved.stale_reason || 'the case fixture changed'}. Review the timeline again.`
        : 'Starter suggestions are shown as a starting point only. Saving this table records your approval.';
    $('#labSaveExpectations').disabled = !bars.length;
  }
  function collectBars() {
    return Array.from($('#labBarRows').rows).map((row) => {
      const item = {};
      row.querySelectorAll('input[data-key]').forEach((input) => { item[input.dataset.key] = input.value.trim(); });
      return item;
    });
  }
  function collectCase() {
    const original = state.draft || {};
    const settings = {};
    // Keep settings the editor does not render (deprecated no-ops) and values
    // the loaded case made explicit even when they equal today's default. A
    // default can change between visits, so dropping an explicit-but-equal
    // value would still change the saved fixture, bump the revision, and orphan
    // the review and baseline run that belong to the previous revision.
    const loadedSettings = original.settings || {};
    Object.assign(settings, loadedSettings);
    $('#labSettings').querySelectorAll('[data-setting]').forEach((input) => {
      const key = input.dataset.setting;
      const baseline = state.defaults[key];
      const value = typeof baseline === 'boolean' ? input.value === 'true' : typeof baseline === 'number' ? Number(input.value) : input.value.trim();
      if (key in loadedSettings) {
        if (value !== loadedSettings[key]) settings[key] = value;
      } else if (value !== baseline) {
        settings[key] = value;
      }
    });
    return { id: original.id || '', revision: original.revision || 0, base_hash: original.content_hash || '', title: $('#labTitle').value.trim(), question: $('#labQuestion').value.trim(), side: $('#labSide').value, rule: $('#labRule').value, levels: $('#labLevels').value.split(',').map((part) => part.trim()).filter(Boolean), settings, bars: collectBars() };
  }
  function updateRuleCode() {
    const rule = state.rules[$('#labRule').value];
    $('#labRuleCode').textContent = rule ? `Code: nifty_three_phase.py · ${rule.code}` : '';
    renderCodeFocus();
  }
  function setEditorOpen(open) {
    $('#labEditorPanel').hidden = !open;
    $('#labEditToggle').setAttribute('aria-expanded', String(open));
    const label = $('#labEditToggle span');
    if (label) label.textContent = open ? 'Close Editor' : 'Edit Case';
    if (open) $('#labEditorPanel').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
  function codeContext() {
    const caseData = state.run?.case_snapshot || state.draft || currentCase() || {};
    let rule = state.dirty ? $('#labRule').value : caseData.rule || 'trigger';
    let side = state.dirty ? $('#labSide').value : caseData.side || 'CE';
    const step = state.run?.steps?.[state.position];
    if (step && !state.dirty && !['session', 'cooldown', 'multi_level'].includes(rule)) {
      const sides = side === 'BOTH' ? ['ce', 'pe'] : [side.toLowerCase()];
      let foundEvent = false;
      for (const candidate of sides) {
        const event = step.events[candidate]?.at(-1)?.kind;
        if (!event) continue;
        foundEvent = true;
        side = candidate.toUpperCase();
        rule = event === 'breakout' ? 'breakout' : event === 'armed' ? 'pullback' : event === 'trigger' || event === 'wick' || event === 'blocked' ? 'trigger' : 'invalidation';
        break;
      }
      if (!foundEvent) {
        const prior = state.run?.steps?.[state.position - 1];
        const candidate = sides.find((name) => (prior?.state?.[name] || step.state[name]) > 0) || sides[0];
        side = candidate.toUpperCase();
        if (rule !== 'invalidation') {
          const priorState = prior?.state?.[candidate] || 0;
          rule = priorState === 2 ? 'trigger' : priorState === 1 ? 'pullback' : 'breakout';
        }
      }
    }
    if (side === 'BOTH') side = 'CE';
    return { rule, side };
  }
  function codeAnchorKey(rule, side) {
    const step = state.dirty ? null : state.run?.steps?.[state.position];
    const prior = state.dirty ? null : state.run?.steps?.[state.position - 1];
    const lower = side.toLowerCase();
    const event = step?.events?.[lower]?.at(-1)?.kind;
    const reason = String(step?.explain?.[lower]?.text || '').toLowerCase();
    const priorState = prior?.state?.[lower] || 0;
    if (rule === 'session') return 'window';
    if (rule === 'cooldown') return event === 'trigger' ? 'mark' : event === 'breakout' ? 'scan' : 'eligible';
    if (rule === 'multi_level') return 'select';
    if (rule === 'breakout') {
      if (step && ((side === 'CE' && step.bar.close <= step.bar.open) || (side === 'PE' && step.bar.close >= step.bar.open))) return 'direction';
      return 'cross';
    }
    if (rule === 'pullback') {
      if (event === 'armed' && priorState === 2) return 'rearm';
      if (reason.includes('not a red pullback') || reason.includes('not a green pullback')) return 'shape';
      return 'tolerance';
    }
    if (rule === 'trigger') {
      if (event === 'blocked') return reason.includes('oi gate') ? 'oi' : 'risk';
      if (reason.includes('outside') && reason.includes('session')) return 'session';
      if (reason.includes('not green') || reason.includes('not red') || reason.includes('filter rejected it')) return 'color';
      return 'entry';
    }
    if (rule === 'invalidation') {
      if (event === 'expired') return priorState === 2 ? 'wait_trigger' : 'wait_pullback';
      if (event === 'invalidated') return priorState === 2 ? 'after_arm' : 'before_arm';
      return priorState === 2 ? 'after_arm' : 'wait_pullback';
    }
    return 'cross';
  }
  function renderCodeFocus() {
    const { rule, side } = codeContext();
    const description = state.rules[rule]?.description || rule;
    const changedCode = state.source && state.run && !state.dirty && state.source.code_fingerprint !== state.run.code_fingerprint;
    const testedAt = state.dirty ? null : state.run?.steps?.[state.position]?.bar?.time;
    const key = codeAnchorKey(rule, side);
    const label = state.source?.anchor_labels?.[rule]?.[key] || description;
    $('#labCodeFocus').textContent = `${testedAt ? `${testedAt} IST candle` : 'Rule preview'} · ${side} · ${description}${changedCode ? ' · Run used older code' : ''}`;
    if (!state.source) return;
    const rangesBySide = state.source.ranges[rule] || {};
    const ranges = rangesBySide[side] || [];
    const exact = state.source.anchors?.[rule]?.[side]?.[key];
    const section = ranges.find(([start, end]) => exact >= start && exact <= end) || ranges[0];
    const focusLine = exact || section?.[0] || null;
    const previousLine = state.codeFocusLine;
    const lines = $('#labSourceLines').children;
    for (const line of lines) line.classList.remove('is-section', 'is-highlighted', 'is-focus');
    if (section) {
      for (let index = section[0]; index <= section[1]; index++) lines[index - 1]?.classList.add('is-section');
      for (let index = Math.max(section[0], focusLine - 5); index <= Math.min(section[1], focusLine + 6); index++) lines[index - 1]?.classList.add('is-highlighted');
    }
    state.codeFocusLine = focusLine;
    if (focusLine) lines[focusLine - 1]?.classList.add('is-focus');
    $('#labCodeTarget').hidden = !focusLine;
    $('#labCodeTargetLabel').textContent = focusLine ? `${exact ? (changedCode ? 'Current source check' : 'Exact check') : 'Rule section'} · line ${focusLine} · ${label}` : 'No source line found';
    $('#labCodeTargetText').textContent = focusLine ? `L${focusLine}  ${state.source.lines[focusLine - 1]}` : '';
    if (focusLine && focusLine !== previousLine && !$('#labCodePanel').hidden) requestAnimationFrame(() => jumpToCode(focusLine));
  }
  function jumpToCode(line = state.codeFocusLine) {
    const target = $('#labSourceLines').children[Number(line) - 1];
    const scroller = $('#labSourceScroll');
    if (target) {
      const top = scroller.scrollTop + target.getBoundingClientRect().top - scroller.getBoundingClientRect().top - scroller.clientHeight / 2;
      scroller.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
    }
  }
  function renderSource() {
    if (!state.source) return;
    $('#labCodeOutline').innerHTML = '<option value="" selected disabled>Jump to section…</option>' + state.source.outline.map((item) => `<option value="${item.line}">${escapeHtml(item.label)} · L${item.line}</option>`).join('');
    const strategyHash = (state.source.files || []).find((item) => item.file === state.source.file)?.sha256 || state.source.code_fingerprint;
    $('#labCodeMeta').textContent = state.source.parse_error
      ? `Source has a syntax error — ${state.source.parse_error}. Fix it and restart before running.`
      : state.source.mapping_error
        ? `Source anchors unresolved — inspect manually. ${state.source.mapping_error}`
        : `${state.source.engine?.restart_required ? 'Disk source (engine restart required)' : 'Current disk source'} · ${shortHash(strategyHash)}`;
    $('#labSourceLines').innerHTML = state.source.lines.map((line, index) => {
      const kind = /^\s*#/.test(line) ? 'is-comment' : /^\s*(async\s+)?(def|class)\s/.test(line) ? 'is-definition' : '';
      return `<div class="lab-source-line ${kind}" data-line="${index + 1}" data-source-line="${index + 1}" title="Click the line number to mark it reviewed"><span class="lab-source-number">${index + 1}</span><span class="lab-source-text">${escapeHtml(line) || ' '}</span></div>`;
    }).join('');
    renderCodeFocus();
    jumpToCode();
  }
  function setCodeView(view) {
    state.codeView = ['diff', 'side', 'full'].includes(view) ? view : 'full';
    document.querySelectorAll('#labCodeTabs [data-code-view]').forEach((button) => {
      const active = button.dataset.codeView === state.codeView;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-selected', String(active));
    });
    $('#labDiffView').hidden = state.codeView !== 'diff';
    $('#labSideView').hidden = state.codeView !== 'side';
    $('#labSourceView').hidden = state.codeView !== 'full';
    renderCodeView();
  }
  function renderCodeView() {
    if (state.codeView === 'diff') renderDiff();
    else if (state.codeView === 'side') renderSideView();
    else if (state.source) { renderCodeFocus(); jumpToCode(); }
  }
  function setCodeFullscreen(on) {
    const panel = $('#labCodePanel');
    if (!panel) return;
    const active = Boolean(on) && !panel.hidden;
    panel.classList.toggle('is-fullscreen', active);
    document.body.classList.toggle('lab-code-fullscreen', active);
    const button = $('#labCodeFullscreen');
    if (button) {
      button.setAttribute('aria-pressed', String(active));
      button.textContent = active ? 'Exit full screen' : 'Full screen';
      button.title = active ? 'Exit full screen (Esc)' : 'Expand the code panel to the full window';
    }
  }
  function verifiedPair() {
    const caseData = state.caseData;
    const record = caseData?.fix?.record;
    if (caseData?.fix?.status !== 'verified_fixed' || !record?.baseline_run_id || !record?.comparison_run_id) return null;
    return {
      baselineId: String(record.baseline_run_id),
      comparisonId: String(record.comparison_run_id),
    };
  }
  async function loadVerifiedCodePair() {
    if (state.dirty) return false;
    const pair = verifiedPair();
    if (pair && state.comparison?.pair?.baseline?.id === pair.baselineId && state.comparison?.pair?.current?.id === pair.comparisonId) return false;
    // The page may have been loaded before the fix was recorded or the case
    // was re-run; refresh the catalog before choosing the verified pair.
    try {
      const catalog = await api('/api/phase2-lab');
      if (catalog?.cases) {
        state.cases = catalog.cases;
        state.rules = catalog.rules || state.rules;
        state.defaults = catalog.settings_defaults || state.defaults;
        const fresh = catalog.cases.find((item) => item.id === state.selected);
        if (fresh) state.caseData = fresh;
      }
    } catch (_) {
      /* Keep the current catalog; the code panel can still show source. */
    }
    const updated = verifiedPair();
    if (!updated) return false;
    if (state.run?.id === updated.comparisonId && state.baselineId === updated.baselineId && state.comparison) return false;
    const detail = await api(`/api/phase2-lab/runs/${encodeURIComponent(updated.comparisonId)}`);
    state.run = detail.run;
    state.position = Math.max(0, detail.run.steps.length - 1);
    state.baselineId = updated.baselineId;
    state.baselineManual = false;
    state.comparison = null;
    state.checkedHunks = new Set();
    state.reviewedLines = new Set();
    renderBaselineOptions();
    await loadComparison({ auto: true, openCode: false });
    fillReview(state.caseData?.last_review);
    renderBrief(detail.run.case_snapshot);
    renderCaseTimeline(detail.run.case_snapshot);
    renderRun();
    renderHistory();
    show('Showing the verified fix comparison.', 'success');
    return true;
  }
  async function setCodeOpen(open, options = {}) {
    if (open && !state.dirty && options.verifiedPair !== false) {
      try { await loadVerifiedCodePair(); }
      catch (error) { show(error.message, 'error'); }
    }
    if (!open) setCodeFullscreen(false);
    $('#labCodePanel').hidden = !open;
    $('#labWorkspace').classList.toggle('has-code', open);
    $('#labCodeToggle').setAttribute('aria-expanded', String(open));
    const codeLabel = $('#labCodeToggle span');
    if (codeLabel) codeLabel.textContent = open ? 'Hide Strategy Code' : 'View Strategy Code';
    if (open && !state.source) {
      $('#labSourceLines').textContent = 'Loading complete strategy source…';
      try { state.source = await api('/api/phase2-lab/source'); renderSource(); setCodeView(state.comparison ? 'diff' : state.codeView); }
      catch (error) {
        const message = error.status === 404
          ? 'The running app has not loaded the source endpoint. Restart the server, then close and reopen this panel.'
          : error.message;
        $('#labSourceLines').textContent = message;
        show(message, 'error');
      }
    } else if (open) {
      if (state.comparison && state.codeView === 'full') setCodeView('diff');
      else setCodeView(state.codeView);
    }
    requestAnimationFrame(() => { if (state.chart) { state.chart.resize($('#labChart').clientWidth, $('#labChart').clientHeight); frameChart(); } });
  }
  function diffFiles() {
    return state.comparison?.diff?.files || [];
  }
  function selectedDiffFile() {
    const files = diffFiles();
    if (!files.length) return null;
    const chosen = state.diffFile ? files.find((item) => item.file === state.diffFile) : null;
    return chosen
      || files.find((item) => item.hunks?.length)
      || files.find((item) => item.status !== 'unchanged')
      || files[0];
  }
  function renderDiff() {
    const select = $('#labDiffFile');
    const files = diffFiles();
    if (!state.comparison) {
      select.innerHTML = '';
      $('#labDiffMeta').textContent = 'No run pair selected.';
      $('#labDiffBody').innerHTML = '<p class="lab-code-empty">Run this case, save a baseline, edit the code, restart, run again, then compare the two runs.</p>';
      $('#labDiffChecklist').innerHTML = '';
      return;
    }
    select.innerHTML = files.map((item) => `<option value="${escapeHtml(item.file)}" ${selectedDiffFile()?.file === item.file ? 'selected' : ''}>${escapeHtml(item.file)} · ${escapeHtml(item.status)}</option>`).join('');
    const file = selectedDiffFile();
    if (!file) {
      $('#labDiffMeta').textContent = 'No allowlisted source files in this pair.';
      $('#labDiffBody').innerHTML = '<p class="lab-code-empty">No allowlisted source files were captured for this pair.</p>';
      $('#labDiffChecklist').innerHTML = '';
      return;
    }
    state.diffFile = file.file;
    const meta = [];
    meta.push(`${file.status}`);
    meta.push(`${shortHash(file.old_sha256)} → ${shortHash(file.new_sha256)}`);
    if (Number.isFinite(file.old_lines) && Number.isFinite(file.new_lines)) meta.push(`${file.old_lines} → ${file.new_lines} lines`);
    if (file.snippet_only) meta.push('snippet only');
    $('#labDiffMeta').textContent = meta.join(' · ');
    if (file.snippet_only) {
      $('#labDiffBody').innerHTML = `<p class="lab-code-empty">No full snapshot is available for this pair. The baseline run only captured line snippets, so the Lab will not pretend the current file is the old one.${file.baseline_checks?.length ? `<br><br>Captured baseline snippets:<br>${file.baseline_checks.map((item) => `<code>${escapeHtml(item.file)}:${item.line} ${escapeHtml(item.source)}</code>`).join('<br>')}` : ''}</p>`;
      $('#labDiffChecklist').innerHTML = '';
      return;
    }
    if (!file.hunks.length) {
      $('#labDiffBody').innerHTML = `<p class="lab-code-empty">No hunks for this file (${escapeHtml(file.status)}). The behavior comparison above still applies.</p>`;
      $('#labDiffChecklist').innerHTML = '';
      return;
    }
    $('#labDiffBody').innerHTML = file.hunks.map((hunk) => {
      const checked = state.checkedHunks.has(hunk.id);
      const currentChecks = hunk.current_checks || [];
      const checks = currentChecks.length ? currentChecks : (hunk.baseline_checks || []);
      const checkText = checks.length ? `${currentChecks.length ? 'Now' : 'Before'}: ${checks.map((item) => `${item.side} ${item.description}`).join(' · ')}` : '';
      return `<section class="lab-hunk ${checked ? 'is-checked' : ''}" data-hunk="${escapeHtml(hunk.id)}" data-hunk-file="${escapeHtml(file.file)}" data-old-start="${hunk.old_start}" data-old-end="${hunk.old_end}" data-new-start="${hunk.new_start}" data-new-end="${hunk.new_end}">
        <label class="lab-hunk-head"><input type="checkbox" data-hunk-check="${escapeHtml(hunk.id)}" ${checked ? 'checked' : ''}> <code>${escapeHtml(hunk.header)}</code><span>${escapeHtml(checkText || 'No case check maps to this hunk')}</span></label>
        <div class="lab-diff-lines">${hunk.lines.map((line) => `<div class="lab-diff-line is-${line.type}"><span class="lab-diff-old">${line.old ?? ''}</span><span class="lab-diff-new">${line.new ?? ''}</span><span class="lab-diff-mark">${line.type === 'add' ? '+' : line.type === 'remove' ? '−' : ' '}</span><code>${escapeHtml(line.text) || ' '}</code></div>`).join('')}</div>
      </section>`;
    }).join('');
    renderDiffChecklist();
  }
  function renderSideView() {
    const file = selectedDiffFile();
    if (!state.comparison || !file) {
      $('#labSideMeta').textContent = 'No comparison selected.';
      $('#labSideRows').innerHTML = '<p class="lab-code-empty">Choose a comparison to see old and new lines together.</p>';
      return;
    }
    $('#labSideMeta').innerHTML = `${escapeHtml(file.file)} · <b>${shortHash(file.old_sha256)}</b> old → <b>${shortHash(file.new_sha256)}</b> new${file.rows?.length ? ` · ${file.rows.length} aligned rows` : ' · no full snapshot'}`;
    $('#labSideRows').innerHTML = file.rows?.length
      ? file.rows.map((row) => `<div class="lab-side-row is-${row.type}"><span class="lab-side-no">${row.old ?? ''}</span><code class="lab-side-old">${escapeHtml(row.old_text) || ' '}</code><span class="lab-side-no">${row.new ?? ''}</span><code class="lab-side-new">${escapeHtml(row.new_text) || ' '}</code></div>`).join('')
      : '<p class="lab-code-empty">No full snapshot is available for a side-by-side view.</p>';
  }
  function renderDiffChecklist() {
    const file = selectedDiffFile();
    if (!state.comparison || !file) { $('#labDiffChecklist').innerHTML = ''; return; }
    const selected = file.hunks.filter((hunk) => state.checkedHunks.has(hunk.id));
    const checks = selected.flatMap((hunk) => {
      const current = hunk.current_checks || [];
      return current.length ? current : (hunk.baseline_checks || []);
    });
    $('#labDiffChecklist').innerHTML = `<p>Checked <b>${selected.length}</b> of <b>${file.hunks.length}</b> hunks in ${escapeHtml(file.file)}. ${checks.length ? `Mapped case checks: ${checks.map((item) => escapeHtml(`${item.side} ${item.description}`)).join(' · ')}.` : 'No case check maps to the selected hunks.'}</p>`;
    $('#labVerifyStatus').textContent = selected.length
      ? `${selected.length} hunk(s) selected for verification.`
      : 'Tick at least one changed hunk before verifying a fix.';
  }
  function stopPlay() {
    clearTimeout(state.timer);
    clearInterval(state.countdown);
    state.timer = null;
    state.countdown = null;
    state.playing = false;
    const playButton = $('#labPlay');
    playButton.setAttribute('aria-pressed', 'false');
    playButton.setAttribute('aria-label', 'Play replay');
  }
  function renderReplaySettings() {
    const flags = state.replaySettings || {};
    $('#labReplayFlags').innerHTML = `<span class="lab-replay-flag ${flags.armed ? 'is-armed' : ''}">TEST ARMED ${flags.armed ? 'on' : 'off'}</span><span class="lab-replay-flag ${flags.trigger ? 'is-trigger' : ''}">TEST TRIGGER ${flags.trigger ? 'on' : 'off'}</span><span class="lab-replay-flag ${flags.configured ? 'is-connected' : ''}">Telegram ${flags.configured ? 'connected' : 'not configured'}</span>`;
  }
  function setReplayStatus(message, tone = 'idle') {
    const status = $('#labReplayStatus');
    status.textContent = message;
    status.dataset.tone = tone;
  }
  function renderReplayRows() {
    const rows = state.replayRows.filter((row) => row.parts.some((part) => part !== 'No ARMED/TRIGGER event'));
    $('#labReplayEvents').innerHTML = rows.length ? rows.map((row) => `<div class="lab-replay-row is-${escapeHtml(row.tone || 'neutral')}"><time title="${escapeHtml(row.full)} IST">${escapeHtml(row.chart)} IST candle</time><span>closes ${escapeHtml(row.close)} IST · ${escapeHtml(row.parts.join(' · '))}</span></div>`).join('') : state.replayComplete ? 'Replay complete · no test alerts in this case.' : 'No test alerts yet.';
    $('#labReplayEvents').scrollTop = $('#labReplayEvents').scrollHeight;
  }
  function resetReplay() {
    stopPlay();
    state.playbackId = null;
    state.replayComplete = false;
    state.replaySeen = new Set();
    state.replayRows = [];
    renderReplayRows();
    setReplayStatus('Press Play to simulate the session.');
  }
  function updateReviewFields() {
    const verdict = $('#labVerdict').value;
    $('#labView').placeholder = verdict === 'change_requested'
      ? 'What happened, why is it wrong, and what should happen instead? Include the candle time if useful.'
      : verdict === 'needs_evidence'
        ? 'What evidence would help you decide?'
        : 'Why is the engine behavior correct for this case?';
    $('#labSaveReview').disabled = !state.run || state.dirty || !verdict || !$('#labView').value.trim();
  }
  function verdictLabel(verdict) {
    return ({ correct: 'Correct', change_requested: 'Wrong', needs_evidence: 'Need more data', unreviewed: 'Unreviewed' })[verdict] || verdict;
  }
  function verdictClass(verdict) {
    return ({ correct: 'good', change_requested: 'bad', needs_evidence: 'pending' })[verdict] || '';
  }
  function renderCaseOptions() {
    const query = $('#labCaseSearch').value.trim().toLowerCase();
    const cases = state.cases.filter((item) => `${item.case_number} ${item.title} ${item.id} ${verdictLabel(item.last_review?.verdict || 'unreviewed')}`.toLowerCase().includes(query));
    $('#labCaseCount').textContent = cases.length === state.cases.length ? `${cases.length} cases` : `${cases.length} of ${state.cases.length}`;
    $('#labCaseOptions').innerHTML = cases.length ? cases.map((item) => {
      const verdict = item.last_review?.verdict || 'unreviewed';
      return `<button type="button" class="lab-case-option ${item.id === state.selected ? 'is-current' : ''}" data-case-choice="${escapeHtml(item.id)}" ${item.id === state.selected ? 'aria-current="true"' : ''}><span class="lab-case-option-number">${escapeHtml(item.case_number)}</span><span class="lab-case-option-main"><b>${escapeHtml(item.title)}</b><small>r${escapeHtml(item.revision)} · ${escapeHtml(state.rules[item.rule]?.description || item.rule)}</small></span><span class="lab-chip ${verdictClass(verdict)}">${escapeHtml(verdictLabel(verdict))}</span></button>`;
    }).join('') : '<div class="lab-case-empty">No matching cases.</div>';
  }
  function reviewView(review) {
    if (!review) return '';
    if (!review.legacy && (review.observed || review.reason || review.desired || review.comment_intent)) {
      return [
        review.observed ? `Observed: ${review.observed}` : '',
        review.reason ? `Reason: ${review.reason}` : '',
        review.desired ? `What should happen: ${review.desired}` : '',
        review.comment_intent ? `Code comment: ${review.comment_intent}` : '',
      ].filter(Boolean).join('\n\n');
    }
    if (review.view) return review.view;
    const notes = review.legacy ? (review.notes || '') : (review.notes || review.reason || review.observed || '');
    const desired = review.desired || '';
    return notes && desired && notes !== desired ? `${notes}\n\nWhat should happen: ${desired}` : notes || desired;
  }
  function fillReview(review) {
    $('#labVerdict').value = review?.verdict || '';
    $('#labView').value = reviewView(review);
    $('#labChangeRequest').value = review?.change_request || '';
    $('#labReviewContext').textContent = !review
      ? 'Choose a verdict for this run.'
      : review.run_id === state.run?.id
        ? 'Your saved review for this run and case revision.'
        : 'Your earlier review for this case revision is shown. Save again only if your view changed.';
    updateReviewFields();
  }
  function chooseCase(id) {
    resetReplay();
    const caseData = state.cases.find((item) => item.id === id);
    if (!caseData) return;
    state.selected = id;
    state.caseData = caseData;
    state.comparison = null;
    state.baselineManual = false;
    state.checkedHunks = new Set();
    state.reviewedLines = new Set();
    state.prompt = null;
    $('#labCasePicker').open = false;
    $('#labCaseSearch').value = '';
    renderCaseOptions();
    fillEditor(caseData);
    renderBrief(caseData.last_run?.case_snapshot || caseData);
    state.run = caseData.last_run || null;
    state.position = Math.max(0, (state.run?.steps?.length || 1) - 1);
    renderCaseTimeline(state.run?.case_snapshot || caseData);
    fillReview(caseData.last_review);
    renderComparison();
    renderBaselineOptions();
    renderRun();
    renderHistory();
    renderLog();
    // If this case already has a reviewed baseline and a newer run on the same
    // revision, show the before/after immediately instead of making the user
    // discover the Compare button first.
    if (state.run && state.baselineId && state.baselineId !== state.run.id) {
      loadComparison({ auto: true, openCode: false }).catch(() => {});
    }
  }
  async function loadCatalog(preferred) {
    const data = await api('/api/phase2-lab');
    state.cases = data.cases || [];
    state.rules = data.rules || {};
    state.defaults = data.settings_defaults || {};
    state.replaySettings = data.replay_alerts || null;
    state.fixLabels = data.fix_status_labels || {};
    setEngine(data.engine);
    renderReplaySettings();
    $('#labRule').innerHTML = Object.entries(state.rules).map(([key, value]) => `<option value="${escapeHtml(key)}">${escapeHtml(value.description)}</option>`).join('');
    chooseCase(preferred && state.cases.some((item) => item.id === preferred) ? preferred : state.cases[0]?.id);
  }
  async function save() {
    let result;
    try {
      result = await api('/api/phase2-lab/cases', 'POST', collectCase());
    } catch (error) {
      if (error.status === 400 && /out of date|reload/i.test(error.message)) {
        // A starter case can change without a revision bump while this tab is
        // open. Reload the catalog so the editor and base hash are current.
        await loadCatalog(state.selected);
        show('This Lab page was out of date and has been reloaded. Check the case, then run it again.', 'warn');
      }
      throw error;
    }
    const id = result.case.id;
    await loadCatalog(id);
    show(result.unchanged ? 'Case already saved.' : `Saved revision ${result.case.revision}.`, 'success');
    return id;
  }
  async function run() {
    if (state.engine?.restart_required) {
      show('Restart the Flask server before running the case; the process still executes the old module.', 'warn');
      return;
    }
    const id = await save();
    let result;
    try {
      result = await api('/api/phase2-lab/run', 'POST', { case_id: id });
    } catch (error) {
      if (error.status === 409) {
        try { setEngine(await api('/api/phase2-lab/engine')); } catch (_) { /* banner still explains */ }
      }
      throw error;
    }
    await loadCatalog(id);
    state.run = result.run;
    state.caseData = state.cases.find((item) => item.id === id) || state.caseData;
    state.position = Math.max(0, result.run.steps.length - 1);
    renderBrief(result.run.case_snapshot);
    renderCaseTimeline(result.run.case_snapshot);
    renderBaselineOptions();
    renderRun();
    const reviewedBaseline = state.caseData?.last_review?.run_id;
    const historyIds = new Set((state.caseData?.history || []).map((item) => item.id));
    if (!state.baselineManual && reviewedBaseline && reviewedBaseline !== result.run.id && historyIds.has(reviewedBaseline)) {
      state.baselineId = reviewedBaseline;
      renderBaselineOptions();
      show('Case ran through the production engine. Pairing it with the run you reviewed.', 'success');
      await loadComparison({ auto: true });
      return;
    }
    show('Case ran through the production Phase 2 engine. Save a verdict to establish a baseline for the next run.', 'success');
  }
  function unixTime(value) { return Math.floor(new Date(`${value.replace(' ', 'T')}:00+05:30`).getTime() / 1000); }
  const istClock = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', hour12: false });
  const istDate = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short' });
  const istDateTime = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false });
  function chartTime(time, tickType) {
    if (typeof time !== 'number') return String(time);
    return (tickType === undefined ? istDateTime : tickType <= 2 ? istDate : istClock).format(new Date(time * 1000));
  }
  function frameChart() {
    if (!state.chart) return;
    const count = state.run?.steps.length || state.draft?.bars.length || 0;
    const width = $('#labChart').clientWidth;
    if (!count || !width) return;
    // Four-ish test candles should fill the plot like a chart moment, not a
    // column of matchsticks: keep a small breathing gap on both sides.
    const slots = Math.max(count + 0.15, 4.15);
    const middle = (count - 1) / 2;
    state.chart.timeScale().setVisibleLogicalRange({ from: middle - slots / 2, to: middle + slots / 2 });
    requestAnimationFrame(renderChartAnnotations);
  }
  function triggerLevels() {
    if (!state.run) return [];
    const step = state.run.steps[state.position];
    const prior = state.run.steps[state.position - 1];
    return ['ce', 'pe'].flatMap((side) => {
      const key = side === 'ce' ? 'ce_pb_high' : 'pe_pb_low';
      const fired = (step.events[side] || []).some((event) => event.kind === 'trigger');
      const raw = step.state[side] === 2 || (step.events[side] || []).length
        ? step.state[key]
        : fired ? (prior?.state?.[key] ?? step.state[key]) : null;
      const fallback = raw ?? prior?.state?.[key] ?? null;
      if (fallback === null || fallback === undefined || !Number.isFinite(Number(fallback))) return [];
      return [{ side, price: Number(fallback) }];
    });
  }
  function ensureChart() {
    if (state.chart || !window.LightweightCharts) return;
    const target = $('#labChart');
    state.chart = window.LightweightCharts.createChart(target, {
      width: target.clientWidth,
      height: target.clientHeight,
      layout: { background: { color: 'transparent' }, textColor: '#8ea3ba', fontSize: 13, fontFamily: "'Inter', ui-sans-serif, system-ui, sans-serif" },
      grid: { vertLines: { color: 'rgba(148,163,184,.05)' }, horzLines: { visible: false } },
      crosshair: {
        mode: 0,
        vertLine: { color: 'rgba(148,163,184,.32)', width: 1, style: 2, labelBackgroundColor: '#1a2b3d' },
        horzLine: { color: 'rgba(148,163,184,.32)', width: 1, style: 2, labelBackgroundColor: '#1a2b3d' },
      },
      rightPriceScale: { visible: false, borderVisible: false, scaleMargins: { top: 0, bottom: 0 } },
      timeScale: { timeVisible: true, secondsVisible: false, borderVisible: false, tickMarkFormatter: chartTime },
      localization: { timeFormatter: (time) => chartTime(time) },
    });
    state.series = state.chart.addCandlestickSeries({ upColor: '#11bc8f', downColor: '#f04452', borderUpColor: '#11bc8f', borderDownColor: '#f04452', wickUpColor: '#11bc8f', wickDownColor: '#f04452', priceLineVisible: false, lastValueVisible: false });
    state.series.priceScale().applyOptions({ scaleMargins: { top: 0, bottom: 0 } });
    state.chart.timeScale().subscribeVisibleLogicalRangeChange(() => renderChartAnnotations());
    new ResizeObserver(() => { if (target.clientWidth && state.chart) { state.chart.resize(target.clientWidth, target.clientHeight); frameChart(); renderChartAnnotations(); } }).observe(target);
  }
  function chartArrowSvg(direction) {
    return direction === 'down'
      ? '<svg viewBox="0 0 20 24" fill="currentColor" aria-hidden="true"><path d="M10 23 1.8 12.4h5.1V1h6.2v11.4h5.1Z"></path></svg>'
      : '<svg viewBox="0 0 20 24" fill="currentColor" aria-hidden="true"><path d="M10 1 18.2 11.6h-5.1V23H6.9V11.6H1.8Z"></path></svg>';
  }
  function renderChartAnnotations() {
    const host = $('#labChartAnnot');
    const grid = $('#labChartGrid');
    if (!host) return;
    const chart = state.chart;
    const series = state.series;
    if (!chart || !series) { host.innerHTML = ''; if (grid) grid.innerHTML = ''; return; }
    const height = $('#labChart').clientHeight;
    const paneHeight = chart.paneSize ? chart.paneSize().height : height;
    const parts = [];
    const gridParts = [];
    const topPrice = Number(series.coordinateToPrice(0));
    const bottomPrice = Number(series.coordinateToPrice(paneHeight));
    if (Number.isFinite(topPrice) && Number.isFinite(bottomPrice)) {
      const start = Math.ceil(Math.min(topPrice, bottomPrice));
      const end = Math.floor(Math.max(topPrice, bottomPrice));
      for (let price = start; price <= end; price += 1) {
        const y = series.priceToCoordinate(price);
        if (y == null || y < 6 || y > paneHeight - 6) continue;
        gridParts.push(`<div class="lab-axis-line" style="top:${Math.round(y)}px"></div>`);
        parts.push(`<div class="lab-axis-label" style="top:${Math.round(y)}px">${price.toFixed(2)}</div>`);
      }
    }
    if (grid) grid.innerHTML = gridParts.join('');
    const levels = state.run?.case_snapshot.levels || state.draft?.levels || [];
    const triggers = triggerLevels();
    const signal = (state.run?.signals || []).find((item) => Number(item.signal_idx) === state.position);
    const addTag = (price, kind, label) => {
      const value = Number(price);
      if (!Number.isFinite(value)) return;
      const y = series.priceToCoordinate(value);
      if (y == null || y < 10 || y > paneHeight - 10) return;
      parts.push(`<div class="lab-price-tag is-${kind}" style="top:${Math.round(y)}px"><b>${escapeHtml(label)}</b><span>${value.toFixed(2)}</span></div>`);
    };
    levels.forEach((level) => addTag(level, 'level', 'Manual level'));
    triggers.forEach(({ side, price }) => addTag(price, 'trigger', `${side.toUpperCase()} trigger`));
    if (signal) addTag(signal.entry, 'entry', 'Entry high');
    const markerStyle = { breakout: ['B', 'is-breakout'], armed: ['P', 'is-armed'], trigger: ['T', 'is-trigger'], wick: ['W', 'is-armed'], invalidated: ['X', 'is-invalid'], expired: ['E', 'is-expired'], blocked: ['!', 'is-invalid'] };
    if (state.run) {
      state.run.steps.slice(0, state.position + 1).forEach((step) => {
        ['ce', 'pe'].forEach((side) => {
          (step.events[side] || []).forEach((event) => {
            const style = markerStyle[event.kind];
            if (!style) return;
            const bar = step.bar;
            const time = unixTime(bar.time);
            const x = chart.timeScale().timeToCoordinate(time);
            if (x == null) return;
            const anchor = Number(side === 'ce' ? bar.low : bar.high);
            const anchorY = series.priceToCoordinate(anchor);
            if (anchorY == null) return;
            const direction = side === 'ce' ? 'up' : 'down';
            const y = side === 'ce' ? anchorY + 9 : anchorY - 33;
            if (y < 0 || y > paneHeight - 18) return;
            parts.push(`<div class="lab-chart-arrow ${style[1]}" style="left:${Math.round(x)}px;top:${Math.round(y)}px">${chartArrowSvg(direction)}<em>${side.toUpperCase()} ${style[0]}</em></div>`);
          });
        });
      });
    }
    host.innerHTML = parts.join('');
  }
  function renderChartLegend(levels, triggers) {
    const markerKeys = [
      ['is-breakout', 'B', 'Breakout'], ['is-armed', 'P', 'Armed'], ['is-trigger', 'T', 'Call'],
      ['is-wick', 'W', 'Wick only'], ['is-invalid', 'X', 'Invalid'], ['is-expired', 'E', 'Expired'],
    ];
    const parts = [];
    levels.forEach((level) => parts.push(`<span class="lab-legend-item is-level"><i></i>Level ${num(level)}</span>`));
    triggers.forEach(({ side }) => parts.push(`<span class="lab-legend-item is-trigger"><i></i>${side.toUpperCase()} Trigger</span>`));
    markerKeys.forEach(([kind, letter, label]) => parts.push(`<span class="lab-legend-item"><b class="lab-marker-key ${kind}">${letter}</b>${label}</span>`));
    $('#labChartLegend').innerHTML = parts.join('');
  }
  function renderChart() {
    ensureChart();
    if (!state.series) return;
    const bars = state.run?.steps.map((step) => step.bar) || state.draft?.bars || [];
    state.series.setData(bars.map((bar, index) => !state.run || index <= state.position
      ? { time: unixTime(bar.time), open: +bar.open, high: +bar.high, low: +bar.low, close: +bar.close }
      : { time: unixTime(bar.time) }));
    state.priceLines.forEach((line) => state.series.removePriceLine(line));
    const levels = state.run?.case_snapshot.levels || state.draft?.levels || [];
    const triggers = triggerLevels();
    const signal = (state.run?.signals || []).find((item) => Number(item.signal_idx) === state.position);
    state.priceLines = levels.map((level) => state.series.createPriceLine({ price: +level, color: 'rgba(108,169,244,.8)', lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: '' }));
    state.priceLines.push(...triggers.map(({ side, price }) => state.series.createPriceLine({ price, color: side === 'ce' ? 'rgba(47,211,156,.82)' : 'rgba(251,113,133,.82)', lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: '' })));
    if (signal) state.priceLines.push(state.series.createPriceLine({ price: signal.entry, color: 'rgba(203,213,225,.46)', lineWidth: 1, lineStyle: 1, axisLabelVisible: false, title: '' }));
    const numeric = bars.map((bar) => ({ high: Number(bar.high), low: Number(bar.low) })).filter((bar) => Number.isFinite(bar.high) && Number.isFinite(bar.low));
    if (numeric.length) {
      const low = Math.min(...numeric.map((bar) => bar.low));
      const high = Math.max(...numeric.map((bar) => bar.high));
      const pad = Math.max(3, Math.ceil((high - low) * 0.45));
      state.series.applyOptions({ autoscaleInfoProvider: () => ({ priceRange: { minValue: Math.floor(low) - pad, maxValue: Math.ceil(high) + pad } }) });
    }
    state.series.setMarkers([]);
    renderChartLegend(levels, triggers);
    const viewportKey = `${state.run?.id || 'preview'}:${state.selected || state.draft?.id || 'new'}:${bars.length}`;
    if (state.chartViewportKey !== viewportKey) { frameChart(); state.chartViewportKey = viewportKey; }
    requestAnimationFrame(renderChartAnnotations);
  }
  function renderSide(side, step) {
    const label = side === 'ce' ? 'Ce' : 'Pe';
    const card = $(`#lab${label}Card`);
    card.querySelector('h3').textContent = `${side.toUpperCase()} decision`;
    const stateNumber = step.state[side];
    const events = step.events[side] || [];
    const last = events.at(-1)?.kind;
    const disabled = state.run?.case_snapshot.side !== 'BOTH' && state.run?.case_snapshot.side !== side.toUpperCase();
    const stateText = disabled ? 'Disabled' : last === 'trigger' ? 'Triggered' : last === 'invalidated' ? 'Invalidated' : last === 'expired' ? 'Expired' : last === 'blocked' ? 'Blocked' : stateNumber === 2 ? 'Armed' : stateNumber === 1 ? 'Breakout' : 'Idle';
    card.dataset.status = stateText.toLowerCase();
    $(`#lab${label}State`).textContent = stateText;
    const expected = step.bar[`expected_${side}`] || 'none';
    const actual = events.map((event) => event.kind).join(', ') || 'none';
    const comparison = $(`#lab${label}Events`);
    comparison.textContent = `Suggested: ${expected} · Engine: ${actual}`;
    comparison.dataset.result = expected === 'none' && actual === 'none' ? 'neutral' : expected.replaceAll(' ', '') === actual.replaceAll(' ', '') ? 'match' : 'mismatch';
    $(`#lab${label}Explain`).textContent = step.explain[side].text;
    $(`#lab${label}Measured`).textContent = `Evidence: ${step.explain[side].measured}`;
    $(`#lab${label}Code`).textContent = `Code: nifty_three_phase.py · ${step.explain[side].code}`;
    card.classList.toggle('lab-mismatch', expected.replaceAll(' ', '') !== actual.replaceAll(' ', ''));
  }
  function renderSignals() {
    const box = $('#labSignals');
    const send = $('#labSendTest');
    const visible = (state.run?.signals || []).map((signal, index) => ({ signal, index })).filter(({ signal }) => Number(signal.signal_idx) <= state.position);
    if (!state.run) {
      box.innerHTML = '<p class="lab-signal-empty">Run the case to see the ticket issued at the selected candle.</p>';
      send.dataset.send = '';
      send.disabled = true;
      return;
    }
    if (!visible.length) {
      box.innerHTML = '<p class="lab-signal-empty">No signal at this candle. Step or play forward to the trigger candle.</p>';
      send.dataset.send = '';
      send.disabled = true;
      return;
    }
    const one = (value) => Number(value).toLocaleString('en-IN', { minimumFractionDigits: 1, maximumFractionDigits: 2 });
    box.innerHTML = visible.map(({ signal }) => `<div class="lab-signal-line"><b>${escapeHtml(signal.side)} call - ${escapeHtml(signal.time)} IST chart candle</b><span>Entry: ${one(signal.entry)} | Stop: ${one(signal.stop)} | Target: ${one(signal.target)} | Level: ${num(signal.level)}</span></div>`).join('');
    const latest = visible.at(-1);
    send.dataset.send = String(latest.index);
    send.disabled = state.dirty;
  }
  function renderBaselineOptions() {
    const select = $('#labBaselineSelect');
    const caseData = state.caseData;
    const runs = (caseData?.history || []).slice().reverse();
    const currentRevision = state.run?.case_revision;
    const sameRevision = (item) => currentRevision === undefined || Number(item.revision) === Number(currentRevision);
    if (!runs.length) {
      select.innerHTML = '<option value="">Run this case at least twice</option>';
      select.disabled = true;
      state.baselineId = null;
      $('#labCompareRun').disabled = true;
      return;
    }
    select.disabled = false;
    const isOlder = (item) => String(item.at || '') < String(state.run?.at || '');
    select.innerHTML = runs.map((item) => {
      const unavailable = item.id === state.run?.id || !sameRevision(item) || !isOlder(item);
      const reason = item.id === state.run?.id ? ' · this run' : !sameRevision(item) ? ` · different revision (r${escapeHtml(item.revision)})` : !isOlder(item) ? ' · newer than this run' : '';
      return `<option value="${escapeHtml(item.id)}" ${unavailable ? 'disabled' : ''}>${escapeHtml(String(item.at || '').replace('T', ' ').slice(0, 16))} · ${escapeHtml(item.id.slice(0, 8))} · ${escapeHtml(item.actual_summary || 'run')}${reason}${item.source_status === 'missing' ? ' · snippet only' : ''}</option>`;
    }).join('');
    const candidates = runs.filter((item) => item.id !== state.run?.id && sameRevision(item) && isOlder(item));
    if (!candidates.length) {
      state.baselineId = null;
      select.value = '';
      select.innerHTML = `<option value="">No other run on this case revision (r${escapeHtml(currentRevision ?? caseData?.revision ?? '?')}) to compare</option>`;
      $('#labCompareRun').disabled = true;
      return;
    }
    if (!state.baselineId || !candidates.some((item) => item.id === state.baselineId)) {
      const reviewed = caseData?.last_review?.run_id;
      state.baselineId = reviewed && candidates.some((item) => item.id === reviewed) ? reviewed : candidates[0].id;
    }
    select.value = state.baselineId;
    $('#labCompareRun').disabled = !state.run || state.dirty || Boolean(state.engine?.restart_required);
  }
  function resetComparison() {
    state.comparison = null;
    state.checkedHunks = new Set();
    renderComparison();
  }
  async function loadComparison(options = {}) {
    if (!state.run || !state.baselineId) return;
    if (state.baselineId === state.run.id) { show('Choose a different baseline run.', 'warn'); return; }
    const button = $('#labCompareRun');
    button.disabled = true;
    try {
      const data = await api(`/api/phase2-lab/runs/${encodeURIComponent(state.baselineId)}/compare/${encodeURIComponent(state.run.id)}`);
      state.comparison = data;
      state.diffFile = null;
      state.checkedHunks = new Set();
      state.reviewedLines = new Set();
      state.codeView = 'diff';
      renderComparison();
      const changed = (data.summary?.changed_files || []).length > 0;
      if (options.openCode === true) {
        await setCodeOpen(true, { verifiedPair: false });
        renderCodeView();
      } else if (!$('#labCodePanel').hidden) {
        renderCodeView();
      }
      setCompareBadge(options.auto ? 'Auto-paired' : 'Compared', 'good');
      if (options.auto && changed) {
        show('Paired with the run you reviewed. Open View Strategy Code to inspect the source diff.', 'success');
      } else if (!options.auto) {
        show('Runs paired on the same fixture. Select a candle to inspect the change.', 'success');
      }
    } catch (error) {
      state.comparison = null;
      renderComparison();
      setCompareBadge('Comparison blocked', 'bad');
      show(error.message, 'error');
    } finally {
      button.disabled = !state.run || !state.baselineId;
    }
  }
  function eventText(side, step) {
    const events = (step?.events?.[side] || []).map((item) => item.kind);
    if (!events.length) return 'no event';
    return events.map((kind) => {
      const event = step.events[side].find((item) => item.kind === kind);
      const level = event && Number.isFinite(Number(event.level)) ? ` @ ${num(event.level)}` : '';
      return `${kind}${level}`;
    }).join(' → ');
  }
  function stateText(step, side) {
    const stateNumber = step?.state?.[side] ?? 0;
    const last = (step?.events?.[side] || []).at(-1)?.kind;
    if (last === 'trigger') return 'Triggered';
    if (last === 'invalidated') return 'Invalidated';
    if (last === 'expired') return 'Expired';
    if (last === 'blocked') return 'Blocked';
    return stateNumber === 2 ? 'Armed' : stateNumber === 1 ? 'Breakout' : 'Idle';
  }
  function signalBadges(candle) {
    const fired = ['CE', 'PE'].filter((side) => Boolean(candle.current?.[`signal_${side.toLowerCase()}`]));
    if (fired.length) return `<span class="lab-signal-cell">${fired.map((side) => `<span class="lab-signal-pill is-good">${side} trigger - call</span>`).join('')}</span>`;
    const touched = ['CE', 'PE'].filter((side) => (candle.current?.events?.[side.toLowerCase()] || []).length);
    if (touched.length) return `<span class="lab-signal-cell">${touched.map((side) => `<span class="lab-signal-pill is-good">${side} Unchanged</span>`).join('')}</span>`;
    return '<span class="lab-signal-pill is-neutral">No change</span>';
  }
  function comparisonTrigger(candleIndex, step, side, stepKind) {
    const measured = String(step?.explain?.[side]?.measured || '');
    const parsed = measured.match(/trigger line\s+([\d.]+)/);
    if (parsed) return Number(parsed[1]);
    const buffer = Number(state.run?.case_snapshot.settings?.trig_buf ?? state.defaults.trig_buf ?? 0);
    const key = side === 'ce' ? 'ce_pb_high' : 'pe_pb_low';
    const candles = state.comparison?.candles || [];
    for (let index = Math.min(candleIndex, candles.length - 1); index >= 0; index -= 1) {
      const raw = candles[index]?.[stepKind]?.state?.[key];
      if (raw !== null && raw !== undefined && Number.isFinite(Number(raw))) return Number(raw) + (side === 'ce' ? buffer : -buffer);
    }
    return null;
  }
  function compareSideBox(candleIndex, step, side, bar, kind, quiet) {
    const className = kind === 'before' ? 'lab-compare-before' : 'lab-compare-now';
    const label = kind === 'before' ? 'Before ↓' : 'Now →';
    const disabled = state.run?.case_snapshot.side !== 'BOTH' && state.run?.case_snapshot.side !== side.toUpperCase();
    if (disabled) {
      return `<div class="${className}"><span class="lab-compare-label">${label}</span><b>Idle</b><em>Call: no</em><p>No event - disabled</p><p class="lab-compare-quiet">${escapeHtml(quiet)}</p></div>`;
    }
    const level = step?.state?.[`${side}_level`];
    const text = stateText(step, side);
    const title = level !== null && level !== undefined && text !== 'Idle' ? `${text} @ ${num(level)}` : text;
    const call = Boolean(step?.[`signal_${side}`]);
    const lines = [`<em>Call: ${call ? 'yes' : 'no'}</em>`];
    if (text !== 'Idle') {
      lines.push(`<p class="lab-compare-metric">High: ${Number(bar.high).toFixed(2)}</p>`);
      lines.push(`<p class="lab-compare-metric">Close: ${Number(bar.close).toFixed(2)}</p>`);
      const trigger = comparisonTrigger(candleIndex, step, side, kind === 'before' ? 'baseline' : 'current');
      if (trigger !== null) lines.push(`<p class="lab-compare-metric">Trigger: ${trigger.toFixed(2)}</p>`);
    } else {
      lines.push(`<p class="lab-compare-metric">No event</p>`);
    }
    lines.push(`<p class="lab-compare-quiet">${escapeHtml(quiet)}</p>`);
    return `<div class="${className}"><span class="lab-compare-label">${label}</span><b>${escapeHtml(title)}</b>${lines.join('')}</div>`;
  }
  function renderCompareCards() {
    const candle = state.comparison?.candles?.[state.position];
    if (!candle) {
      $('#labCompareCards').innerHTML = '<p class="lab-compare-empty">Run the case twice on the same revision, then compare a baseline to see Before → Now decisions for every candle.</p>';
      return;
    }
    const changed = (candle.differences || []).some((item) => item !== 'no change' && !item.includes('unchanged'));
    const quiet = changed ? (candle.differences || []).filter((item) => !item.includes('unchanged')).join(' · ') : 'No change';
    $('#labCompareCards').innerHTML = ['ce', 'pe'].map((side) => `<article class="lab-compare-card is-${side}">
        <div class="lab-compare-card-head"><h4>${side.toUpperCase()} Decision</h4><span class="lab-compare-date">${escapeHtml(candle.time)} IST</span></div>
        <div class="lab-compare-pair">
          ${compareSideBox(candle.index, candle.baseline, side, candle.bar, 'before', quiet)}
          ${compareSideBox(candle.index, candle.current, side, candle.bar, 'now', quiet)}
        </div>
      </article>`).join('');
  }
  function renderCompareRows() {
    const candles = state.comparison?.candles || [];
    $('#labCompareRows').innerHTML = candles.map((candle) => {
      const changed = (candle.differences || []).some((item) => item !== 'no change' && !item.includes('unchanged'));
      const meaningful = (candle.differences || []).filter((item) => !item.includes('unchanged'));
      const stateLevel = (candle.differences || []).filter((item) => !item.includes('call'));
      const differenceText = meaningful.length
        ? (meaningful.length > 1 ? `${meaningful[0]} +${meaningful.length - 1}` : meaningful[0])
        : (stateLevel[0] || (candle.differences || [])[0] || 'no change');
      const reviewed = candle.reviewed || {};
      const clock = String(candle.time || '').slice(11, 16) || candle.time;
      return `<tr data-compare-index="${candle.index}" class="${candle.index === state.position ? 'is-current' : ''} ${changed ? 'is-changed' : 'is-unchanged'}">
        <td><time>${escapeHtml(clock)}</time></td>
        <td>${escapeHtml(eventText('ce', candle.baseline))} - ${escapeHtml(eventText('pe', candle.baseline))}</td>
        <td>${escapeHtml(eventText('ce', candle.current))} - ${escapeHtml(eventText('pe', candle.current))}</td>
        <td>${escapeHtml(differenceText)}</td>
        <td>${escapeHtml(`CE ${reviewed.ce || 'none'} - ${reviewed.signal_ce ? 'call' : 'no call'}, PE ${reviewed.pe || 'none'} - ${reviewed.signal_pe ? 'call' : 'no call'}`)}</td>
        <td>${signalBadges(candle)}</td>
      </tr>`;
    }).join('') || '<tr><td colspan="6" class="lab-compare-empty">No candles in this comparison.</td></tr>';
  }
  function renderComparison() {
    const data = state.comparison;
    const panel = $('#labComparePanel');
    panel.hidden = false;
    if (!data) {
      $('#labCompareRows').innerHTML = '<tr><td colspan="6" class="lab-compare-empty">Run the case twice on the same revision to see before and after candles.</td></tr>';
      $('#labCompareCards').innerHTML = '<p class="lab-compare-empty">Pair this run with an earlier baseline to see what the code changed on every candle.</p>';
      $('#labCompareNotice').textContent = '';
      setCompareBadge('No comparison');
      if ($('#labCodeMeta')) $('#labCodeMeta').textContent = 'Complete strategy source';
      if (state.source) renderDiff();
      return;
    }
    const summary = data.summary || {};
    const detail = [];
    if (summary.snippet_only) detail.push('Source snapshots are incomplete for this pair.');
    if (data.diff?.snippet_only) detail.push(data.diff.note || 'Source snapshots are incomplete for this pair.');
    else if (data.diff && data.diff.available === false) detail.push('No source hunk changed for this pair.');
    $('#labCompareNotice').textContent = detail.join(' · ');
    renderCompareCards();
    renderCompareRows();
    renderDiff();
  }
  function selectCompareCandle(index) {
    if (!state.comparison) return;
    const clamped = Math.max(0, Math.min(state.comparison.candles.length - 1, index));
    state.position = clamped;
    renderRun();
    const candle = state.comparison.candles[clamped];
    if (state.chart && state.series && candle) {
      try { state.chart.setCrosshairPosition(Number(candle.bar.close), unixTime(candle.time), state.series); } catch (_) { /* the table still selects */ }
    }
  }
  function sideForStep(step, run) {
    const rawSide = String(run?.case_snapshot?.side || state.draft?.side || 'CE');
    const sides = rawSide === 'BOTH' ? ['ce', 'pe'] : [rawSide.toLowerCase()];
    return sides.find((side) => (step?.events?.[side] || []).length) || sides[0];
  }
  function renderSelectedCandle(step, run) {
    if (!step || !run) {
      $('#labSelectedTime').textContent = '—';
      $('#labSelectedDecision').textContent = '—';
      $('#labSelectedReason').textContent = 'Run the case to see what the engine decided at this candle.';
      $('#labSelectedMeasured').textContent = '';
      $('#labSelectedCode').textContent = '';
      return;
    }
    const side = sideForStep(step, run);
    $('#labSelectedTime').textContent = `${step.bar.time} IST`;
    $('#labSelectedDecision').textContent = `${side.toUpperCase()} decision: ${stateText(step, side)}`;
    $('#labSelectedReason').textContent = step.explain?.[side]?.text || '—';
    $('#labSelectedMeasured').textContent = `Evidence: ${step.explain?.[side]?.measured || '—'}`;
    $('#labSelectedCode').textContent = `Code: nifty_three_phase.py · ${step.explain?.[side]?.code || '—'}`;
  }
  function updateScrubProgress(run) {
    const scrub = $('#labScrub');
    const pct = run && run.steps.length > 1 ? (state.position / (run.steps.length - 1)) * 100 : 0;
    scrub.style.setProperty('--lab-progress', `${pct}%`);
  }
  function renderRun() {
    const run = state.run;
    ['labPrev', 'labPlay', 'labNext', 'labScrub'].forEach((id) => { $(`#${id}`).disabled = !run; });
    $('#labReviewJump').disabled = !run || state.dirty;
    $('.lab-analysis-grid').classList.toggle('is-preview', !run);
    $('.lab-side-grid').hidden = !run;
    const verdictDisabled = !run || state.dirty;
    ['#labConfirmSuggestion', '#labMarkIncorrect', '#labAddNote'].forEach((selector) => { $(selector).disabled = verdictDisabled; });
    $('#labReplayToggle').disabled = !run;
    if (!run) {
      $('#labReplayPanel').hidden = true;
      $('#labReplayToggle').setAttribute('aria-expanded', 'false');
      $('#labConfirmSuggestion').textContent = 'Confirm Suggestion';
    }
    updateReviewFields();
    $('#labCopyRequest').disabled = !$('#labChangeRequest').value;
    $('#labRunSummary').textContent = state.dirty && run ? 'Unsaved edits — playback still shows the last saved run.' : run ? `${run.actual_summary} · case revision ${run.case_revision} · your verdict decides if this is right` : "Run the case to hear the engine's answer.";
    renderSetupTitle(run?.actual_summary || state.caseData?.title || '');
    $('#labMatch').textContent = run ? (run.suggestion_matches ? 'Matches suggestion - not a verdict' : 'Differs from suggestion - not a verdict') : '—';
    $('#labMatch').className = `lab-chip lab-match ${run ? (run.suggestion_matches ? 'good' : 'bad') : ''}`;
    $('#labScrub').max = run ? run.steps.length - 1 : 0;
    $('#labScrub').value = run ? state.position : 0;
    $('#labPosition').textContent = run ? `Step ${state.position + 1}/${run.steps.length}` : 'Step —';
    updateScrubProgress(run);
    renderSignals();
    if (!run) {
      $('#labStepMeta').textContent = 'Run the case to see what the engine decided.';
      const side = state.draft?.side || 'BOTH';
      $('#labCeCard').hidden = side === 'PE';
      $('#labPeCard').hidden = side === 'CE';
      $('.lab-side-grid').classList.toggle('is-single', side !== 'BOTH');
      renderChart();
      renderSelectedCandle(null, null);
      ['Ce', 'Pe'].forEach((side) => {
        $(`#lab${side}Card h3`).textContent = `${side.toUpperCase()} decision`;
        $(`#lab${side}State`).textContent = '—';
        $(`#lab${side}Events`).textContent = '—';
        $(`#lab${side}Explain`).textContent = '—';
        $(`#lab${side}Measured`).textContent = '';
        $(`#lab${side}Code`).textContent = '';
        $(`#lab${side}Card`).classList.remove('lab-mismatch');
        delete $(`#lab${side}Card`).dataset.status;
        delete $(`#lab${side}Events`).dataset.result;
      });
      renderCodeFocus();
      markGuideCurrent();
      renderFixControls();
      return;
    }
    $('#labCeCard').hidden = run.case_snapshot.side === 'PE';
    $('#labPeCard').hidden = run.case_snapshot.side === 'CE';
    $('.lab-side-grid').classList.toggle('is-single', run.case_snapshot.side !== 'BOTH');
    const step = run.steps[state.position];
    $('#labStepMeta').textContent = `Selected candle · ${step.bar.time} IST`;
    renderSide('ce', step); renderSide('pe', step);
    renderSelectedCandle(step, run);
    const decisionSide = sideForStep(step, run);
    $('#labConfirmSuggestion').textContent = `Confirm Suggestion: ${stateText(step, decisionSide)}`;
    renderChart();
    renderCodeFocus();
    markGuideCurrent();
    if (state.comparison) { renderCompareCards(); syncCompareRows(); }
    renderFixControls();
    Array.from($('#labBarRows').rows).forEach((row, index) => row.classList.toggle('is-current', index === state.position));
  }
  function syncCompareRows() {
    $('#labCompareRows').querySelectorAll('[data-compare-index]').forEach((row) => {
      row.classList.toggle('is-current', Number(row.dataset.compareIndex) === state.position);
    });
  }
  function setPosition(index) { if (!state.run) return; state.position = Math.max(0, Math.min(state.run.steps.length - 1, index)); renderRun(); }
  function manualSeek(index) {
    stopPlay();
    state.playbackId = null;
    state.replayComplete = false;
    setPosition(index);
    setReplayStatus('Manual stepping does not send alerts. Press Play for a new timed replay.');
  }
  function focusCandleOnChart(index) {
    const bar = state.run?.steps[index]?.bar || state.draft?.bars?.[index];
    if (!bar) return;
    if (state.run) manualSeek(index);
    else { state.previewFocus = index; markGuideCurrent(); }
    if (state.chart && state.series && Number.isFinite(Number(bar.close))) {
      try { state.chart.setCrosshairPosition(Number(bar.close), unixTime(bar.time), state.series); }
      catch (_) { /* The timestamp chip still selects the candle. */ }
    }
  }
  function replayToken() {
    return window.crypto?.randomUUID?.() || `${Date.now().toString(16)}-${Math.random().toString(16).slice(2)}`;
  }
  async function refreshReplaySettings() {
    state.replaySettings = await api('/api/phase2-lab/replay-settings');
    renderReplaySettings();
  }
  function queueNextBar(index, playbackId) {
    const gap = Number($('#labReplaySpeed').value) || 12;
    const due = Date.now() + gap * 1000;
    const update = () => { if (state.playing && playbackId === state.playbackId) setReplayStatus(`Playing · next simulated 5-minute candle in ${Math.max(0, Math.ceil((due - Date.now()) / 1000))}s`, 'playing'); };
    update();
    state.countdown = setInterval(update, 1000);
    state.timer = setTimeout(() => {
      clearInterval(state.countdown);
      state.countdown = null;
      state.timer = null;
      if (!state.playing || playbackId !== state.playbackId) return;
      setPosition(index + 1);
      playCurrentBar();
    }, gap * 1000);
  }
  async function refreshReplayHistory() {
    try {
      const data = await api('/api/phase2-lab');
      state.cases = data.cases || state.cases;
      renderHistory();
      renderLog();
    } catch (_) { /* The in-page replay timeline still shows each result. */ }
  }
  async function playCurrentBar() {
    const playbackId = state.playbackId;
    if (!state.playing || !state.run || state.replaySendingId === playbackId) return;
    const run = state.run;
    const index = state.position;
    const step = run.steps[index];
    if (!step) return;
    let row = state.replayRows.find((item) => item.index === index);
    if (!row) {
      row = { index, full: step.bar.time, chart: step.bar.time.slice(11, 16), close: datePlusFive(step.bar.time).slice(11, 16), tone: 'neutral', parts: [] };
      state.replayRows.push(row);
    }
    const alerts = ['ce', 'pe'].flatMap((side) => (step.events[side] || []).filter((event) => ['armed', 'trigger'].includes(event.kind)).map((event) => ({ side: side.toUpperCase(), kind: event.kind })));
    if (!alerts.length && !row.parts.length) row.parts.push('No ARMED/TRIGGER event');
    state.replaySendingId = playbackId;
    try {
      if (alerts.length) {
        try { await refreshReplaySettings(); }
        catch (error) { row.tone = 'error'; row.parts.push(`Alert settings unavailable: ${error.message}`); renderReplayRows(); stopPlay(); setReplayStatus(`Alert settings unavailable: ${error.message}`, 'error'); return; }
      }
      for (const alert of alerts) {
        if (!state.playing || playbackId !== state.playbackId) return;
        const key = `${index}:${alert.side}:${alert.kind}`;
        if (state.replaySeen.has(key)) continue;
        state.replaySeen.add(key);
        row.tone = alert.kind;
        const slot = row.parts.length;
        const label = `${alert.side} ${alert.kind.toUpperCase()}`;
        if (!state.replaySettings?.[alert.kind]) {
          row.tone = 'off';
          row.parts.push(`${label}: test switch off`);
          renderReplayRows();
          continue;
        }
        row.parts.push(`${label}: sending…`);
        renderReplayRows();
        setReplayStatus(`Sending TEST ${alert.kind.toUpperCase()} for ${row.close} IST…`, alert.kind);
        try {
          const result = await api('/api/phase2-lab/replay-alert', 'POST', { run_id: run.id, bar_index: index, side: alert.side, kind: alert.kind, playback_id: playbackId });
          if (result.skipped) { row.tone = 'off'; row.parts[slot] = `${label}: skipped · ${result.reason}`; }
          else if (result.delivery?.ok) {
            const delivered = new Date(result.delivery.at).toLocaleTimeString('en-GB', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', second: '2-digit' });
            row.parts[slot] = `${label}: delivered #${result.delivery.message_id} at ${delivered} IST`;
            if (playbackId === state.playbackId) show(`TEST ${alert.kind.toUpperCase()} delivered · Telegram #${result.delivery.message_id}.`, 'success');
          } else { row.tone = 'error'; row.parts[slot] = `${label}: failed · ${result.delivery?.error || 'Telegram did not accept it'}`; }
        } catch (error) { row.tone = 'error'; row.parts[slot] = `${label}: failed · ${error.message}`; }
        renderReplayRows();
      }
    } finally {
      if (state.replaySendingId === playbackId) state.replaySendingId = null;
    }
    renderReplayRows();
    if (!state.playing || playbackId !== state.playbackId) return;
    if (index >= run.steps.length - 1) {
      state.replayComplete = true;
      stopPlay();
      setReplayStatus('Replay complete. Press Play to send a fresh test sequence.', 'complete');
      renderReplayRows();
      refreshReplayHistory();
      return;
    }
    queueNextBar(index, playbackId);
  }
  async function togglePlay() {
    if (!state.run) return;
    if (state.playing) { stopPlay(); setReplayStatus('Paused. Press Play to continue this replay.'); return; }
    if (!state.playbackId || state.replayComplete) {
      resetReplay();
      if (state.position >= state.run.steps.length - 1) setPosition(0);
      state.playbackId = replayToken();
    }
    state.playing = true;
    const playButton = $('#labPlay');
    playButton.setAttribute('aria-pressed', 'true');
    playButton.setAttribute('aria-label', 'Pause replay');
    setReplayStatus('Starting timed replay…', 'playing');
    try { await refreshReplaySettings(); }
    catch (error) { stopPlay(); setReplayStatus(`Cannot check test switches: ${error.message}`, 'error'); return; }
    if (state.playing && !state.timer && state.replaySendingId !== state.playbackId) playCurrentBar();
  }
  function deliveryCell(deliveries) {
    return deliveries?.length ? deliveries.map((item) => `${item.ok ? 'Delivered' : 'Failed'} ${escapeHtml((item.kind || 'trigger').toUpperCase())}${item.message_id ? ` #${escapeHtml(item.message_id)}` : ''}`).join('<br>') : '—';
  }
  function renderHistory() {
    const selectedCase = currentCase();
    const items = selectedCase?.history || [];
    const latestId = items.at(-1)?.id;
    $('#labHistoryTitle').textContent = selectedCase ? `Case ${selectedCase.case_number} history` : 'Case history';
    $('#labHistoryRows').innerHTML = items.length ? items.slice().reverse().map((item) => {
      const fixStatus = item.id === latestId ? fixLabel(selectedCase?.fix?.status || 'not_started') : '—';
      const stale = item.id === latestId && selectedCase?.fix?.stale ? ' · stale' : '';
      const pairBlocked = item.id === state.run?.id || (state.run && Number(item.revision) !== Number(state.run.case_revision));
      const pairTitle = item.id === state.run?.id ? 'This is the run being compared' : 'Only runs from the same case revision can be paired';
      return `<tr data-run="${escapeHtml(item.id)}" class="${item.id === state.run?.id ? 'is-current' : ''}">
        <td>${escapeHtml(String(item.at).slice(0, 16).replace('T', ' '))}<small>r${item.revision} · ${escapeHtml(item.id)}</small><button type="button" class="btn btn-sm lab-baseline-pick" data-baseline="${escapeHtml(item.id)}" ${pairBlocked ? 'disabled' : ''} title="${escapeHtml(pairTitle)}">Use as baseline</button></td>
        <td>${escapeHtml(item.actual_summary)}</td>
        <td>${item.suggestion_matches ? 'Match' : 'Difference'}</td>
        <td><span class="lab-chip ${verdictClass(item.verdict)}">${escapeHtml(verdictLabel(item.verdict))}</span></td>
        <td>${escapeHtml(fixStatus)}${stale ? '<small>Stale</small>' : ''}</td>
        <td>${deliveryCell(item.deliveries || (item.delivery ? [item.delivery] : []))}</td>
        <td>${item.code_checks?.length ? codeChecksCell(item) : 'Line map not captured for this older run'}<small>Code ${escapeHtml(item.code_fingerprint)}</small></td>
      </tr>`;
    }).join('') : '<tr><td colspan="7">Run this case to begin its history.</td></tr>';
  }
  function codeChecksCell(item) {
    const checks = item.code_checks || [];
    if (!checks.length) return 'No code line map available.';
    const lineList = [...new Set(checks.map((check) => `L${check.line}`))].join(' · ');
    const captured = item.source_status === 'captured';
    const origin = captured ? 'Captured with this run' : item.code_checks_origin === 'run' ? 'Snippet only (no source snapshot)' : 'Mapped from current source';
    const changed = item.code_checks_fingerprint !== item.current_code_fingerprint;
    const mismatch = item.last_run ? item.code_checks_fingerprint !== item.last_run.code_fingerprint : item.code_fingerprint && item.code_checks_fingerprint !== item.code_fingerprint;
    const note = changed ? 'Current file differs from captured run.' : mismatch ? 'Current line map may differ from the older run.' : '';
    return `<details class="lab-log-code"><summary>${checks.length} checks · ${escapeHtml(lineList)}</summary><small>${origin} · code ${escapeHtml(item.code_checks_fingerprint)}${note ? ` · ${escapeHtml(note)}` : ''}</small>${checks.map((check) => `<div class="lab-log-check"><b>${escapeHtml(check.side)} · L${escapeHtml(check.line)} · ${escapeHtml(check.description)}</b><small>${escapeHtml(check.candle_time)} IST · ${escapeHtml(check.file)}${check.exact === false ? ' · section fallback' : ''}</small><code>${escapeHtml(check.source)}</code></div>`).join('')}</details>`;
  }
  function renderLog() {
    $('#labLogRows').innerHTML = state.cases.map((item) => `<tr data-case="${escapeHtml(item.id)}" class="${item.id === state.selected ? 'is-current' : ''}"><td><b>${item.case_number}. ${escapeHtml(item.title)}</b><small>${escapeHtml(item.id)} · revision ${item.revision}</small></td><td>${escapeHtml(state.rules[item.rule]?.description || item.rule)}</td><td>${codeChecksCell(item)}</td><td>${escapeHtml(item.side)}</td><td>${escapeHtml(caseDialogue(item).tester)}<small>Focus candle: ${escapeHtml(item.bars?.[focusCandleIndex(item)]?.time || '—')} IST</small></td><td>${escapeHtml(item.last_run?.actual_summary || 'Not run')}</td><td><span class="lab-chip ${verdictClass(item.last_review?.verdict || 'unreviewed')}">${escapeHtml(verdictLabel(item.last_review?.verdict || 'unreviewed'))}</span></td><td>${escapeHtml(fixLabel(item.fix?.status || 'not_started'))}${item.fix?.stale ? '<small>Stale</small>' : ''}</td><td>${item.last_delivery ? (item.last_delivery.ok ? `Delivered #${escapeHtml(item.last_delivery.message_id)}` : 'Failed') : '—'}</td><td>${item.run_count || 0}</td></tr>`).join('');
  }
  async function recordReview() {
    if (!state.run || !$('#labVerdict').value) return;
    const verdict = $('#labVerdict').value;
    const body = { run_id: state.run.id, verdict, view: $('#labView').value.trim() };
    const result = await api('/api/phase2-lab/reviews', 'POST', body);
    $('#labCopyRequest').disabled = false;
    const run = state.run;
    await loadCatalog(state.selected);
    state.run = run;
    state.caseData = state.cases.find((item) => item.id === state.selected) || state.caseData;
    fillReview(result.review);
    renderBrief(run.case_snapshot);
    renderCaseTimeline(run.case_snapshot);
    renderFixControls();
    renderExpectations(state.caseData);
    state.baselineId = result.review.run_id;
    state.baselineManual = false;
    renderBaselineOptions();
    renderRun(); renderHistory();
    show('Decision recorded for this run and revision. The coding-agent prompt uses your reasoning.', 'success');
  }
  async function changeFixStatus(status) {
    if (!state.caseData?.last_review || !status || state.fixBusy) return;
    state.fixBusy = true;
    const previous = state.caseData?.fix?.status || 'not_started';
    const select = $('#labFixStatus');
    select.disabled = true;
    try {
      const baseline = state.caseData.last_review.run_id || state.run?.id;
      const comparison = state.comparison?.pair?.current?.id || (state.run && state.run.id !== baseline ? state.run.id : null);
      const body = { case_id: state.caseData.id, case_revision: state.caseData.revision, status, actor: $('#labActor').value.trim() || 'reviewer', baseline_run_id: baseline };
      if (['change_detected', 'retest_passed'].includes(status)) {
        if (!comparison) throw new Error('Run the current code and compare it with the baseline run before using this status.');
        body.comparison_run_id = comparison;
      }
      const result = await api('/api/phase2-lab/fix-status', 'POST', body);
      state.caseData.fix = result.fix;
      const item = state.cases.find((entry) => entry.id === state.caseData.id);
      if (item) item.fix = result.fix;
      renderFixControls();
      renderHistory();
      renderLog();
      show(`Fix status: ${fixLabel(status)}.`, 'success');
    } catch (error) {
      select.value = previous;
      show(error.message, 'error');
    } finally {
      state.fixBusy = false;
      select.disabled = false;
    }
  }
  async function saveExpectations() {
    if (!state.caseData || !state.run) { show('Run the case before saving expectations.', 'warn'); return; }
    const rows = Array.from($('#labExpectationRows').rows).map((row) => ({
      time: row.querySelector('time')?.textContent || '',
      ce: row.querySelector('[data-exp="ce"]').value.trim(),
      pe: row.querySelector('[data-exp="pe"]').value.trim(),
      signal_ce: row.querySelector('[data-exp-signal="ce"]').checked,
      signal_pe: row.querySelector('[data-exp-signal="pe"]').checked,
    }));
    if (rows.length !== state.run.steps.length) { show('The expectation table does not match this run.', 'error'); return; }
    try {
      const result = await api('/api/phase2-lab/expectations', 'POST', { case_id: state.caseData.id, revision: state.caseData.revision, run_id: state.run.id, note: state.caseData.reviewed_expectation?.note || '', expectations: rows });
      state.caseData.reviewed_expectation = result.expectation;
      const item = state.cases.find((entry) => entry.id === state.caseData.id);
      if (item) item.reviewed_expectation = result.expectation;
      renderExpectations(state.caseData);
      renderFixControls();
      if (state.comparison) await loadComparison();
      show('Reviewed expected timeline saved. This is now the acceptance baseline, not the starter suggestion.', 'success');
    } catch (error) { show(error.message, 'error'); }
  }
  async function previewPrompt() {
    const review = state.caseData?.last_review;
    if (!review) { show('Save a verdict before generating a prompt.', 'warn'); return; }
    const runId = review.run_id || state.run?.id;
    if (!runId) { show('The reviewed run is no longer available.', 'error'); return; }
    try {
      const data = await api(`/api/phase2-lab/runs/${encodeURIComponent(runId)}/prompt?review_id=${encodeURIComponent(review.id)}`);
      state.prompt = data;
      $('#labPromptText').value = data.prompt;
      $('#labPromptMeta').textContent = `${data.verdict.replaceAll('_', ' ')} · baseline ${runId.slice(0, 8)} · current ${shortHash(Object.values(data.current_hashes || {})[0])} · ${data.prompt.length.toLocaleString('en-IN')} characters`;
      $('#labPromptPanel').hidden = false;
      $('#labPromptStatus').textContent = 'Previewed. Copy it into your coding agent when ready.';
    } catch (error) { show(error.message, 'error'); }
  }
  async function copyPrompt() {
    const text = $('#labPromptText').value;
    if (!text) { show('Preview the prompt first.', 'warn'); return; }
    try {
      await navigator.clipboard.writeText(text);
      $('#labPromptStatus').textContent = 'Prompt copied. Paste it into your coding agent.';
      show('Coding-agent prompt copied.', 'success');
    } catch (_) {
      $('#labPromptText').focus();
      $('#labPromptText').select();
      show('Copy failed. The prompt is selected; copy it manually.', 'warn');
    }
  }
  function checkedHunkPayload() {
    const payload = [];
    diffFiles().forEach((file) => (file.hunks || []).forEach((hunk) => {
      if (!state.checkedHunks.has(hunk.id)) return;
      payload.push({ file: file.file, old_start: hunk.old_start, old_end: hunk.old_end, new_start: hunk.new_start, new_end: hunk.new_end, id: hunk.id });
    }));
    return payload;
  }
  function checkedLinePayload() {
    return Array.from(state.reviewedLines).map((value) => {
      const index = value.lastIndexOf(':');
      return { file: value.slice(0, index), line: Number(value.slice(index + 1)) };
    }).filter((item) => item.file && Number.isInteger(item.line));
  }
  async function verifyFix(status) {
    if (!state.comparison) { show('Compare the current run with the baseline before verifying.', 'warn'); return; }
    const reviewedRun = state.caseData?.last_review?.run_id;
    if (reviewedRun && state.comparison.pair.baseline.id !== reviewedRun) {
      show('This comparison uses a different baseline. Compare the run you actually reviewed before verifying.', 'warn');
      return;
    }
    if (!$('#labFinalReview').checked) { show('Tick the final review statement before verifying.', 'warn'); return; }
    const hunks = checkedHunkPayload();
    const lines = checkedLinePayload();
    if (status === 'verified_fixed' && !hunks.length && !lines.length) {
      show('Tick at least one changed hunk or source line you personally reviewed.', 'warn');
      return;
    }
    try {
      const body = {
        case_id: state.caseData.id,
        case_revision: state.caseData.revision,
        status,
        actor: $('#labActor').value.trim() || 'reviewer',
        baseline_run_id: state.comparison.pair.baseline.id,
        comparison_run_id: state.comparison.pair.current.id,
        reviewed_hunks: hunks,
        reviewed_lines: lines,
        reviewer_note: $('#labVerifyNote').value.trim(),
        regressions: $('#labRegressions').value.trim(),
        final_review: true,
      };
      const result = await api('/api/phase2-lab/fix-status', 'POST', body);
      state.caseData.fix = result.fix;
      const item = state.cases.find((entry) => entry.id === state.caseData.id);
      if (item) item.fix = result.fix;
      $('#labFinalReview').checked = false;
      renderFixControls();
      renderHistory();
      renderLog();
      if (state.coverage) await loadCoverage(state.coverageFile);
      show(status === 'verified_fixed' ? 'Verified fixed recorded for this pair and source hashes.' : 'Documentation verification recorded.', 'success');
    } catch (error) { show(error.message, 'error'); }
  }
  async function loadCoverage(file = state.coverageFile) {
    try {
      state.coverageFile = file;
      state.coverage = await api(`/api/phase2-lab/coverage?file=${encodeURIComponent(file)}`);
      renderCoverage();
    } catch (error) { show(error.message, 'error'); }
  }
  function renderCoverage() {
    const data = state.coverage;
    if (!data) return;
    $('#labCoverageSummary').textContent = `${data.file} @ ${shortHash(data.sha256)} · ${data.reviewed_lines} reviewed of ${data.total_lines} executable lines. Branch/test coverage is shown separately and is not inferred from review.`;
    $('#labCoverageComplete').textContent = data.complete ? 'Complete' : `${data.unreviewed_lines} unreviewed · ${data.conditions_unreviewed} branches`;
    $('#labCoverageComplete').className = `lab-chip ${data.complete ? 'good' : 'pending'}`;
    $('#labCoverageCounts').textContent = `${data.reviewed_lines} reviewed · ${data.unreviewed_lines} not reviewed · ${data.stale_lines} stale · ${data.conditions_total} conditions (${data.conditions_unreviewed} without a reviewed line)`;
    $('#labCoverageBranches').textContent = `Branch coverage: ${data.branch_coverage?.measured ? 'measured' : 'not measured'} · Test coverage: ${data.test_coverage?.measured ? 'measured' : 'not measured'}`;
    const filter = $('#labCoverageFilter').value;
    const lines = (data.lines || []).filter((line) => filter === 'all' || line.status === filter);
    $('#labCoverageRows').innerHTML = lines.length ? lines.map((line) => `<tr data-coverage-line="${line.line}" class="is-${line.status}"><td><input type="checkbox" data-coverage-check="${line.line}" aria-label="Mark line ${line.line} reviewed"></td><td>${line.line}</td><td><code>${escapeHtml(line.text)}</code></td><td><span class="lab-chip ${line.status === 'reviewed' ? 'good' : line.status === 'stale' ? 'pending' : ''}">${escapeHtml(line.status.replaceAll('_', ' '))}</span></td><td>${escapeHtml((line.cases || []).join(', ') || '—')}</td></tr>`).join('') : '<tr><td colspan="5">No lines match this filter.</td></tr>';
    $('#labCoverageUnresolved').textContent = data.unresolved?.length
      ? `${data.unresolved.length} reviewed line(s) no longer map cleanly: ${data.unresolved.slice(0, 8).map((item) => `L${item.line}`).join(', ')}. Re-review the current source.`
      : 'Every stored review maps to the current source hash.';
    $('#labCoverageSelectAll').checked = false;
  }
  async function markCoverage() {
    const values = Array.from($('#labCoverageRows').querySelectorAll('[data-coverage-check]:checked')).map((input) => Number(input.dataset.coverageCheck));
    if (!values.length) { show('Select at least one line to mark reviewed.', 'warn'); return; }
    try {
      const result = await api('/api/phase2-lab/coverage/review', 'POST', { file: state.coverageFile, lines: values, note: $('#labCoverageNote').value.trim(), actor: 'reviewer' });
      state.coverage = result.coverage;
      renderCoverage();
      show(`${values.length} line(s) marked as personally reviewed for ${state.coverageFile}.`, 'success');
    } catch (error) { show(error.message, 'error'); }
  }
  async function refreshEngine() {
    try {
      setEngine(await api('/api/phase2-lab/engine'));
      state.source = null;
      renderFixControls();
      renderBaselineOptions();
      if (state.engine?.restart_required) show('Source files changed on disk. Restart the Flask server before running a new comparison.', 'warn');
      else show('Engine matches the source files on disk.', 'success');
    } catch (error) { show(error.message, 'error'); }
  }
  async function sendTest(index, button) {
    if (!state.run) return;
    button.disabled = true;
    try {
      const result = await api('/api/phase2-lab/send-test', 'POST', { run_id: state.run.id, signal_index: index });
      show(`Telegram accepted the TEST message · ID ${result.delivery.message_id}.`, 'success');
      await loadCatalog(state.selected);
    } catch (error) { show(error.message, 'error'); }
    finally { button.disabled = false; }
  }
  function openVerdict(verdict = '', options = {}) {
    if (!state.run) { show('Run the case before giving a verdict.', 'warn'); return; }
    if (state.dirty) { show('Save the case edits before reviewing this run.', 'warn'); return; }
    const panel = $('#labReviewSection');
    panel.open = true;
    if (verdict) $('#labVerdict').value = verdict;
    const view = $('#labView');
    if (verdict === 'correct' && !view.value.trim()) view.value = `Confirmed suggestion: ${state.run.actual_summary}.`;
    updateReviewFields();
    requestAnimationFrame(() => {
      panel.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      if (options.focus) {
        if (verdict === 'correct') $('#labSaveReview').focus();
        else view.focus();
      }
    });
  }
  function bind() {
    $('#labEditToggle').addEventListener('click', () => setEditorOpen($('#labEditorPanel').hidden));
    $('#labCodeToggle').addEventListener('click', () => setCodeOpen($('#labCodePanel').hidden));
    $('#labCodeClose').addEventListener('click', () => setCodeOpen(false));
    $('#labCodeFullscreen').addEventListener('click', () => setCodeFullscreen(!$('#labCodePanel').classList.contains('is-fullscreen')));
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || $('#labCodePanel').hidden || !$('#labCodePanel').classList.contains('is-fullscreen')) return;
      event.preventDefault();
      setCodeFullscreen(false);
      $('#labCodeFullscreen').focus();
    });
    window.addEventListener('hashchange', () => { if (!root.getClientRects().length) setCodeFullscreen(false); });
    $('#labCodeJump').addEventListener('click', () => jumpToCode());
    $('#labCodeOutline').addEventListener('change', (event) => { jumpToCode(event.target.value); event.target.value = ''; });
    document.querySelectorAll('#labCodeTabs [data-code-view]').forEach((button) => button.addEventListener('click', () => { if (button.dataset.codeView === 'diff' && !state.comparison) { show('Compare two runs first to see the source diff.', 'warn'); return; } setCodeView(button.dataset.codeView); }));
    $('#labDiffFile').addEventListener('change', (event) => { state.diffFile = event.target.value; renderDiff(); if (state.codeView === 'side') renderSideView(); });
    $('#labDiffBody').addEventListener('change', (event) => {
      const checkbox = event.target.closest('[data-hunk-check]');
      if (!checkbox) return;
      const id = checkbox.dataset.hunkCheck;
      if (checkbox.checked) state.checkedHunks.add(id); else state.checkedHunks.delete(id);
      const section = checkbox.closest('[data-hunk]');
      if (section) section.classList.toggle('is-checked', checkbox.checked);
      renderDiffChecklist();
    });
    $('#labDiffBody').addEventListener('click', (event) => {
      const section = event.target.closest('[data-hunk]');
      if (!section || event.target.closest('input')) return;
      const checkbox = section.querySelector('[data-hunk-check]');
      if (!checkbox) return;
      checkbox.checked = !checkbox.checked;
      if (checkbox.checked) state.checkedHunks.add(checkbox.dataset.hunkCheck); else state.checkedHunks.delete(checkbox.dataset.hunkCheck);
      section.classList.toggle('is-checked', checkbox.checked);
      renderDiffChecklist();
    });
    $('#labSourceLines').addEventListener('click', (event) => {
      const line = event.target.closest('[data-source-line]');
      if (!line || !state.source) return;
      const value = `${state.source.file}:${line.dataset.sourceLine}`;
      if (state.reviewedLines.has(value)) state.reviewedLines.delete(value); else state.reviewedLines.add(value);
      line.classList.toggle('is-reviewed', state.reviewedLines.has(value));
      $('#labVerifyStatus').textContent = `${state.reviewedLines.size} source line(s) selected for verification.`;
    });
    $('#labRunCase').addEventListener('click', () => run().catch((error) => show(error.message, 'error')));
    $('#labCaseSearch').addEventListener('input', renderCaseOptions);
    $('#labCaseOptions').addEventListener('click', (event) => { const option = event.target.closest('[data-case-choice]'); if (option) chooseCase(option.dataset.caseChoice); });
    $('#labCasePicker').addEventListener('toggle', () => { if ($('#labCasePicker').open) { renderCaseOptions(); $('#labCaseSearch').focus(); } });
    $('#labCasePicker').addEventListener('keydown', (event) => {
      if (event.key === 'Escape') { event.preventDefault(); $('#labCasePicker').open = false; $('#labCasePicker > summary').focus(); return; }
      if (!['ArrowDown', 'ArrowUp'].includes(event.key) || event.target.id === 'labCaseSearch') return;
      if (!$('#labCasePicker').open) { if (event.key === 'ArrowDown') { event.preventDefault(); $('#labCasePicker').open = true; } return; }
      const options = Array.from($('#labCaseOptions').querySelectorAll('[data-case-choice]'));
      const index = options.indexOf(document.activeElement);
      const next = options[index + (event.key === 'ArrowDown' ? 1 : -1)] || (event.key === 'ArrowDown' ? options[0] : options.at(-1));
      if (next) { event.preventDefault(); next.focus(); }
    });
    document.addEventListener('click', (event) => { if ($('#labCasePicker').open && !$('#labCasePicker').contains(event.target)) $('#labCasePicker').open = false; });
    $('#labCaseTimeline').addEventListener('click', (event) => {
      const button = event.target.closest('[data-candle-index]');
      if (button) focusCandleOnChart(Number(button.dataset.candleIndex));
    });
    $('#labRule').addEventListener('change', updateRuleCode);
    $('#labNewCase').addEventListener('click', () => {
      const copied = collectCase(); copied.id = ''; copied.revision = 0; copied.title = `Copy of ${copied.title}`;
      state.selected = null; state.caseData = null; state.run = null;
      state.comparison = null; state.baselineId = null; renderComparison();
      fillEditor(copied); renderRun(); renderHistory();
      renderBrief(copied);
      renderCaseTimeline(copied);
      renderBaselineOptions();
      $('#labCasePicker').open = false;
      $('#labCaseSearch').value = '';
      $('#labCaseSelectedNumber').textContent = '—';
      $('#labCaseSelectedTitle').textContent = copied.title;
      $('#labCaseSelectedRevision').textContent = '';
      $('#labCaseStatus').textContent = 'Unsaved';
      $('#labCaseStatus').className = 'lab-chip pending';
      renderCaseOptions();
      markDirty();
      setEditorOpen(true);
    });
    $('#labAddBar').addEventListener('click', () => {
      const bars = collectBars(); const last = bars.at(-1);
      bars.push({ time: datePlusFive(last?.time) || '2026-11-16 09:15', open: last?.close || '', high: last?.close || '', low: last?.close || '', close: last?.close || '', expected_ce: '', expected_pe: '' });
      renderBars(bars); markDirty();
    });
    $('#labBarRows').addEventListener('click', (event) => {
      const button = event.target.closest('[data-remove]'); if (!button) return;
      const bars = collectBars(); if (bars.length <= 2) { show('A case needs at least two candles.', 'warn'); return; }
      bars.splice(Number(button.dataset.remove), 1); renderBars(bars); markDirty();
    });
    $('#labSave').addEventListener('click', () => save().catch((error) => show(error.message, 'error')));
    $('#labSaveRun').addEventListener('click', () => run().catch((error) => show(error.message, 'error')));
    $('#labPrev').addEventListener('click', () => manualSeek(state.position - 1));
    $('#labNext').addEventListener('click', () => manualSeek(state.position + 1));
    $('#labReviewJump').addEventListener('click', () => openVerdict('', { focus: true }));
    $('#labDisclaimerClose').addEventListener('click', () => { $('#labDisclaimer').hidden = true; });
    $('#labConfirmSuggestion').addEventListener('click', () => openVerdict('correct'));
    $('#labMarkIncorrect').addEventListener('click', () => openVerdict('change_requested', { focus: true }));
    $('#labAddNote').addEventListener('click', () => openVerdict('', { focus: true }));
    $('#labSpark').addEventListener('click', () => openVerdict('', { focus: true }));
    $('#labVerdictBar').addEventListener('click', (event) => {
      if (event.target.closest('button')) return;
      const panel = $('#labReviewSection');
      panel.open = !panel.open;
    });
    $('#labSendTest').addEventListener('click', (event) => {
      const button = event.currentTarget;
      if (button.dataset.send === '' || button.dataset.send === undefined) return;
      sendTest(Number(button.dataset.send), button);
    });
    $('#labReplayToggle').addEventListener('click', (event) => {
      if (!state.run) return;
      const panel = $('#labReplayPanel');
      const open = panel.hidden;
      panel.hidden = !open;
      event.currentTarget.setAttribute('aria-expanded', String(open));
    });
    document.addEventListener('keydown', (event) => {
      if (!root.getClientRects().length || event.altKey || event.ctrlKey || event.metaKey) return;
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      if (event.target.closest('input, textarea, select, [contenteditable="true"]')) return;
      if (!state.run) return;
      event.preventDefault();
      manualSeek(state.position + (event.key === 'ArrowRight' ? 1 : -1));
    });
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      const panel = $('#labReviewSection');
      if (panel?.open) panel.open = false;
    });
    $('#labScrub').addEventListener('input', (event) => manualSeek(Number(event.target.value)));
    $('#labPlay').addEventListener('click', togglePlay);
    $('#labSaveReview').addEventListener('click', () => recordReview().catch((error) => show(error.message, 'error')));
    $('#labVerdict').addEventListener('change', updateReviewFields);
    $('#labView').addEventListener('input', updateReviewFields);
    $('#labSaveExpectations').addEventListener('click', () => saveExpectations());
    $('#labFixStatus').addEventListener('change', (event) => {
      const value = event.target.value;
      if (!value) return;
      if (value === 'verified_fixed' || value === 'documentation_verified') {
        event.target.value = state.caseData?.fix?.status || 'not_started';
        show('Use the review-proof buttons in the code panel for a final verification.', 'warn');
        return;
      }
      changeFixStatus(value);
    });
    $('#labPromptPreview').addEventListener('click', () => previewPrompt());
    $('#labPromptClose').addEventListener('click', () => { $('#labPromptPanel').hidden = true; });
    $('#labPromptCopy').addEventListener('click', copyPrompt);
    $('#labVerifyButton').addEventListener('click', () => verifyFix('verified_fixed'));
    $('#labDocVerifyButton').addEventListener('click', () => verifyFix('documentation_verified'));
    $('#labEngineRefresh').addEventListener('click', refreshEngine);
    $('#labCompareRun').addEventListener('click', loadComparison);
    $('#labCompareClose').addEventListener('click', () => { state.comparison = null; renderComparison(); setCodeView('full'); });
    $('#labBaselineSelect').addEventListener('change', async (event) => {
      state.baselineId = event.target.value || null;
      state.baselineManual = true;
      state.comparison = null;
      renderComparison();
      renderBaselineOptions();
      $('#labCompareRun').disabled = !state.run || !state.baselineId || state.dirty;
      // Selecting a baseline immediately shows its diff instead of waiting for
      // a second click that users did not know they needed.
      if (state.run && state.baselineId && !state.dirty) await loadComparison({ auto: true });
    });
    $('#labCompareRows').addEventListener('click', (event) => {
      const row = event.target.closest('[data-compare-index]');
      if (row) selectCompareCandle(Number(row.dataset.compareIndex));
    });
    $('#labCoverageSection').addEventListener('toggle', () => { if ($('#labCoverageSection').open && !state.coverage) loadCoverage(); });
    $('#labCoverageFile').addEventListener('change', (event) => loadCoverage(event.target.value));
    $('#labCoverageFilter').addEventListener('change', renderCoverage);
    $('#labCoverageSelectAll').addEventListener('change', (event) => {
      $('#labCoverageRows').querySelectorAll('[data-coverage-check]').forEach((input) => { input.checked = event.target.checked; });
    });
    $('#labCoverageMark').addEventListener('click', markCoverage);
    $('#labCopyRequest').addEventListener('click', () => navigator.clipboard.writeText($('#labChangeRequest').value).then(() => show('Change request copied.', 'success')).catch(() => show('Copy failed. Select the text and copy it manually.', 'warn')));
    $('#labSignals').addEventListener('click', (event) => { const button = event.target.closest('[data-send]'); if (button) sendTest(Number(button.dataset.send), button); });
    $('#labLogRows').addEventListener('click', (event) => { if (event.target.closest('.lab-log-code')) return; const row = event.target.closest('[data-case]'); if (row) chooseCase(row.dataset.case); });
    $('#labHistoryRows').addEventListener('click', async (event) => {
      if (event.target.closest('.lab-log-code')) return;
      const baseline = event.target.closest('[data-baseline]');
      if (baseline) {
        state.baselineId = baseline.dataset.baseline;
        state.comparison = null;
        renderBaselineOptions();
        $('#labBaselineSelect').value = state.baselineId;
        renderComparison();
        if (state.run && state.baselineId && !state.dirty) await loadComparison({ auto: true });
        else show('Baseline selected. Run this case, then compare.', 'warn');
        return;
      }
      const row = event.target.closest('[data-run]'); if (!row) return;
      try {
        const detail = await api(`/api/phase2-lab/runs/${encodeURIComponent(row.dataset.run)}`);
        state.run = detail.run; state.position = Math.max(0, detail.run.steps.length - 1);
        state.comparison = null;
        renderBrief(detail.run.case_snapshot);
        renderCaseTimeline(detail.run.case_snapshot);
        fillReview(detail.review);
        renderFixControls();
        renderBaselineOptions();
        renderComparison();
        $('#labEditHint').textContent = `Viewing run from case revision ${detail.run.case_revision}; editor shows the current revision.`;
        renderRun(); renderHistory();
      } catch (error) { show(error.message, 'error'); }
    });
    root.addEventListener('input', (event) => { if (event.target.closest('.lab-editor')) markDirty(); });
    root.addEventListener('change', (event) => { if (event.target.closest('.lab-editor')) markDirty(); });
  }
  window.Phase2Lab = {
    async init() { if (state.initialized) return; state.initialized = true; bind(); try { await loadCatalog(); } catch (error) { show(error.message, 'error'); } },
    async refresh() {
      stopPlay();
      if (state.dirty) return;
      try {
        state.source = null;
        await loadCatalog(state.selected);
        if (!$('#labCodePanel').hidden) await setCodeOpen(true);
        if (state.coverage) await loadCoverage(state.coverageFile);
      } catch (error) { show(error.message, 'error'); }
    },
  };
})();
