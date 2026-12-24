// Dependency-free DOM harness for the single-view watchlist controls.
// Tests event logic, not browser layout; use a real device for visual checks.
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const html=fs.readFileSync(path.join(__dirname,'../static/index.html'),'utf8');
class Node {
  constructor(tag='div'){this.tagName=tag;this.children=[];this.handlers={};this.style={};this.value='';this.textContent='';this.disabled=false;this.hidden=false;}
  append(...nodes){this.children.push(...nodes)}
  replaceChildren(...nodes){this.children=[...nodes];this.textContent='';if(this.tagName==='select')this.value=''}
  addEventListener(event,fn){this.handlers[event]=fn}
  setAttribute(){}
  click(){if(!this.disabled)(this.handlers.click||this.onclick||(()=>{}))()}
}
const nodes={};for(const match of html.matchAll(/<([\w-]+)[^>]*\bid="([^"]+)"/g))nodes[match[2]]=new Node(match[1]);
const doc={getElementById:id=>{assert.ok(nodes[id],id);return nodes[id]},createElement:tag=>new Node(tag),createTextNode:text=>({textContent:text})};
const ctx=vm.createContext({document:doc,console,Date,Number,Math,JSON,Array,devicePixelRatio:1});
const script=html.split('<script>')[1].split('</script>')[0].replace(/setInterval\(\(\)=>\{if\(!busy\)refresh\(\)\},2500\);addEventListener[^\n]+/,'');
vm.runInContext(script,ctx);
const prices={BTC_USDT:100,ETH_USDT:20,SOL_USDT:5};
const state={active_account_id:'default',paused:true,pending:null,position:null,scanner_enabled:true,focus_symbol:'BTC_USDT',
  watchlist:['BTC_USDT'],rules:{reward_risk:2,equity_floor:80},account_halted:false,market_catalog:{symbols:Object.keys(prices),verified:true},
  strategy:'baseline',bar_seconds:900,server_time:1000,poll_interval:30,activity:{},history:[],analysis_log:[],scan_rows:[],
  market_details:Object.fromEntries(Object.entries(prices).map(([symbol,price])=>[symbol,{signal:'HOLD',latest:null,candle:{close:price}}]))};
ctx.fixture=state;
vm.runInContext('last=fixture;renderSettings(fixture)',ctx);
assert.equal(nodes['watchlist-chips'].children.length,1);
nodes['watchlist-add-select'].value='ETH_USDT';nodes['watchlist-add-select'].handlers.change();nodes['add-watchlist'].click();
nodes['watchlist-add-select'].value='SOL_USDT';nodes['watchlist-add-select'].handlers.change();nodes['add-watchlist'].click();
assert.equal(nodes['watchlist-chips'].children.length,3);
vm.runInContext('renderSettings(fixture)',ctx); // polling does not discard unsaved choices
assert.equal(nodes['watchlist-chips'].children.length,3);
assert.match(nodes['watchlist-count'].textContent,/3 \/ 10.*unsaved/);
assert.equal(state.watchlist.length,1); // add/remove are draft-only until Save
nodes['watchlist-chips'].children[1].children.at(-1).click();
assert.equal(nodes['watchlist-chips'].children.length,2);
state.watchlist=['BTC_USDT','ETH_USDT','SOL_USDT'];
vm.runInContext('watchDirty=false;watchKey=null;renderSettings(fixture)',ctx);
nodes['market-view'].value='ETH_USDT';nodes['market-view'].handlers.change();
assert.match(nodes['market-view-note'].textContent,/Viewing ETH_USDT · trading focus BTC_USDT/);
assert.equal(nodes['scan-indicators'].children[0].children[1].textContent,'20 USDT');
nodes['market-view'].value='SOL_USDT';nodes['market-view'].handlers.change();
assert.equal(nodes['scan-indicators'].children[0].children[1].textContent,'5 USDT');
assert.equal(state.focus_symbol,'BTC_USDT');
nodes['market-view'].value='';nodes['market-view'].handlers.change();
assert.equal(nodes['scan-indicators'].children[0].children[1].textContent,'100 USDT');
state.paused=false;vm.runInContext('renderSettings(fixture)',ctx);
assert.equal(nodes['add-watchlist'].disabled,true);
assert.equal(nodes['save-watchlist'].disabled,true);
state.paused=true;state.feed='hyperliquid';state.price_unit='USD';state.wallet_currency='USDC';
state.watchlist=['STRK_PERP','INIT_PERP','ZEC_PERP'];state.focus_symbol='STRK_PERP';
state.market_details={STRK_PERP:{signal:'HOLD',latest:null,candle:{close:.05}},INIT_PERP:{signal:'HOLD',latest:null,candle:{close:.25}},ZEC_PERP:{signal:'HOLD',latest:null,candle:{close:500}}};
state.market_catalog={symbols:state.watchlist,verified:true};
state.perpetual_reference={fresh:true,time:1000,markets:{INIT_PERP:{mark:.251,oracle:.249,funding:.00001}}};
vm.runInContext('watchDirty=false;watchKey=null;renderSettings(fixture)',ctx);
nodes['market-view'].value='INIT_PERP';nodes['market-view'].handlers.change();
assert.equal(nodes['scan-indicators'].children[0].children[1].textContent,'0.25 USD');
assert.equal(nodes['perp-reference'].hidden,false);
assert.equal(nodes['perp-values'].children[0].children[1].textContent,'0.251 USD');
assert.match(nodes['perp-reference-note'].textContent,/funding is not yet charged/);
assert.equal(state.focus_symbol,'STRK_PERP');
state.smart_enabled=true;
state.smart_scan={discovered:52,eligible:35,checked:25,warmed:20,current:12,batch:6,min_volume:250000,connected:true};
vm.runInContext('renderSettings(fixture)',ctx);
assert.equal(nodes['watchlist-form'].hidden,true);
assert.equal(nodes['smart-summary'].hidden,false);
assert.match(nodes['watchlist-count'].textContent,/35 eligible.*52 discovered/);
assert.match(nodes['smart-progress'].children[0].children[1].textContent,/25 \/ 35/);
assert.equal(nodes['market-view'].value,'INIT_PERP');
state.feed='mexc';state.wallet_currency='USDT';state.price_unit='USDT';
state.watchlist=['STRK_USDT','BTC_USDT'];state.focus_symbol='STRK_USDT';
state.market_details={STRK_USDT:{signal:'HOLD',latest:null,candle:{close:.05}},BTC_USDT:{signal:'HOLD',latest:null,candle:{close:47000}}};
state.smart_scan={discovered:520,eligible:510,checked:80,warmed:60,current:20,batch:36,min_volume:250000,connected:true,
  quote_interval_seconds:2,quote_checks:25,exit_checks:5,last_depth_latency:.5,modeled_taker_fee:.0008,history_limit_markets:512};
vm.runInContext('renderSettings(fixture)',ctx);
const displayed=nodes['smart-progress'].children.map(row=>row.children.map(n=>n.textContent).join(' ')).join(' ');
assert.match(displayed,/2 s \+ network latency/);
assert.match(displayed,/0.080% \/ side/);
assert.match(displayed,/Funding Excluded from simulated P&L/);
assert.match(nodes['smart-note'].textContent,/complete current coverage is not guaranteed/);
state.smart_scan.auto_recovery_enabled=true;
state.smart_scan.auto_recovery_pending=true;
state.smart_scan.recovery_samples=2;
state.paper_alerts={enabled:true,blocked:true,queued:3,sent:4,dropped:1,error:'Telegram rejected setup.'};
vm.runInContext('renderUnattended(fixture)',ctx);
const unattended=nodes['unattended-status'].children.map(row=>row.children.map(n=>n.textContent).join(' ')).join(' ');
assert.match(unattended,/Waiting · 2\/3 fresh quotes/);
assert.match(unattended,/Blocked · local setup needed/);
assert.match(unattended,/Queued alerts 3/);
assert.match(nodes['alert-warning'].textContent,/Pause entries cancels automatic recovery/);
console.log('Watchlist UI event harness passed: add/remove draft, poll persistence, selected market view, edit lock, perpetual reference, price units and smart coverage.');

// MEXC portfolio mode: two markets and independent quote state.
state.portfolio={max_positions:2,used_margin:55,available_margin_estimate:43,
  reserved_risk:1.9,margin_per_position:.32,total_margin_fraction:.64,total_risk_fraction:.02,
  positions:[
    {symbol:'STRK_USDT',side:'LONG',direction:1,entry:.05,stop:.049,target:.052,margin:27,risk:.95},
    {symbol:'BTC_USDT',side:'SHORT',direction:-1,entry:47000,stop:47500,target:46000,margin:28,risk:.95}
  ]};
state.position=state.portfolio.positions[0];
state.smart_scan.position_quotes={
  STRK_USDT:{quote:{bid:.051,ask:.0511,time_ms:1000000},quote_fresh:true,position_pnl:.9},
  BTC_USDT:{quote:{bid:46900,ask:46910,time_ms:980000},quote_fresh:false,position_pnl:.2}
};
vm.runInContext('riskDirty=false;renderSettings(fixture);renderPositions(fixture)',ctx);
assert.equal(nodes['portfolio-mode-label'].hidden,false);
assert.equal(nodes['max-positions'].value,'2');
assert.equal(nodes['max-positions'].disabled,true);
assert.equal(nodes['save-risk'].disabled,true);
assert.equal(nodes['position'].children.length,2);
assert.match(nodes['watchlist-note'].textContent,/up to 2 open position/);
assert.match(nodes['portfolio-summary'].children[0].children[1].textContent,/2 \/ 2/);
const summaries=nodes['position'].children.map(block=>block.children.map(row=>row.children.map(n=>n.textContent).join(' ')).join(' '));
assert.match(summaries[0],/STRK_USDT.*Quote freshness Live/);
assert.match(summaries[1],/BTC_USDT.*Quote freshness Stale/);
console.log('Portfolio UI harness passed: shared slots, separate positions and freshness, edit lock.');

// Manual exit controls retain snapshot identity and do not assume a fill.
state.portfolio.manual_close_enabled=true;
state.portfolio.positions[0].opened=1001;
state.portfolio.positions[1].opened=1002;
ctx.confirm=()=>true;
vm.runInContext('last=fixture;renderSettings(fixture);renderPositions(fixture)',ctx);
assert.equal(nodes['close-all-controls'].hidden,false);
assert.equal(nodes['close-all-paper'].disabled,false);
assert.match(nodes['position'].children[0].children.at(-1).textContent,/Close STRK_USDT paper position/);
state.portfolio.positions[0].exit_requested='Manual paper close';
vm.runInContext('renderSettings(fixture);renderPositions(fixture)',ctx);
assert.equal(nodes['position'].children[0].children.at(-1).disabled,true);
assert.equal(nodes['close-all-paper'].disabled,false);
state.portfolio.positions[1].exit_requested='Manual paper close';
vm.runInContext('renderSettings(fixture);renderPositions(fixture)',ctx);
assert.equal(nodes['close-all-paper'].disabled,true);
delete state.portfolio.positions[0].exit_requested;
delete state.portfolio.positions[1].exit_requested;
const requests=[];
ctx.captureRequest=(path,body,messageId)=>{requests.push({path,body:JSON.parse(JSON.stringify(body)),messageId});return true;};
vm.runInContext('accountRequest=async (path,body,messageId)=>captureRequest(path,body,messageId)',ctx);
(async()=>{
  ctx.confirm=()=>false;
  await vm.runInContext("requestPaperClose(fixture,[fixture.portfolio.positions[0]],false,'position-close-message')",ctx);
  assert.equal(requests.length,0);
  ctx.confirm=()=>true;
  await vm.runInContext("requestPaperClose(fixture,fixture.portfolio.positions,true,'close-message')",ctx);
  assert.equal(requests[0].path,'/api/paper/close');
  assert.deepEqual(requests[0].body,{expected_id:'default',positions:[{symbol:'STRK_USDT',opened:1001},{symbol:'BTC_USDT',opened:1002}],all_positions:true});
  assert.match(nodes['close-message'].textContent,/Exit requested/);
  state.position=null;state.portfolio.positions=[];
  vm.runInContext('renderSettings(fixture);renderPositions(fixture)',ctx);
  assert.equal(nodes['close-all-controls'].hidden,true);
  assert.equal(nodes['save-risk'].disabled,false);
  assert.match(nodes['close-message'].textContent,/All paper positions closed/);
  console.log('Manual close UI passed: confirmation, stale-safe references, pending latch, and settings unlock when flat.');
  // Start failures must survive the refresh that follows the action, even
  // when the transient feed error has already disappeared.
  ctx.document.querySelectorAll=()=>[];
  vm.runInContext('refresh=async()=>{};last=fixture',ctx);
  ctx.fetch=async()=>({status:409,ok:false,json:async()=>({error:'Combined paper daily loss cutoff; entries paused.'})});
  await vm.runInContext("act('resume')",ctx);
  assert.match(nodes['control-message'].textContent,/Start refused \(HTTP 409\).*daily loss cutoff/);
  ctx.fetch=async()=>({status:403,ok:false,json:async()=>({detail:'Cross-origin request refused'})});
  await vm.runInContext("act('resume')",ctx);
  assert.match(nodes['control-message'].textContent,/HTTP 403.*Cross-origin/);
  ctx.fetch=async()=>{throw Error('private diagnostic');};
  await vm.runInContext("act('resume')",ctx);
  assert.match(nodes['control-message'].textContent,/Cannot reach the local bot/);
  assert.doesNotMatch(nodes['control-message'].textContent,/private diagnostic/);
  ctx.fetch=async()=>({status:200,ok:true});
  await vm.runInContext("act('resume')",ctx);
  assert.equal(nodes['control-message'].textContent,'');
  state.chart_test={mode:'baseline',performance:{baseline:{trades:2,net_pnl:1.25,win_rate:50},smc:{trades:0,net_pnl:0,win_rate:null}}};
  state.chart_counts={evaluated:30,baseline_long:4,baseline_short:3,smc_long:1,smc_short:1,blocked:5};
  vm.runInContext('riskDirty=false;renderSettings(fixture);renderScan(fixture)',ctx);
  assert.equal(nodes['chart-mode-label'].hidden,false);
  assert.equal(nodes['chart-mode'].value,'baseline');
  assert.equal(nodes['chart-mode'].disabled,false);
  assert.equal(nodes['chart-test-summary'].hidden,false);
  assert.match(nodes['chart-comparison-values'].children[4].children[1].textContent,/5/);
  assert.equal(nodes['chart-research'].hidden,false);
  assert.match(nodes['chart-research-note'].textContent,/Shadow analysis only/);
  nodes['chart-mode'].value='smc';nodes['chart-mode'].handlers.input();
  vm.runInContext('renderSettings(fixture)',ctx);
  assert.equal(nodes['chart-mode'].value,'smc');
  nodes['acknowledge-halt'].checked=false;
  await nodes['risk-form'].handlers.submit({preventDefault(){}});
  assert.equal(requests.at(-1).body.chart_mode,'smc');
  state.chart_test.mode='smc';
  state.paused=false;vm.runInContext('renderSettings(fixture)',ctx);
  assert.equal(nodes['chart-mode'].disabled,true);
  state.paused=true;
  console.log('Chart research UI passed: per-mode results, shadow display, selection payload and edit lock.');
  console.log('Control feedback UI passed: exact server refusal, transport failure, and success reset.');

})().catch(e=>{console.error(e);process.exitCode=1;});
