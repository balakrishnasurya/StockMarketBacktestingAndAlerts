const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const view = require('../static/nifty_trace_view.js');
const epoch = 1796980800;
const node = (bar, extra = {}) => ({ bar, epoch: epoch + bar * 300, time: `10:${String(bar * 5).padStart(2, '0')}`, ...extra });
function fixture(side = 'CE') {
  const long = side === 'CE', entry = 25840, stop = long ? 25820 : 25860, target = long ? 25880 : 25800;
  const first = { entry: 25830, stop: long ? 25810 : 25850, target: long ? 25870 : 25790 };
  const plan = { entry, stop, target };
  const armed = node(3, { kind: 'armed', trigger_level: entry, position_plan: plan });
  return { id: `test-${side}`, seq: 3, date: '2026-12-11', side, variant: 'auto', result: 'PASS',
    phase1: { level: 25825 },
    phase2: { breakout: node(0), armed, trigger: node(4, plan), end: null, outcome: 'triggered', trigger_level: entry,
      events: [node(0, { kind: 'breakout' }), node(1, { kind: 'armed', trigger_level: first.entry, position_plan: first }), armed, node(4, { kind: 'trigger' })] },
    phase3: { gate: 'PASS', strike: 25850 }, position_plan: plan,
    paper: { ...plan, entry_bar: 4, entry_epoch: epoch + 1200, exit_bar: 8, exit_epoch: epoch + 2400, exit: target, r: 2, state: 'closed', reason: 'target', gate_applied: false } };
}
test('CE and PE positions have correct risk, reward and exact recorded prices', () => {
  for (const side of ['CE', 'PE']) { const p = view.position(fixture(side), epoch + 3000); assert.equal(p.risk, 20); assert.equal(p.reward, 40); assert.equal(p.rr, 2); assert.equal(p.type, side === 'CE' ? 'long' : 'short'); assert.equal(p.to, epoch + 2400); }
});
test('null, zero-risk, non-finite and reversed prices do not draw invented positions', () => {
  for (const patch of [{stop:null},{entry:null},{stop:25840},{target:NaN},{target:25810},{entry:0}]) { const t=fixture();Object.assign(t.paper,patch);assert.equal(view.position(t,epoch),null); }
});
test('replay hides future setups, gates, fills and outcomes', () => {
  const t=fixture(); const original=JSON.stringify(t);
  assert.equal(view.project(t,-1,{close:25800}),null);
  const early=view.project(t,0,{close:25820});assert.equal(early.paper,null);assert.equal(early.phase2.trigger,null);assert.equal(early.phase3.gate,'NOT_REACHED');assert.equal(view.position(early,epoch),null);
  const beforeExit=view.project(t,7,{close:25850});assert.equal(beforeExit.paper.state,'open');assert.equal(beforeExit.paper.r,0.5);assert.equal(beforeExit.paper.exit_bar,null);assert.equal(beforeExit.paper.reason,'mark_to_market');
  assert.equal(view.project(t,8,{close:25880}).paper.state,'closed');
  assert.equal(JSON.stringify(t),original);
});
test('rewind restores the earlier ARM instead of leaking the final pullback', () => {
  const t=fixture();const first=view.project(t,2,{close:25815});const latest=view.project(t,3,{close:25830});
  assert.equal(view.position(first,epoch+600).entry,25830);assert.equal(view.position(latest,epoch+900).entry,25840);assert.equal(view.position(first,epoch+600).planned,true);
});
test('PE mark-to-market uses short direction and never final-session R', () => {const p=view.project(fixture('PE'),5,{close:25830}).paper;assert.equal(p.r,0.5);assert.equal(p.state,'open');});
test('end-of-data remains open even at its last recorded bar', () => {const t=fixture();Object.assign(t.paper,{state:'open',reason:'end_of_data'});assert.equal(view.project(t,8,{close:25845}).paper.state,'open');assert.equal(view.project(t,8,{close:25845}).paper.r,0.25);});
test('legacy paper records without exit timing cannot reveal future outcomes', () => {const t=fixture();delete t.paper.exit_bar;delete t.paper.exit_epoch;assert.equal(view.project(t,8,{close:25840}).paper.state,'open');assert.equal(view.position(t,epoch+3000).exit,null);});
test('a future fill is distinct from an already-triggered signal', () => {const t=fixture();t.paper.entry_bar=5;const p=view.project(t,4,{close:25840});assert.equal(p.paper,null);assert.equal(view.outcome(p).label,'Triggered');assert.equal(view.position(p,epoch+1200).planned,true);});
test('triggered setup without a paper fill uses the recorded strategy levels', () => {const t=fixture('PE');t.paper=null;const p=view.project(t,4,{close:25850});const position=view.position(p,epoch+1200);assert.equal(position.entry,25840);assert.equal(position.stop,25860);assert.equal(position.target,25800);assert.equal(position.planned,true);});
test('expired/invalidated setups never get filled position rectangles', () => {const t=fixture();t.paper=null;t.phase2.trigger=null;t.phase2.end=node(5,{kind:'expired'});assert.equal(view.position(t,epoch+2000),null);assert.equal(view.outcome(t).label,'Expired');});
test('box geometry mirrors long/short and handles one-bar trades and clipping', () => {
  for(const side of ['CE','PE']){const p=view.position(fixture(side),epoch);const g=view.boxGeometry(p,20,20,n=>26000-n,300);assert(g.right>g.left);assert(g.riskHeight>0);assert(g.rewardHeight>0);assert.equal(g.rewardTop,Math.min(g.entry,g.target));}
  assert.equal(view.boxGeometry(view.position(fixture(),epoch),-500,-400,n=>n,300),null);
});
test('OI BLOCK is independent from a Phase-2-only TP outcome', () => {const t=fixture();t.phase3.gate='BLOCK';t.result='BLOCK';assert.equal(view.outcome(t).label,'TP hit');assert.equal(view.outcome(t).detail,'+2.00R');});

function deskHarness() {
  const script=fs.readFileSync(require.resolve('../static/dashboard.js'),'utf8');
  const section=script.slice(script.indexOf('  const ATMOSPHERE_THEMES ='),script.indexOf('  window.NiftyDesk = NiftyDesk;'));
  const elements=new Map();
  const element=()=>({innerHTML:'',hidden:false,textContent:'',className:'',style:{},listeners:{},addEventListener(event,handler){this.listeners[event]=handler;},contains:()=>false,querySelector:selector=>selector.startsWith('#')?document.getElementById(selector.slice(1)):null,querySelectorAll:()=>[],setAttribute(){},classList:{toggle(){},add(){},remove(){}},scrollIntoView(){},closest:()=>null});
  const document={activeElement:null,getElementById(id){if(!elements.has(id))elements.set(id,element());return elements.get(id);},querySelector(selector){return this.getElementById(selector.slice(1));}};
  const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const calls=[];
  const context={TraceView:view,window:{},document,BOOT:{},Set,Map,console,
    $:selector=>document.querySelector(selector),$$:()=>[],cssVar:(_key,fallback)=>fallback,
    fmt:{esc,r:n=>n.toFixed(2)},DeskCharts:{clearFocus:()=>calls.push({clear:true}),focusSetup:(_host,focus)=>calls.push(focus),mountWithPayload(){},setChartStyle(){},setOverlay(){}},toast(){},setTonedText(){}};
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(require.resolve('../static/setup_trace_log.js'),'utf8'),context);
  context.window.SetupTraceLog=context.SetupTraceLog;
  vm.runInContext(`${section}\nglobalThis.desk=NiftyDesk;`,context);
  const desk=context.desk,t=fixture();
  desk.replay={traces:{items:[t]},bars:Array.from({length:10},(_,bar)=>({time:epoch+bar*300,close:25850})),steps:Array.from({length:10},(_,bar)=>({time:node(bar).time}))};
  desk.traces={items:[t],counts:{total:1,passed:1}};desk.chartFull={candles:desk.replay.bars};
  return {desk,t,elements,calls,document};
}
test('real row renderer has compact levels, escaped text, details and source-specific state', () => {
  const {desk,t}=deskHarness();t.phase1.tag='<img onerror="bad">';
  const html=desk.traceCard(t,{viewable:true,selected:true});assert(html.includes('trace-compact-main'));assert(html.includes('trace-level-card'));assert(html.includes('25,840.00'));assert(html.includes('LONG / CE'));assert(html.includes('&lt;img'));assert(!html.includes('<img'));assert(html.includes('aria-expanded="false"'));assert(html.indexOf('trace-phase-grid')<html.indexOf('trace-expanded'));assert(html.includes('01 Levels'));assert(html.includes('02 Pattern'));assert(html.includes('03 OI Gate'));
  desk.replayTraceExpanded.add(t.id);assert(desk.traceCard(t,{source:'replay'}).includes('aria-expanded="true"'));
});
test('shared replay table, KPIs, drawers, CSV and focused overlay update on rewind', () => {
  const {desk,t,document,calls}=deskHarness();desk.selectedReplayTraceId=t.id;
  desk.replayIndex=8;desk.renderReplayTraces();desk.refreshTraceView('replay');
  const table=desk.replaySetupTraceLog;
  table.toggleRow(t.id);
  assert(document.getElementById('replayTraceBody').innerHTML.includes('TP Hit'));
  assert.equal(calls.at(-1).position.state,'closed');
  assert.equal(table.rows[0].status,'pass');
  assert(contextCsv(table).includes('TP Hit'));
  desk.replayIndex=2;desk.renderReplayTraces();desk.refreshTraceView('replay');
  const html=document.getElementById('replayTraceBody').innerHTML;
  assert(!html.includes('TP Hit'));assert(!html.includes('+2.00R'));
  assert(!html.includes('OI gate PASS'));
  assert(!contextCsv(table).includes('TP Hit'));assert.equal(table.rows[0].status,'pending');
  assert.equal(table.payload.items[0].phase3.gate,'NOT_REACHED');
  assert.equal(calls.at(-1).position.entry,25830);
  assert.equal(t.paper.state,'closed');
});

const contextCsv=table=>require('../static/setup_trace_log.js').csvFor(table.visible);

test('live and replay table controls, selection and exports remain independent', () => {
  const {desk,t,document}=deskHarness();
  desk.replayIndex=8;desk.renderTraces();desk.renderReplayTraces();
  const live=desk.setupTraceLog,replay=desk.replaySetupTraceLog;
  assert.notEqual(live.ui.body,replay.ui.body);
  assert.notEqual(live.ui.csv,replay.ui.csv);
  assert.equal(replay.ids.clear,'replayTraceClearBtn');
  assert.equal(live.ids.clear,'traceClearBtn');
  replay.ui.search.value='missing setup';replay.ui.search.listeners.input();
  assert.equal(replay.visible.length,0);assert.equal(live.visible.length,1);
  replay.ui.search.value='';replay.ui.search.listeners.input();
  replay.ui.side.value='short';replay.ui.side.listeners.change();
  assert.equal(replay.visible.length,0);assert.equal(live.visible.length,1);
  replay.ui.side.value='both';replay.ui.side.listeners.change();
  replay.ui.kpis.listeners.click({target:{closest:()=>({dataset:{status:'pending'}})}});
  assert.equal(replay.visible.length,0);assert.equal(live.visible.length,1);
  desk.replayIndex=2;desk.renderReplayTraces();
  assert.equal(replay.visible.length,1);assert(!contextCsv(replay).includes('TP Hit'));
  replay.ui.expand.listeners.click();
  assert(replay.state.expanded.has(t.id));assert.equal(live.state.expanded.size,0);
  desk.selectedReplayTraceId=t.id;
  replay.root.listeners.click({target:{closest:selector=>selector==='#replayTraceClearBtn'?{}:null}});
  assert.equal(desk.selectedReplayTraceId,null);
  assert.equal(document.getElementById('replayTraceChartReview').hidden,true);
});

test('rewinding before a selected setup removes its row, chart selection and details', () => {
  const {desk,t,document,calls}=deskHarness();
  t.phase2.breakout.bar=3;
  desk.replayIndex=8;desk.renderReplayTraces();desk.selectedReplayTraceId=t.id;
  desk.replaySetupTraceLog.toggleRow(t.id);
  desk.replayIndex=2;desk.renderReplayTraces();
  assert.equal(desk.selectedReplayTraceId,null);
  assert.equal(desk.replaySetupTraceLog.rows.length,0);
  assert.equal(desk.replaySetupTraceLog.state.expanded.size,0);
  assert(document.getElementById('replayTraceBody').innerHTML.includes('Step forward'));
  assert.equal(document.getElementById('replayTraceChartReview').hidden,true);
  assert(calls.some(c=>c.clear));
});

test('replay table handles no session and missing trace payloads without touching live', () => {
  const {desk,document}=deskHarness();desk.renderTraces();
  const liveHtml=document.getElementById('setupTraceBody').innerHTML;
  desk.replay=null;desk.renderReplayTraces();
  assert(document.getElementById('replayTraceBody').innerHTML.includes('Load a replay session'));
  desk.replay={};desk.renderReplayTraces();
  assert(document.getElementById('replayTraceBody').innerHTML.includes('no setup traces'));
  assert.equal(document.getElementById('setupTraceBody').innerHTML,liveHtml);
});
test('real filter combines track, direction, state and gate without changing selection', () => {const {desk,t}=deskHarness();assert.equal(desk.filterTraces([t],'pass','auto','CE','closed').length,1);assert.equal(desk.filterTraces([t],'all','all','PE','all').length,0);});
test('real Clear view clears the overlay and ticket', () => {const {desk,t,document,calls}=deskHarness();desk.selectedTraceId=t.id;desk.refreshTraceView();assert.equal(document.getElementById('traceChartReview').hidden,false);desk.clearTraceView({silent:true});assert.equal(desk.selectedTraceId,null);assert.equal(document.getElementById('traceChartReview').hidden,true);assert(calls.some(c=>c.clear));});

function chainFixture() {
  return { source:'recorded', spot:25808.05, atm:25800, expiry:'2026-12-22', as_of:'2026-12-18T15:30:00+05:30',
    totals:{call_oi:1000,put_oi:1500},pcr:1.5,max_pain:25850,
    rows:[
      {strike:25850,call_oi:53.76,call_oi_chg:7.48,call_ltp:95.9,put_oi:19.85,put_oi_chg:13.31,put_ltp:124.75,max_pain:true},
      {strike:25750,call_oi:34.7,call_oi_chg:-2.88,call_ltp:149.6,put_oi:56.23,put_oi_chg:44.15,put_ltp:78.35},
      {strike:25800,call_oi:96.43,call_oi_chg:-24.77,call_ltp:120.35,put_oi:84.16,put_oi_chg:46.64,put_ltp:99.95,atm:true},
      {strike:25900,call_oi:87.51,call_oi_chg:0.65,call_ltp:null,put_oi:22.63,put_oi_chg:-0.187,put_ltp:153.25},
    ] };
}

test('live and replay chains share sorted rows, OI bars, signed units, ATM and spot geometry', () => {
  const {desk,document}=deskHarness(),chain=chainFixture(),original=JSON.stringify(chain);
  desk.renderChain(chain);desk.renderReplayChain(chain);
  const html=document.getElementById('optionChainTbody').innerHTML;
  assert.equal(html,document.getElementById('replayChainTbody').innerHTML);
  assert(html.indexOf('data-strike="25750"')<html.indexOf('data-strike="25800"'));
  assert(html.indexOf('data-strike="25800"')<html.indexOf('chain-spot-row'));
  assert(html.indexOf('chain-spot-row')<html.indexOf('data-strike="25850"'));
  assert.equal((html.match(/chain-spot-row/g)||[]).length,1);
  assert(html.includes('Spot 25,808.05'));
  assert(html.includes('96.43L'));assert(html.includes('(−24.77L)'));
  assert(html.includes('(+65K)'));assert(html.includes('(−18.7K)'));
  const atm=html.match(/<tr data-strike="25800"[\s\S]*?<\/tr>/)[0];
  assert(atm.includes('class="atm"'));assert(atm.includes('>ATM</span>'));
  assert(atm.includes('call-side left is-itm'));assert(!atm.includes('put-side is-itm'));
  assert(atm.includes('width:100.00%'));
  const higher=html.match(/<tr data-strike="25850"[\s\S]*?<\/tr>/)[0];
  assert(higher.includes('put-side left is-itm'));assert(!higher.includes('call-side is-itm'));
  assert.equal(document.getElementById('replayChainTitle').textContent,'Recorded Option Chain');
  assert.equal(document.getElementById('chainExpiry').textContent,'Expiry 22 DEC 2026');
  assert.equal(document.getElementById('chainRatioCall').style.width,'40.0%');
  assert(document.getElementById('chainAsOf').textContent.includes('15:30'));
  assert.equal(JSON.stringify(chain),original);
});

test('chain strike selection stays independent between the live and replay charts', () => {
  const {desk,document}=deskHarness(),chain=chainFixture();
  desk.pinnedStrike=25800;desk.replayPinnedStrike=25850;
  desk.renderChain(chain);desk.renderReplayChain(chain);
  const live=document.getElementById('optionChainTbody').innerHTML;
  const replay=document.getElementById('replayChainTbody').innerHTML;
  assert(live.includes('data-strike="25800" class="atm strike-selected"'));
  assert(replay.includes('data-strike="25850" class="max-pain strike-selected"'));
  assert(live.match(/<tr data-strike="25800"[\s\S]*?<\/tr>/)[0].includes('aria-pressed="true"'));
  assert(!replay.match(/<tr data-strike="25800"[\s\S]*?<\/tr>/)[0].includes('aria-pressed="true"'));
});

test('missing chain values stay unknown and do not invent spot shading or bar lengths', () => {
  const {desk,document}=deskHarness();
  desk.renderChain({source:'synthetic',rows:[null,{strike:null},{strike:'bad'},
    {strike:25800,call_oi:null,put_oi:0,call_oi_chg:null,put_oi_chg:0,call_ltp:null,put_ltp:0}]});
  const html=document.getElementById('optionChainTbody').innerHTML;
  assert.equal((html.match(/data-strike=/g)||[]).length,1);
  assert(!html.includes('is-itm'));assert(!html.includes('chain-spot-row'));
  assert(!html.includes('NaN'));assert(!html.includes('Infinity'));
  assert(html.includes('<span class="call-oi">—</span>'));
  assert(html.includes('<span class="put-oi">0</span>'));
  assert(html.includes('(—)'));assert(html.includes('width:0.00%'));
  assert(html.includes('class="chain-ltp call-side">—</td>'));
  assert.equal(document.getElementById('chainAsOf').textContent,'Illustrative data');
  assert.equal(document.getElementById('chainRatioCall').style.width,'50.0%');
  assert.equal(document.getElementById('chainTitle').textContent,'Synthetic OI · illustration');
});

test('spot divider handles range edges and empty snapshots remove old chain rows', () => {
  const {desk,document}=deskHarness(),chain=chainFixture();
  for(const spot of [25000,25750,27000]) {
    desk.renderChain({...chain,spot});
    const html=document.getElementById('optionChainTbody').innerHTML;
    assert.equal((html.match(/chain-spot-row/g)||[]).length,1);
    if(spot===25000) assert(html.startsWith('<tr class="chain-spot-row">'));
    if(spot===27000) assert(html.endsWith('</div></td></tr>'));
  }
  desk.renderChain({});
  assert(!document.getElementById('optionChainTbody').innerHTML.includes('data-strike'));
  assert(document.getElementById('optionChainTbody').innerHTML.includes('No option-chain snapshot'));
  assert.equal(document.getElementById('chainExpiry').textContent,'Expiry —');
});


test('replay uses the backend chain and source without overlaying a different recorded snapshot', () => {
  const {desk,document}=deskHarness();
  desk.normalizeChart=payload=>payload;desk.updateReplayLevelCount=()=>{};
  desk.renderReplayEvents=()=>{};desk.refreshTraceView=()=>{};desk.setPlayButton=()=>{};desk.stopPlay=()=>{};
  let phaseStep;
  desk.renderReplayTracks=step=>{phaseStep=step;};
  for (const [source,label] of [['historical','Historical Upstox'],['synthetic','Synthetic'],['recorded','Recorded Live']]) {
    const chain={...chainFixture(),source,source_label:label};
    const step={i:0,time:'09:15',price:25808.05,chain,phases:{phase3:{ce:{gate:'PASS'}}}};
    desk.replay.steps=[step];
    desk.replay.oi_source={selected:source,label};
    desk.replay.oi_recording={snapshots:[{time:'09:19',chain:{...chainFixture(),rows:[{strike:25800,call_oi:99999,put_oi:99999}]}}]};
    desk.stepReplay(0);
    assert.equal(phaseStep,step);
    assert.equal(document.getElementById('replayOiSourceBadge').textContent,label);
    assert.equal(document.getElementById('replayChainSource').textContent,label);
    const html=document.getElementById('replayChainTbody').innerHTML;
    assert(html.includes('96.43L'));assert(!html.includes('99,999'));
  }
});
