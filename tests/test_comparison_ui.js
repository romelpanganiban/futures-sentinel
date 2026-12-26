// Dependency-free dashboard event and rendering harness.
const fs=require('node:fs'), vm=require('node:vm'), assert=require('node:assert/strict');
const html=fs.readFileSync(require('node:path').join(__dirname,'../static/compare.html'),'utf8');
class Node{
  constructor(tag){this.tagName=tag;this.children=[];this.style={};this.handlers={};this.textContent='';this.disabled=false;}
  append(...items){this.children.push(...items);}
  replaceChildren(...items){this.children=[...items];this.textContent='';}
  addEventListener(event,cb){this.handlers[event]=cb;}
  setAttribute(name,value){this[name]=value;}
  querySelectorAll(tag){return this.children.flatMap(c=>[...(c.tagName===tag?[c]:[]),...c.querySelectorAll(tag)]);}
  getBoundingClientRect(){return {width:0,height:0};}
}
const nodes={};for(const m of html.matchAll(/<([\w-]+)[^>]*\bid="([^"]+)"/g))nodes[m[2]]=new Node(m[1]);
const doc={getElementById:id=>{assert.ok(nodes[id],id);return nodes[id];},createElement:tag=>new Node(tag)};
const calls=[];
const base={starting_balance:100,trade_count:1,wins:0,losses:1,breakeven:0,win_rate:0,
  equity:99,net_pnl:-1,realized_pnl:-1,fees:.1,avg_trade:-1,max_drawdown:1,profit_factor:0,
  paused:false,halted:false,position:null,pending:null,quote_fresh:true,resume_blocker:null,events:[],trades:[],equity_curve:[]};
const state={comparison_id:'week1',experiment:{started_at:1000,ends_at:605800,stopped_at:null,completed_at:null},now:1000,data_error:null,
  wallets:[{...base,id:'baseline',name:'RSI / EMA baseline'},
    {...base,id:'smc',name:'Baseline + FVG / SMC',equity:102,net_pnl:2,realized_pnl:2,wins:1,losses:0,win_rate:100}],
  scan:{eligible:10,warmed:5,current:4,quote_checks:6,chart_counts:{baseline_long:4,smc_long:1}},
  rules:{starting_balance:100,equity_floor:80,reward_risk:2,leverage:2,risk_fraction:.01,daily_loss_fraction:.03,margin_fraction:.35,fee:.0008,max_positions:1}};
const ctx=vm.createContext({document:doc,window:{addEventListener(){}},setInterval(){},console,fixture:state,Date,Math,location:{href:''},confirm:()=>true,
  fetch:async(url,options)=>{if(url==='/api/status')return {ok:true,json:async()=>state};calls.push([url,options]);return {ok:true};}});
const script=html.split('<script>')[1].split('</script>')[0].replace('refresh();setInterval','setInterval');
vm.runInContext(script,ctx);
function allText(n){return [n.textContent,...n.children.map(allText)].join(' ');}
(async()=>{
  vm.runInContext('render(fixture)',ctx);
  assert.equal(nodes.wallets.children.length,2);
  assert.match(allText(nodes.wallets.children[0]),/0\.0%/);
  assert.match(allText(nodes.wallets.children[1]),/100\.0%/);
  assert.equal(nodes.resume.disabled,true);
  assert.equal(nodes.pause.disabled,false);
  assert.equal(nodes['run-state'].textContent,'In progress');
  await vm.runInContext("control('pause')",ctx);
  assert.equal(calls.at(-1)[0],'/api/control/pause');
  assert.equal(calls.at(-1)[1].headers['X-Paper-Account'],'week1');
  state.wallets.forEach(w=>w.paused=true);
  vm.runInContext('render(fixture)',ctx);
  assert.equal(nodes.resume.disabled,false);
  state.recovery={pending:true};state.data_error='Temporary network fault';
  vm.runInContext('render(fixture)',ctx);
  assert.equal(nodes['run-state'].textContent,'Reconnecting automatically');
  assert.match(nodes['feed-status'].textContent,/Auto-reconnecting/);
  assert.equal(nodes.pause.disabled,false);
  assert.equal(nodes.resume.disabled,true);
  state.recovery={pending:false};state.data_error=null;
  vm.runInContext('render(fixture)',ctx);
  await vm.runInContext("control('resume')",ctx);
  assert.equal(calls.at(-1)[0],'/api/control/resume');
  ctx.confirm=()=>false;
  const count=calls.length;
  await vm.runInContext("control('finish')",ctx);
  assert.equal(calls.length,count);
  ctx.confirm=()=>true;
  await vm.runInContext("control('finish')",ctx);
  assert.equal(calls.at(-1)[0],'/api/control/finish');
  state.experiment.stopped_at=1001;state.experiment.completed_at=1002;
  vm.runInContext('render(fixture)',ctx);
  assert.equal(nodes['run-state'].textContent,'Completed');
  assert.equal(nodes.resume.disabled,true);
  assert.equal(nodes.finish.disabled,true);
  state.wallets[0].trade_count=0;state.wallets[0].win_rate=null;state.wallets[0].wins=0;state.wallets[0].losses=0;
  vm.runInContext('render(fixture)',ctx);
  assert.match(allText(nodes.wallets.children[0]),/Closed-trade win rate —/);
  const w=state.wallets[0];
  w.trade_count=1;w.breakdown={directions:[{label:'LONG',trades:1,wins:1,losses:0,breakeven:0,win_rate:100,net_pnl:2}],markets:[],market_count:0,
    conditions:[{label:'FVG nearby',result:'Unknown',trades:1,wins:1,losses:0,breakeven:0,win_rate:100,net_pnl:2}],recorded_plans:0};
  state.experiment.smc_variant='enhanced';state.wallets[1].checks=14;state.alerts={enabled:true,sent:4,queued:1};
  vm.runInContext('render(fixture)',ctx);
  assert.match(allText(nodes.wallets.children[0]),/Win-rate breakdown/);
  assert.match(allText(nodes.wallets.children[0]),/FVG nearby Unknown/);
  assert.match(allText(nodes.wallets.children[1]),/14 checks/);
  assert.match(allText(nodes['telegram-facts']),/Enabled/);
  assert.match(nodes['variant-note'].textContent,/Enhanced B requires/);
  ctx.chartFixture={symbol:'STRK_USDT',archived:true,signal_time:1000,outcome:1,candles:[{time:100,open:1,high:1.1,low:.9,close:1.05}],chart:{gaps:{long:{lower:.9,upper:1,formed:900,near:true}}},extra:{},positions:[],enhanced_signal:'Archived plan'};
  // Exercise the candle and zone plotting code with a deterministic canvas.
  const labels=[],rects=[];const canvas=nodes['market-chart'];canvas.getBoundingClientRect=()=>({width:500,height:300});
  const drawing={fillText:(x)=>labels.push(String(x)),measureText:x=>({width:String(x).length*5}),
    fillRect(...args){rects.push({alpha:this.globalAlpha,color:this.fillStyle,args});}};
  for(const k of ['scale','beginPath','moveTo','lineTo','stroke','strokeRect','setLineDash','arc','fill'])drawing[k]=()=>{};
  canvas.getContext=()=>drawing;
  vm.runInContext('renderMarketChart(chartFixture)',ctx);
  assert.match(nodes['market-chart-status'].textContent,/Saved entry snapshot/);
  assert.match(allText(nodes['overlay-list']),/LONG 15m FVG/);
  assert.ok(labels.some(v=>v.includes('FVG')));
  assert.equal(nodes['chart-timeframe'].disabled,true);
  assert.equal(nodes['chart-timeframe'].value,'900');
  assert.match(nodes['market-chart-heading'].textContent,/15m/);
  assert.ok(rects.some(r=>r.alpha<.2));
  assert.ok(rects.some(r=>r.alpha===1));
  state.wallets.push({...base,id:'hybrid',name:'Hybrid RSI / EMA + SMC',checks:15});
  state.experiment.smc_variant='three-way';state.wallets[1].name='Standalone SMC / FVG';state.wallets[1].checks=6;
  state.scan.standalone_signals=5;state.scan.hybrid_signals=2;
  vm.runInContext('render(fixture)',ctx);
  assert.equal(nodes.wallets.children.length,3);
  assert.match(allText(nodes.wallets.children[2]),/C · 15 checks/);
  assert.match(allText(nodes['equity-legend']),/C · Hybrid/);
  assert.match(allText(nodes['scan-stats']),/C hybrid signals this session 2/);
  assert.match(nodes['variant-note'].textContent,/C also requires/);
  state.wallets.push({...base,id:'flex_smc',name:'Flexible SMC / 5m FVG',checks:4,supporting_checks:2},
    {...base,id:'flex_hybrid',name:'Flexible Hybrid / 5m FVG',checks:13,supporting_checks:2});
  state.experiment.smc_variant='flexible-v1';state.scan.flex_smc_signals=8;state.scan.flex_hybrid_signals=3;
  vm.runInContext('render(fixture)',ctx);
  assert.equal(nodes.wallets.children.length,5);
  assert.match(allText(nodes.wallets.children[3]),/D · 4 checks \+ 2 optional/);
  assert.match(allText(nodes.wallets.children[4]),/E · 13 checks \+ 2 optional/);
  assert.match(allText(nodes['scan-stats']),/D flexible SMC signals 8/);
  assert.match(allText(nodes['scan-stats']),/E flexible hybrid signals 3/);
  ctx.chartFixture={...ctx.chartFixture,bar_seconds:300,candles:[100,400,700,1000].map(time=>({time,open:1,high:1.1,low:.9,close:1.05})),
    flexible:{signal:'LONG',gaps:{long:{lower:.9,upper:1,formed:100,near:true}},
    checks:[{name:'5m FVG retest',long:true,short:false}],supporting:[{name:'5m liquidity sweep',long:false,short:false}]}};
  vm.runInContext('renderMarketChart(chartFixture)',ctx);
  assert.match(allText(nodes['overlay-list']),/LONG 5m FVG retest/);
  assert.match(nodes['market-chart-heading'].textContent,/5m/);
  assert.match(allText(nodes['market-chart-facts']),/5m liquidity sweep \(optional\)/);
  state.wallets.push({...base,id:'amd',name:'AMD',checks:8},{...base,id:'ict',name:'ICT',checks:7,supporting_checks:1});
  state.experiment.smc_variant='amd-ict-v1';state.scan.research_signals={amd:2,ict:3};
  vm.runInContext('render(fixture)',ctx);
  assert.equal(nodes.wallets.children.length,7);
  assert.match(allText(nodes.wallets.children[5]),/F · 8 checks/);
  assert.match(allText(nodes.wallets.children[6]),/G · 7 checks \+ 1 optional/);
  assert.match(allText(nodes['scan-stats']),/D flexible SMC signals 8/);
  assert.match(allText(nodes['scan-stats']),/F AMD signals 2/);
  assert.match(allText(nodes['scan-stats']),/G ICT signals 3/);
  ctx.chartFixture={...ctx.chartFixture,amd_distribution:{long:{lower:.8,upper:1.1,formed:500,end:1300}},amd_ict:{amd:{signal:'LONG',setups:{long:{
    phase:'Entry zone confirmed',accumulation:{low:.85,high:.95,start:100,end:200},
    sweep:{level:.85,extreme:.8,time:200},displacement:{time:500,close:1.1,level:.97},
    gap:{lower:.95,upper:1,formed:600,near:true},entry_band:{lower:1,upper:1.02},
    dealing_range:{low:.8,high:1.3,equilibrium:1.05,retracement:.6},premium_discount:true
  }},checks:[{name:'AMD range sweep',long:true,short:false}]}}};
  vm.runInContext('renderMarketChart(chartFixture)',ctx);
  assert.match(allText(nodes['overlay-list']),/F LONG entry FVG/);
  assert.match(allText(nodes['overlay-list']),/F LONG equilibrium/);
  assert.ok(labels.some(v=>v.includes('FVG')));
  for(const name of ['Accumulation','Manipulation','Distribution','equilibrium','SSL sweep'])assert.ok(labels.some(v=>v.includes(name)),name);
  // Overlapping zones remain transparent; candle bodies are the last
  // fully opaque below the separate annotation labels.
  rects.length=0;vm.runInContext('drawMarket(chartFixture)',ctx);
  assert.ok(rects.filter(r=>r.alpha<.2).length>=3);
  assert.equal(rects.filter(r=>r.alpha===1).length,4);
  const layout=canvas.chartLabelLayout;
  assert.ok(layout.length>=7);
  for(let i=0;i<layout.length;i++)for(let j=i+1;j<layout.length;j++){const a=layout[i],b=layout[j];assert.ok(a.x+a.w<=b.x||b.x+b.w<=a.x||a.y+a.h<=b.y||b.y+b.h<=a.y,'labels must not overlap');}
  const key=nodes['overlay-list'],amdGap=key.children.find(n=>allText(n).includes('F LONG entry FVG'));
  assert.ok(amdGap);
  rects.length=0;amdGap.handlers.click();
  assert.equal(amdGap['aria-pressed'],'true');
  assert.equal(key.children.find(n=>allText(n).includes('F LONG entry FVG')),amdGap);
  assert.equal(nodes['clear-overlay'].hidden,false);
  assert.equal(rects.filter(r=>r.alpha<=.2).length,1);
  vm.runInContext('renderMarketChart(chartFixture)',ctx);
  assert.equal(amdGap['aria-pressed'],'true');
  amdGap.handlers.click();
  assert.equal(amdGap['aria-pressed'],'false');
  assert.equal(nodes['clear-overlay'].hidden,true);
  nodes['chart-layer'].value='amd';nodes['chart-layer'].handlers.change();
  assert.ok(key.children.every(n=>allText(n).includes('F LONG')));
  nodes['chart-layer'].value='none';rects.length=0;nodes['chart-layer'].handlers.change();
  assert.equal(key.children.length,0);
  assert.equal(rects.length,4);
  assert.ok(rects.every(r=>r.alpha===1));
  nodes['chart-layer'].value='all';nodes['chart-layer'].handlers.change();
  assert.ok(key.children.length>=3);
  assert.match(allText(nodes['market-chart-facts']),/F LONG phase Entry zone confirmed/);
  assert.match(allText(nodes['market-chart-facts']),/F LONG retest fill band/);
  assert.match(allText(nodes['market-chart-facts']),/F LONG entry half Discount/);
  // A phone-sized chart must still show every selected annotation without overlap.
  canvas.getBoundingClientRect=()=>({width:334,height:320});
  labels.length=0;vm.runInContext('drawMarket(chartFixture)',ctx);
  assert.ok(labels.some(v=>v.includes('Distribution')));
  const mobile=canvas.chartLabelLayout;assert.equal(mobile.length,layout.length);
  for(let i=0;i<mobile.length;i++)for(let j=i+1;j<mobile.length;j++){const a=mobile[i],b=mobile[j];assert.ok(a.x+a.w<=b.x||b.x+b.w<=a.x||a.y+a.h<=b.y||b.y+b.h<=a.y,'mobile label collision');}
  // Select actual completed candle periods; display-only GET, independent of overlays.
  nodes['chart-market'].value='ZEC_USDT';
  ctx.fetch=async(url,options)=>{calls.push([url,options]);return {ok:true,json:async()=>({...ctx.chartFixture,symbol:'ZEC_USDT',archived:false,bar_seconds:3600})};};
  vm.runInContext('liveChart()',ctx);await new Promise(r=>setImmediate(r));
  nodes['chart-timeframe'].value='3600';nodes['chart-timeframe'].handlers.change();
  await new Promise(r=>setImmediate(r));
  assert.match(calls.at(-1)[0],/symbol=ZEC_USDT&timeframe=3600$/);
  assert.match(nodes['market-chart-heading'].textContent,/1h/);
  assert.match(nodes['market-chart-status'].textContent,/completed 1h bars/);
  assert.equal(nodes['chart-timeframe'].disabled,false);
  vm.runInContext("drawMarket(marketChart)",ctx);
  assert.equal(nodes['chart-timeframe'].value,'3600');
  state.read_only=true;state.experiment.stopped_at=null;state.experiment.completed_at=null;
  state.wallets.forEach(w=>w.paused=false);
  vm.runInContext('render(fixture)',ctx);
  assert.equal(nodes['remote-note'].hidden,false);
  assert.match(nodes['remote-note'].textContent,/Read-only phone view/);
  assert.equal(nodes['run-controls'].hidden,true);
  for(const id of ['resume','pause','finish'])assert.equal(nodes[id].disabled,true);
  const remoteCalls=calls.length;
  await vm.runInContext("control('pause')",ctx);
  assert.equal(calls.length,remoteCalls);
  delete state.read_only;
  vm.runInContext('render(fixture)',ctx);
  assert.equal(nodes['remote-note'].hidden,true);
  assert.equal(nodes['run-controls'].hidden,false);
  assert.equal(nodes.pause.disabled,false);
  console.log('Comparison UI harness passed: independent win rates, zero-trade placeholder, pause/resume requests, finish confirmation and final lock.');
})().catch(e=>{console.error(e);process.exitCode=1;});
