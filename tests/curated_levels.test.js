const { test } = require('node:test');
const assert = require('node:assert/strict');
globalThis.crypto ||= require('node:crypto').webcrypto;
const { Editor } = require('../static/curated_levels.js');
const row = (id, price) => ({ id, price, tag: 'W', origin: 'auto', origin_id: id, locked: false });
const state = (items = [], revision = 0) => ({ mode: 'saved', saved_revision: revision,
  saved_at: revision ? '2026-12-22' : null, spot: 25_600, curated: { items, count: items.length } });

test('manual edits remain a draft until Save; polling never overwrites it', () => {
  const editor = new Editor(); editor.receive(state());
  editor.add(25_810, 'mine');
  editor.receive({ ...state(), session: 'next-day' });
  assert.equal(editor.rows.length, 1); assert.equal(editor.dirty, true);
  assert.equal(editor.state.curated.items.length, 0);
  const body = editor.payload(); assert.equal(body.items[0].tag, 'MINE');
  editor.accept(state(body.items, 1)); assert.equal(editor.dirty, false);
  editor.receive(state([], 0)); assert.equal(editor.rows.length, 1);
});
test('individual and all imports append without duplicates or moving edited levels', () => {
  const editor = new Editor(); editor.receive(state());
  const auto = [row('a', 25_500), row('b', 25_700), row('c', 25_900)];
  assert.equal(editor.importRows([auto[1]]), 1);
  editor.setPrice('b', 25_710);
  assert.equal(editor.importRows(auto), 2);
  assert.deepEqual(editor.rows.map((r) => r.price), [25_500, 25_710, 25_900]);
  assert.equal(editor.importRows(auto), 0);
});
test('unsaved locks, removals and imports can all be discarded', () => {
  const editor = new Editor(); editor.receive(state([row('a', 25_500)], 1));
  editor.setLocked('a', true); assert.throws(() => editor.remove('a'), /Unlock/);
  editor.setLocked('a', false); editor.remove('a'); editor.add(25_850);
  editor.discard(); assert.deepEqual(editor.rows, [row('a', 25_500)]);
  assert.equal(editor.dirty, false);
});
test('concurrent saves preserve the draft and require an explicit reload', () => {
  const editor = new Editor(); editor.receive(state([], 1)); editor.add(25_810);
  editor.receive(state([row('b', 25_900)], 2));
  assert.equal(editor.conflict, true); assert.throws(() => editor.payload(), /changed elsewhere/);
  assert.equal(editor.rows[0].price, 25_810);
  editor.discard(); assert.equal(editor.rows[0].price, 25_900); assert.equal(editor.conflict, false);
});
test('saving a removal can persist an empty ladder; imported rows respect the cap', () => {
  const editor = new Editor(); editor.receive(state([row('a', 25_500)], 1));
  editor.remove('a'); assert.deepEqual(editor.payload().items, []);
  assert.equal(editor.importRows(Array.from({length: 45}, (_, i) => row(String(i), 25_000 + i * 10))), 40);
  assert.throws(() => editor.add(25_850), /40/);
});

test('shared saves keep each studio Auto ladder and price context independent', () => {
  const live = new Editor(), replay = new Editor();
  live.receive({ ...state([row('saved', 25_500)], 1), session: '2026-12-23',
    spot: 25_600, auto: { count: 1, items: [row('live-auto', 25_700)] } });
  replay.receive({ ...state([row('saved', 25_500)], 1), session: '2026-11-01',
    spot: 24_000, auto: { count: 1, items: [row('history-auto', 24_100)] } });
  replay.importRows(replay.latest.auto.items);
  assert.equal(live.rows.length, 1); // A replay draft cannot change Live.
  const saved = { ...replay.latest, ...state(replay.payload().items, 2) };
  replay.accept(saved); live.receiveShared(saved);
  assert.deepEqual(live.rows, replay.rows);
  assert.equal(live.latest.session, '2026-12-23'); assert.equal(live.latest.spot, 25_600);
  assert.equal(live.latest.auto.items[0].id, 'live-auto');
  assert.equal(replay.latest.auto.items[0].id, 'history-auto');
});

test('saving in the other studio preserves an unfinished draft and reports conflict', () => {
  const live = new Editor(), replay = new Editor();
  live.receive(state([], 1)); replay.receive(state([], 1));
  live.add(25_810); replay.add(25_900);
  replay.accept(state(replay.payload().items, 2)); live.receiveShared(replay.latest);
  assert.equal(live.rows[0].price, 25_810); assert.equal(live.conflict, true);
  assert.throws(() => live.payload(), /changed elsewhere/);
  live.discard(); assert.deepEqual(live.rows, replay.rows);
});

function studioHarness() {
  const fs = require('node:fs'), vm = require('node:vm');
  const script = fs.readFileSync(require.resolve('../static/dashboard.js'), 'utf8');
  const elements = new Map(), requests = [];
  const get = (id) => {
    if (!elements.has(id)) elements.set(id, { hidden: false, disabled: false, value: '',
      innerHTML: '', textContent: '', contains: () => false, setAttribute() {}, querySelectorAll: () => [],
      classList: { remove() {}, add() {}, toggle() {} } });
    return elements.get(id);
  };
  const document = { activeElement: null, getElementById: get };
  const live = { ...state([], 0), session: '2026-12-23', auto: { count: 1, items: [row('live', 25_700)] } };
  const replay = { ...state([], 0), session: '2026-11-01', spot: 24_000,
    auto: { count: 2, items: [row('hist-a', 24_100), row('hist-b', 24_300)] } };
  let saved = { ...state([], 0) };
  const snapshot = (context) => require('../static/curated_levels.js').sharedState(context, saved);
  const context = { window: { NiftyCuratedLevels: require('../static/curated_levels.js') }, document,
    $: (selector) => get(selector.slice(1)), $$: () => [], BOOT: {}, Set, Map,
    fmt: { esc: (value) => String(value ?? '') }, toast() {},
    setTonedText: (id, text) => { get(id).textContent = text; },
    api: async (url, options) => {
      requests.push({ url, body: options.body });
      saved = state(options.body.items, options.body.saved_revision + 1);
      return { levels_state: snapshot(options.body.source === 'replay' ? replay : live) };
    },
  };
  vm.createContext(context);
  vm.runInContext(script.slice(script.indexOf('  const ATMOSPHERE_THEMES ='),
    script.indexOf('  window.NiftyDesk = NiftyDesk;')) + '\nglobalThis.desk = NiftyDesk;', context);
  const desk = context.desk;
  desk.replay = { session: replay.session }; desk.replayTracks = ['curated'];
  desk.loadLive = () => { desk.receiveSavedLevels(snapshot(live)); };
  desk.loadReplay = () => { desk.receiveSavedLevels(snapshot(replay), true); };
  desk.receiveSavedLevels(snapshot(live)); desk.receiveSavedLevels(snapshot(replay), true);
  return { desk, get, requests, live, replay };
}

test('real Replay editor imports into a draft, then Save updates both studios', async () => {
  const { desk, get, requests } = studioHarness();
  desk.importAutoLevel('hist-a', true);
  assert.equal(desk.replayCuratedEditor.rows.length, 1);
  assert.equal(desk.curatedEditor.rows.length, 0); assert.equal(requests.length, 0);
  assert(get('replayCuratedLevelMeta').textContent.startsWith('1 draft levels · 0 saved'));
  await desk.saveLevels(true);
  assert.equal(requests.length, 1); assert.equal(requests[0].url, '/api/nifty/levels/save');
  assert.equal(requests[0].body.source, 'replay'); assert.equal(requests[0].body.session, '2026-11-01');
  assert.deepEqual(desk.curatedEditor.rows, desk.replayCuratedEditor.rows);
  assert.equal(desk.curatedEditor.rows[0].price, 24_100);
  assert(get('curatedLevelMeta').textContent.includes('1 saved'));
  assert(get('replayCuratedLevelMeta').textContent.includes('1 saved'));
  assert.equal(desk.curatedEditor.latest.auto.items[0].id, 'live');
});

test('real replay import-all and manual additions discard without changing the shared save', () => {
  const { desk, get, requests } = studioHarness();
  desk.syncReplayLevels();
  get('replayLevelAddPrice').value = '24200'; get('replayLevelAddTag').value = 'MY';
  desk.addReplayLevel();
  assert.equal(desk.replayCuratedEditor.rows.length, 3);
  assert.equal(desk.curatedEditor.rows.length, 0); assert.equal(requests.length, 0);
  desk.resetReplayLevels();
  assert.equal(desk.replayCuratedEditor.rows.length, 0); assert.equal(requests.length, 0);
});

test('real Live save updates Replay and preserves an unfinished replay draft as a conflict', async () => {
  const { desk, get } = studioHarness();
  desk.importAutoLevel('hist-a', true); desk.importAutoLevel('live');
  await desk.saveLevels();
  assert.equal(desk.curatedEditor.rows[0].id, 'live');
  assert.equal(desk.replayCuratedEditor.rows[0].id, 'hist-a');
  assert.equal(desk.replayCuratedEditor.conflict, true);
  assert.equal(get('replayLevelSaveBtn').disabled, true);
  desk.resetReplayLevels();
  assert.deepEqual(desk.replayCuratedEditor.rows, desk.curatedEditor.rows);
  assert.equal(desk.replayCuratedEditor.latest.session, '2026-11-01');
});
