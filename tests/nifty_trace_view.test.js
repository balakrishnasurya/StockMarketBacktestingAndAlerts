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
  const element=()=>({innerHTML:'',hidden:false,textContent:'',className:'',contains:()=>false,querySelector:()=>null,querySelectorAll:()=>[],setAttribute(){},classList:{toggle(){}},scrollIntoView(){},closest:()=>null});
  const document={activeElement:null,getElementById(id){if(!elements.has(id))elements.set(id,element());return elements.get(id);},querySelector(selector){return this.getElementById(selector.slice(1));}};
  const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const calls=[];
  const context={TraceView:view,window:{},document,BOOT:{},Set,Map,console,
    $:selector=>document.querySelector(selector),$$:()=>[],cssVar:(_key,fallback)=>fallback,
    fmt:{esc,r:n=>n.toFixed(2)},DeskCharts:{clearFocus:()=>calls.push({clear:true}),focusSetup:(_host,focus)=>calls.push(focus)},toast(){},setTonedText(){}};
  vm.createContext(context);vm.runInContext(`${section}\nglobalThis.desk=NiftyDesk;`,context);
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
test('real replay rows, summary and focused overlay update at the cursor and on rewind', () => {
  const {desk,t,document,calls}=deskHarness();desk.selectedReplayTraceId=t.id;
  desk.replayIndex=8;desk.renderReplayTraces();desk.refreshTraceView('replay');assert(document.getElementById('replayTraceList').innerHTML.includes('TP hit'));assert.equal(calls.at(-1).position.state,'closed');
  desk.replayIndex=2;desk.renderReplayTraces();desk.refreshTraceView('replay');const html=document.getElementById('replayTraceList').innerHTML;assert(!html.includes('TP hit'));assert(!html.includes('+2.00R'));assert(!document.getElementById('replayTraceSummary').textContent.includes('1 pass'));assert.equal(calls.at(-1).position.entry,25830);
});
test('real filter combines track, direction, state and gate without changing selection', () => {const {desk,t}=deskHarness();assert.equal(desk.filterTraces([t],'pass','auto','CE','closed').length,1);assert.equal(desk.filterTraces([t],'all','all','PE','all').length,0);});
test('real Clear view clears the overlay and ticket', () => {const {desk,t,document,calls}=deskHarness();desk.selectedTraceId=t.id;desk.refreshTraceView();assert.equal(document.getElementById('traceChartReview').hidden,false);desk.clearTraceView({silent:true});assert.equal(desk.selectedTraceId,null);assert.equal(document.getElementById('traceChartReview').hidden,true);assert(calls.some(c=>c.clear));});
