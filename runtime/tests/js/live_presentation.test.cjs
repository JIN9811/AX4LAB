const {test} = require('node:test');
const assert = require('node:assert/strict');
const setup = require('../../web/static/experimental_setup.js');
const load = () => require('../../web/static/live_presentation.js');
const fs = require('node:fs');
const vm = require('node:vm');
test('saved motion never shows policy target controls or starts a rollout viewer',()=>{
  const p=load(),a=layout();
  a.facts['motion.policy']=false;
  a.owners.push({id:'manipulation',live_version:1,slots:[]});
  p.sync(session(a),a);
  const window={AX4LABLivePresentation:p};
  vm.runInNewContext(fs.readFileSync(require.resolve('../../agents/manipulation/frontend/live_report.js'),'utf8'),{window});
  const renderer=window.AX4LABManipulationUI.createFrontend({renderDashboardCard:(title,body)=>title+body,escapeHtml:String});
  const html=renderer.renderDashboard({});
  assert.match(html,/Interlocks/);
  assert.doesNotMatch(html,/policy target|data-atr-robot-pose/i);
  p.sync(null,null);
});
test('Vision overlay and pre-step cannot borrow ambiguous entry evidence',()=>{
  const p=load(),a=layout();
  const entry={node_id:'entry',role:'stage_dispatch'};
  const overlay={node_id:'verify',role:'overlay'};
  const pre={node_id:'entry',role:'pre_execution',step_id:'ensure'};
  a.owners.push({id:'vision',live_version:1,bindings:[entry,overlay,pre]});
  assert.deepEqual(p.bindingFor(a,'vision','verification_1'),overlay);
  assert.deepEqual(p.bindingFor(a,'vision','active_cam'),entry);
  assert.deepEqual(p.bindingFor(a,'vision','active_cam',{step_id:'ensure'}),pre);
  a.owners[1].bindings.push({...overlay,node_id:'second'});
  assert.equal(p.bindingFor(a,'vision','verification_2'),null);
});
test('the Vision selector rejects an overlay from the wrong step or specimen',()=>{
  const p=load(),a=layout(),s=session(a);
  const entry={node_id:'entry',role:'stage_dispatch'};
  const overlay={node_id:'verify',role:'overlay'};
  a.owners.push({id:'vision',live_version:1,bindings:[entry,overlay]});
  const record={node_id:'entry',specimen_id:'s'};
  assert.equal(p.evidenceMatches(a,s,'vision','verification_1',record),false);
  assert.equal(p.evidenceMatches(a,s,'vision','verification_1',{node_id:'verify',specimen_id:'s'}),true);
  assert.equal(p.evidenceMatches(a,s,'vision','verification_1',{node_id:'verify',specimen_id:'other'}),false);
  assert.equal(p.evidenceMatches(a,s,'vision','verification_2',{checkpoint:'verification_1'}),false);
});
test('explicit owner and role cannot be reassigned to an entry or overlay checkpoint',()=>{
  const p=load(),a=layout(),s=session(a);
  const binding=role=>({owner:'vision_agent',node_id:'shared',role});
  const bindings=[binding('stage_dispatch'),binding('overlay'),{...binding('pre_execution'),step_id:'ensure'}];
  a.owners.push({id:'vision',live_version:1,bindings});
  for(const checkpoint of ['active_cam','verification_1']) {
    const accepts=record=>p.evidenceMatches(a,s,'vision',checkpoint,record);
    assert.equal(accepts({role:'pre_execution'}),false);
    assert.equal(accepts({owner:'another_agent'}),false);
    assert.equal(accepts({owner:'vision_agent'}),true);
    assert.equal(accepts({node_id:'shared'}),false);
    assert.equal(accepts({owner:'another_agent',node_id:'shared',role:'overlay'}),false);
  }
});
test('host drops late printer results and never opens a hidden or virtual monitor',async()=>{
  const p=load(),a=layout(),s=session(a);
  const code=fs.readFileSync(require.resolve('../../web/static/planning.js'),'utf8');
  let calls=0,applied=0;
  const ctx={window:{AX4LABLivePresentation:p},liveLastSession:s,liveSelectedAgent:'specimen',
    liveCurrentView:'report',liveReportPage:'agent',document:{hidden:false},
    livePrinterMonitorInFlight:null,livePrinterMonitorLastRefresh:0,liveCurrentRunId:()=> 'A',
    liveScopeKey:()=>String(s.state.loop_count),applyLivePrinterMonitorStatus:()=>{applied++},
    renderLiveRuntime(){},fetchJsonOrThrowWithTimeout:async()=>{calls++;return {ok:true}}};
  vm.runInNewContext(code.slice(code.indexOf('async function refreshLivePrinterMonitorStatus('),
    code.indexOf('async function refreshLivePrinterVideoStatus(')),ctx);
  a.facts['printer.physical']=false;
  p.sync(s,a);
  const refresh=()=>ctx.refreshLivePrinterMonitorStatus(s,{force:true});
  await refresh();
  assert.equal(calls,0);
  a.facts['printer.physical']=true;
  ctx.liveCurrentView='graph';
  await refresh();
  assert.equal(calls,0);
  ctx.liveCurrentView='report';
  const pending=refresh(); s.state.loop_count++;
  await pending;
  assert.equal(applied,0);
  await refresh();
  assert.equal(applied,1);
  p.sync(null,null);
});
test('the installed DSN report uses catalog candidates instead of fabricating Gyroid axes',()=>{
  const p=load(),a=layout();
  p.sync(session(a),a);
  const window={AX4LABLivePresentation:p};
  vm.runInNewContext(fs.readFileSync(require.resolve('../../agents/design/frontend/live_report.js'),'utf8'),{window});
  const r=window.AX4LABDesignUI.createLiveReportRenderer(new Proxy({}, {get:()=>String}));
  const points=[{candidate_id:'test',parameters:{spoke_count:15}}];
  const html=r.renderDesignSpace({},points[0],[],{state:{run_id:'A'}});
  assert.doesNotMatch(r.renderHandoffCard({},points[0],{},{},[]),/>Ready</);
  assert.match(html,/spoke count \(count\)/);
  assert.ok(html.includes('>15<'));
  assert.doesNotMatch(r.renderExpectedPerformance({}, {},points[0],points),/Cell size \(mm\)/);
  p.sync(null,null);
});
const layout = () => ({schema:'live.presentation.v1', source:'run', run_id:'A', session_id:'p',
  graph_id:'g', layout_digest:'a'.repeat(64),
  owners:[{id:'specimen',live_version:1,slots:[{id:'print_monitor',span:4,
    when:{fact:'printer.physical', equals:true},subscriptions:['printer.monitor']}],
    attention:[{checkpoint:'print_started',view:'printer_video'}]}],
  fields:[{key:'spoke_count',role:'variable',unit:'count',bounds:[4,20]}],
  coordinates:[{key:'spoke_count',unit:'count',bounds:[4,20]}], facts:{'printer.physical':true}});
function session(value, available=true) {
  return {planning_session_id:'p',state:{run_id:'A',loop_count:3,current_experiment_spec:{specimen_id:'s'},
    run_metadata:{live_presentation_id:value.layout_digest,live_presentation_facts:{'printer.available':available}}}};
}
test('mixed Setup keeps unknown fields, catalog domain and edit owner without changing drafts',()=>{
  const source={topic_key:'conversation.input.goal',block_id:'g',draft_values:{goal:'g',other:'keep'}};
  const catalog={topic_key:'bo.parameter_space',block_id:'p',draft_values:{'bo.parameter_space':{
    schema:'ax4lab.catalog_domain.v1',parameter:'spoke_count',unit:'count',bounds:[4,20],fixed_parameters:{diameter:60}}}};
  const goal={topic_key:'conversation.input.goal',block_id:'goal',draft_values:{goal:'new'}};
  const snapshot={blocks:[source,catalog,goal],current_run_values:{goal:'old'}};
  const before=JSON.stringify(snapshot);
  const blocks=setup.groupedBlocks(snapshot);
  assert.ok(blocks.some(b=>b.draft_values.other==='keep'));
  const range=blocks.find(b=>b.draft_values['bo.parameter_space']);
  assert.equal(range.draft_values['bo.parameter_space'].fixed_parameters.diameter,60);
  assert.equal(blocks.find(b=>b.grouped && b.draft_values.goal).current_run_values.goal,'old');
  assert.equal(JSON.stringify(snapshot),before);
});
test('one variable uses ordered same-run observations and actual units; no invented zero',()=>{
  const p=load(), a=layout();
  const obs=[{run_id:'A',parameters:{spoke_count:12},objective_score:3},
    {run_id:'B',parameters:{spoke_count:1}}, {parameters:{spoke_count:6}}, {parameters:{spoke_count:null}}];
  assert.deepEqual(p.rows(a,obs).map(x=>x.values),[[6],[12]]);
  const out=p.series(a,obs);
  assert.ok(out.includes('count') && !out.includes('(mm)') && !out.includes('>0<'));
  assert.ok(out.indexOf('>6<')<out.indexOf('>12<'));
  assert.equal(p.nativePlot(a,{}),false);
});
test('a posterior is not evidence for unrelated coordinates or another run',()=>{
  const p=load(), a=layout();
  a.coordinates=[{key:'a'},{key:'b'}];
  const viz={gp_surface:{x_parameter:'a',y_parameter:'b'},run_id:'A'};
  assert.equal(p.nativePlot(a,viz),true);
  assert.equal(p.nativePlot(a,{...viz,run_id:'B'}),false);
  assert.equal(p.nativePlot(a,{gp_surface:{x_parameter:'a',y_parameter:'c'}}),false);
  a.coordinates.push({key:'c'});
  assert.equal(p.nativePlot(a,viz),false);
  assert.ok(p.series(a,[{parameters:{a:1,b:2,c:'<bad>'}}]).includes('&lt;bad&gt;'));
});
test('old layout cannot bind after a session, run, graph or digest change',()=>{
  const p=load(), a=layout(), s=session(a);
  assert.ok(p.matches(a,s));
  for(const x of [{session_id:'x'}, {run_id:'x'}, {layout_digest:'x'}]) assert.ok(!p.matches({...a,...x},s));
  assert.ok(!p.matches(a,session({...a,layout_digest:'y'})));
  s.state.run_metadata.runtime_graph={graph_id:'z'};
  assert.ok(!p.matches(a,s));
});
test('subscriptions require visible, eligible and available; omit frozen false, reserve unknown',()=>{
  const a=layout(), p=load(), s=session(a);
  const demand=()=>p.demand(a,s,'specimen','printer.monitor',true);
  assert.ok(demand());
  assert.ok(!p.demand(a,s,'specimen','printer.monitor',false));
  for(const available of [false,true,null]) {
    s.state.run_metadata.live_presentation_facts['printer.available']=available;
    assert.equal(demand(),available===true);
  }
  s.state.run_metadata.live_presentation_facts['printer.available']=true;
  a.facts['printer.physical']=null;
  assert.equal(p.slot(a,s,'specimen','print_monitor').status,'waiting');
  assert.ok(!demand());
  a.owners[0].slots=[];
  assert.equal(p.slot(a,s,'specimen','print_monitor').status,'omitted');
  assert.ok(!demand());
  assert.equal(p.slot(a,s,'legacy','card'),null);
});
test('late scoped evidence resolves a pending fact, but never overrides a frozen exclusion',()=>{
  const p=load(),a=layout(),s=session(a);
  a.facts['printer.physical']=null;
  s.state.run_metadata.live_presentation_facts['printer.physical']=true;
  assert.ok(p.demand(a,s,'specimen','printer.monitor',true));
  a.facts['printer.physical']=false;
  assert.ok(!p.demand(a,s,'specimen','printer.monitor',true));
});
test('attention and evidence are scoped by binding, specimen and cycle',()=>{
  const p=load(),a=layout(),s=session(a);
  const earlier={...s,state:{...s.state,loop_count:2}};
  const entry={owner:'vision_agent',node_id:'inspect',role:'stage_dispatch'};
  const verify={owner:'vision_agent',node_id:'inspect',role:'pre_execution',step_id:'place'};
  const key=(binding,x=s)=>p.evidenceKey(x,binding,'verification_1','photo');
  assert.notEqual(key(entry),key(verify));
  assert.notEqual(key(entry),key(entry,earlier));
  assert.equal(p.attention(a,'specimen','print_started'),'printer_video');
  assert.equal(p.attention(a,'specimen','handoff'),null);
  assert.equal(p.attention(a,'legacy','handoff'),undefined);
});
test('selected, platform, executing and pending owners cannot be folded',()=>{
  const p=load(), a=layout();
  for(const key of ['selected','running','alert','pending']) assert.ok(p.visible(a,'external',{[key]:true}));
  assert.ok(p.visible(a,'guardian',{}));
  assert.ok(!p.visible(a,'external',{}));
});

function host(functions, overrides={}) {
  const source=fs.readFileSync('web/static/planning.js','utf8').split('\n');
  const ctx=vm.createContext({window:{AX4LABLivePresentation:load()},document:{hidden:false},
    liveCurrentView:'report',liveReportPage:'agent',liveSelectedAgent:'manipulation',
    liveSelectedReportSectionTitle:'',escapeHtml:String,dashboardSectionClass:()=>'',reportSectionKey:String,
    ...overrides});
  for(const name of functions) {
    const start=source.findIndex(l=>l.startsWith('function '+name+'(')||l.startsWith('async function '+name+'('));
    assert.notEqual(start,-1,name);
    vm.runInContext(source.slice(start,source.indexOf('}',start)+1).join('\n'),ctx);
  }
  return ctx;
}
test('Play in B cannot join a pending A video request; A completion cannot release B',async()=>{
  const replies=[],applied=[];
  let scope='A';
  const c=host(['startSpecimenVideoPlayback','stopSpecimenVideoPlayback','suspendLiveReportTelemetry',
    'refreshLivePrinterVideoStatus'],{
    window:{},liveLastSession:{},liveScopeKey:()=>scope,livePrinterVideoStatusInFlight:null,
    liveSpecimenVideoStartSeq:0,liveSpecimenVideoPlaying:false,liveSpecimenVideoStartedAt:0,
    liveReportPanel:null,liveUtmRuntimeRefreshSeq:0,invalidateLiveCenterRender(){},setChatStatus(){},
    renderLiveRuntime(){},refreshLivePrinterMonitorStatus:async()=>({ok:true}),
    fetchJsonOrThrowWithTimeout:()=>new Promise(resolve=>replies.push(resolve)),
    applyPrinterVideoStatusResult:data=>applied.push(data.camera)});
  const a=c.startSpecimenVideoPlayback();
  scope='B';c.suspendLiveReportTelemetry({scopeChanged:true});
  const b=c.startSpecimenVideoPlayback();
  assert.equal(replies.length,2);
  replies[0]({ok:true,camera:'A'});await a;
  const retry=c.startSpecimenVideoPlayback();
  assert.equal(replies.length,2);
  replies[1]({ok:true,camera:'B'});await Promise.all([b,retry]);
  assert.deepEqual(applied,['B']);
  assert.equal(c.livePrinterVideoStatusInFlight,null);
});
test('declared slot order swaps siblings only and shortcuts are allowlisted local view changes',()=>{
  const p=load(),a=layout(),s=session(a),views=[];
  a.owners.push({id:'bo',live_version:1,slots:[
    {id:'initial_design',span:6,actions:['open_artifacts','open_timeline','constructor','post /bad']},
    {id:'posterior',span:6}]});
  p.sync(s,a);
  const c=host(['renderDashboardCard','orderLiveReportSlots','openLiveSlotView'],{
    liveSelectedAgent:'bo',liveLastSession:s,setLiveView:view=>views.push(view)});
  const html=c.renderDashboardCard('LHS','evidence',{liveSlot:'initial_design',action:'history'});
  assert.match(html,/history/);
  assert.match(html,/data-live-slot-view="artifacts"/);
  assert.match(html,/data-live-slot-view="timeline"/);
  assert.doesNotMatch(html,/constructor|post \/bad/);
  const group=()=>({childNodes:[],replaceChildren(...items){this.childNodes=items}});
  const main=group(),other=group();
  const card=(parentElement,liveSlot)=>({parentElement,dataset:{liveSlot}});
  const one=card(main,'posterior'),two=card(main,'initial_design'),three=card(other,'posterior');
  const unrelated={};main.childNodes=[one,unrelated,two];other.childNodes=[three];
  c.orderLiveReportSlots({querySelectorAll:()=>[one,two,three]});
  assert.deepEqual(main.childNodes,[two,unrelated,one]);
  assert.deepEqual(other.childNodes,[three]);
  for(const view of ['timeline','artifacts','restart']) c.openLiveSlotView(view);
  assert.deepEqual(views,['timeline','artifacts']);
  p.sync(null,null);
});
test('no telemetry mounts before verification, hidden or replay; preserve legacy, evidence and Vision controls',()=>{
  const p=load(), a=layout(), s=session(a), facts=s.state.run_metadata.live_presentation_facts;
  a.owners.push({id:'manipulation',live_version:1,slots:[{id:'tracking',subscriptions:['robot.telemetry']}]},
    {id:'vision',live_version:1,slots:[{id:'observation',subscriptions:['vision.camera']}]});
  const c=host(['renderDashboardCard'],{liveLastSession:s});
  const html=()=>c.renderDashboardCard('Tracking','<div data-atr-policy-tracking></div>',
    {liveSlot:'tracking',data:{'live-preserve':'manipulation-policy'}});
  const mount=/data-atr-policy-tracking|data-live-preserve/;
  p.sync(s,null);
  assert.doesNotMatch(html(),mount);
  delete c.window.AX4LABLivePresentation;
  assert.doesNotMatch(html(),mount);
  c.window.AX4LABLivePresentation=p;
  p.sync(s,a);
  assert.doesNotMatch(html(),mount);
  facts['motion.available']=true;
  assert.match(html(),mount);
  c.document.hidden=true;
  assert.doesNotMatch(html(),mount);
  c.document.hidden=false;
  c.window.AX4LABReplay=true;
  p.sync(s,{...a,source:'recorded'});
  assert.doesNotMatch(html(),mount);
  c.liveSelectedAgent='vision';
  const vision=()=>c.renderDashboardCard('Observation','archived frame',{liveSlot:'observation',action:'LOAD / UNLOAD'});
  assert.match(vision(),/archived frame/);
  c.window.AX4LABReplay=false;
  p.sync(s,a);
  assert.match(vision(),/LOAD \/ UNLOAD/);
  assert.doesNotMatch(vision(),/archived frame/);
  a.owners.at(-1).slots=[];
  assert.match(vision(),/LOAD \/ UNLOAD/);
  c.liveSelectedAgent='manipulation';
  delete s.state.run_metadata.live_presentation_id;
  p.sync(s,null);
  assert.match(html(),mount);
  p.sync(null,null);
});
test('leaving report tears down preserved mounts and streams; returning renders again',()=>{
  const removed=[];
  const c=host(['setLiveView','suspendLiveReportTelemetry','handleLiveReportVisibility'],{
    LIVE_VIEW_IDS:new Set(['report','backend']),liveViewTabs:[],liveLastSession:{},liveUtmRuntimeRefreshSeq:0,
    liveReportPanel:{querySelectorAll:selector=>selector.includes('img')?
      [{removeAttribute:name=>removed.push(name)}]:[{remove:()=>removed.push('mount')}]},
    stopSpecimenVideoPlayback:()=>removed.push('stop'),invalidateLiveCenterRender:view=>removed.push('invalidate:'+view),
    renderLiveReportToolbar(){},applyLiveAgentLayoutMode(){},renderLiveChatContextStrip(){},persistLiveUiState(){},
    renderActiveLiveCenterPanel:()=>removed.push(c.liveCurrentView)});
  c.document.querySelectorAll=()=>[];
  c.window.ATRRobotTelemetryCards={hydrate:()=>removed.push('hydrate')};
  c.setLiveView('backend');
  for(const key of ['mount','src','stop','invalidate:report','hydrate']) assert.ok(removed.includes(key),key);
  c.setLiveView('report');
  removed.length=0;
  c.document.hidden=true;c.handleLiveReportVisibility();
  assert.ok(removed.includes('mount'));
  c.document.hidden=false;c.handleLiveReportVisibility();
  assert.equal(removed.at(-1),'report');
  c.liveUtmRuntimeFrame={data_url:'old'};
  c.livePrinterVideoOverride={cameraPanel:{stream_url:'old'}};
  c.suspendLiveReportTelemetry({scopeChanged:true});
  assert.equal(c.liveUtmRuntimeFrame,null);
  assert.equal(c.livePrinterVideoOverride,null);
});
test('v1 attention requires matching current specimen and digest even with a fresh attention ID',()=>{
  const p=load(),a=layout(),s=session(a);
  p.sync(s,a);
  const c=host(['selectAgentOnAttentionRequest'],{liveLastSession:s,liveCurrentRunId:()=>s.state.run_id,
    liveAttentionSeen:new Set(),applyPendingAgentAttention(){},refreshPlanningState:async()=>{}});
  const send=scope=>c.selectAgentOnAttentionRequest({type:'agent.attention_requested',run_id:'A',payload:{
    agent_id:'specimen',attention_id:'new',view_action:'printer_video',presentation_only:true,loop_index:3,
    checkpoint:'print_started',...scope}});
  const scope={specimen_id:'s',layout_digest:a.layout_digest};
  send({layout_digest:a.layout_digest});send({specimen_id:'s'});send({...scope,specimen_id:'old'});
  send({...scope,layout_digest:'x'});p.sync(s,null);send(scope);
  assert.equal(c.liveAttentionSeen.size,0);
  p.sync(s,a);send(scope);
  assert.equal(c.liveAttentionSeen.size,1);
  p.sync(null,null);
});

function review() {
  const source=fs.readFileSync('web/static/run_review.js','utf8');
  const select={value:'A'}, sync={}, calls=[], rendered=[];
  const nodes={'replay-run-select':{value:'run'},'replay-point-select':select,'live-sync-chip':sync};
  const ctx=vm.createContext({generation:0,layoutKey:'',point:null,legacyManifest:{},manifest:{},
    emptyState:{run_id:''},session:{},runArtifacts:[],artifactError:'',resolveArtifact:()=>'',rewrite:v=>v,
    document:{body:{classList:{add(){}}},getElementById:id=>nodes[id],querySelectorAll:()=>[]},
    window:{AX4LABReplayFiles:{mapper:()=>()=>''},dispatchEvent(){}},Event,
    hooks:{render:point=>rendered.push(point?.id || null),layout:async()=>{
      const id=ctx.manifest.presentation?.layout_digest[0];
      calls.push(id);
      if(id==='b') return ctx.wait;
      return {ok:true};
    }},
    api:async path=>{
      const [,kind,id]=path.split('/');
      if(kind==='layout') return {presentation:{run_id:'run',source:'recorded',layout_digest:id}};
      if(id==='missing') throw Error('404');
      if(id==='delayed') return ctx.wait;
      const digest=id==='B'?'b'.repeat(64):'a'.repeat(64);
      return {id,run_id:id==='wrong-run'?'other':'run',cycle:0,layout_digest:digest,
        state:{run_id:'run',run_metadata:{live_presentation_id:id==='wrong-digest'?'x':digest}}};
    }});
  vm.runInContext(source.slice(source.indexOf('function enforceReadOnly('),
    source.indexOf('window.AX4LABReplay=Object.freeze')),ctx);
  const go=id=>{select.value=id;return ctx.loadPoint().catch(ctx.showError);};
  return {ctx,go,calls,rendered,sync};
}
test('A to pending B to A re-applies A; only successful current reconciliation is cached',async()=>{
  const {ctx,go,calls,rendered}=review();
  let finish;
  ctx.wait=new Promise(resolve=>{finish=resolve});
  await go('A');
  const stale=go('B');
  await new Promise(resolve=>setImmediate(resolve));
  await go('A');
  finish({ok:false,superseded:true});await stale;
  await go('A');
  assert.deepEqual(calls,['a','b','a']);
  assert.equal(ctx.manifest.presentation.layout_digest,'a'.repeat(64));
  assert.equal(rendered.at(-1),'A');
  ctx.wait={ok:false};
  await go('B');
  ctx.wait={ok:true};
  await go('B');
  assert.deepEqual(calls.slice(-2),['b','b']);
});
test('bad or missing point clears previous evidence and label, even for a cached digest',async()=>{
  const {ctx,go,sync,rendered}=review();
  for(const id of ['wrong-digest','missing','wrong-run','']) {
    await go('A');await go(id);ctx.enforceReadOnly();
    assert.equal(rendered.at(-1),null,id);
    assert.equal(sync.textContent,'Not recorded',id);
    assert.equal(ctx.session.state.run_id,'');
  }
  let reject;
  ctx.wait=new Promise((_,fail)=>{reject=fail});
  const stale=go('delayed');await go('A');reject(Error('old failure'));await stale;
  assert.equal(rendered.at(-1),'A');
  assert.match(sync.textContent,/Cycle 1/);
});
test('inactive or failed installed archive renderers use labelled recorded evidence, not a generic workcell',async()=>{
  const agents=['failed','missing','installed','old'].map(id=>({id,implementation:{frontend:{}},archive_fallback:id==='old'}));
  const c=host(['refreshLiveAgentManifest','renderAgentSpecializedDashboardSections'],{
    window:{AX4LABReplay:{recordedSections:id=>id==='missing'?{temperature:22}:null}},
    liveAgentManifestRequestGeneration:0,liveLastSession:{},LIVE_AGENTS:agents,
    liveAgentManifestStatus:{ok:true},applyLiveAgentManifest:()=>true,liveAgentModuleHostServices:()=>({}),
    liveAgentById:id=>agents.find(a=>a.id===id),agentSpecificReportProfile:()=>({}),
    renderDashboardRows:rows=>rows.flat().join(' '),renderDashboardCard:(_,body,opt)=>opt.eyebrow+body,
    liveAgentModuleHost:{reconcile:async()=>({errors:[{agentId:'failed'}]}),get:id=>id==='missing'?null:{}},
    fetch:async()=>({ok:true,json:async()=>({ok:true,agents})})});
  await c.refreshLiveAgentManifest({force:true,skipRender:true,silent:true});
  for(const id of ['failed','missing','old']) {
    c.liveSelectedAgent=id;
    assert.equal(c.liveAgentById(id).archive_fallback,true,id);
    const html=c.renderAgentSpecializedDashboardSections({}, {sections:id==='missing'?{}:{temperature:22}});
    assert.match(html,/Original renderer unavailable.*temperature 22/);
  }
  assert.equal(c.liveAgentById('installed').archive_fallback,false);
});

test('Vision rechecks visibility, availability and scope before follow-up requests and before accepting replies',async()=>{
  let permitted=true,finishStatus,finishGraph,finishFrame;
  const requests=[];
  const c=host(['refreshLiveUtmRuntimeStatus','refreshLiveUtmRuntimeFrame','refreshLiveUtmRuntimeGraphSnapshot',
    'acceptUtmRuntimePoll','utmRuntimeLiveStreamTopic','utmRuntimeOwnerKey','retryBrokenUtmViewer'],{
    window:{AX4LABLivePresentation:{permits:()=>permitted}},liveScopeKey:()=>1,liveSelectedAgent:'vision',
    liveUtmRuntimeRefreshSeq:0,liveUtmRuntimeRefreshInFlight:null,liveUtmRuntimeStatus:null,liveUtmRuntimeFrame:null,
    liveUtmRuntimeGraph:null,liveUtmRuntimeGraphHash:'',liveUtmRuntimeFrameInFlight:null,
    liveUtmRuntimeStreamStats:null,liveUtmCameraConfig:null,
    visionLiveCameraProfile:()=>({}),utmRuntimeFrameStreamStatsUrl:()=>'/stats',
    document:{hidden:false,querySelector:()=>null},
    updateLiveUtmRuntimeStreamStats(){},liveUtmRuntimeStreamVisible:()=>false,
    LIVE_UTM_FRAME_FETCH_TIMEOUT_MS:100,liveUtmRuntimeFrameSignature:()=>'',liveUtmRuntimeActionInFlight:null,
    fetch:async url=>{
      requests.push(url);
      if(url.endsWith('/status')) return new Promise(resolve=>{finishStatus=resolve});
      if(url.includes('/graph')) return new Promise(resolve=>{finishGraph=resolve});
      return {ok:false};
    },
    fetchJsonOrThrowWithTimeout:async url=>{requests.push(url);return new Promise(resolve=>{finishFrame=resolve})}});
  const reply=data=>({ok:true,json:async()=>data});
  const status=c.refreshLiveUtmRuntimeStatus();
  permitted=false;
  finishStatus(reply({status:'running'}));await status;
  assert.equal(c.liveUtmRuntimeStatus,null);
  assert.equal(requests.length,3);
  const forced=c.refreshLiveUtmRuntimeStatus({force:true});
  finishStatus(reply({status:'stopped'}));await forced;
  assert.equal(requests.length,3);
  permitted=true;
  const pending=c.refreshLiveUtmRuntimeStatus();
  finishStatus(reply({status:'running'}));await pending;
  permitted=false;
  finishGraph(reply({graph_hash:'late'}));finishFrame({data_url:'late'});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(c.liveUtmRuntimeFrame,null);
  assert.equal(c.liveUtmRuntimeGraph,null);
});

function visionHost() {
  return host(['visionLiveFrameEvidence','visionLiveCameraProfile','utmRuntimeLiveStreamTopic',
    'utmRuntimeOwnerKey','acceptUtmRuntimePoll','liveVisionRenderKey','liveCenterRenderKey',
    'liveUtmRuntimeStreamRateLabel','renderVisionLiveFrameEvidence','utmRuntimeFrameStreamUrl'],{
    liveSelectedAgent:'vision',liveUtmRuntimeStreamStats:null,liveUtmCameraConfig:null,
    liveUtmRuntimeFrame:null,liveUtmRuntimeStatus:null,liveUtmRuntimeGraph:null,
    liveUtmRuntimeGraphHash:'',liveUtmRuntimeGraphFetchedAt:0,liveUtmRuntimeActionInFlight:null,
    liveUtmRuntimeStreamUrlCache:'',liveUtmRuntimeStreamUrlKey:'',LIVE_UTM_PREVIEW_FPS:30,
    liveLastSnapshot:{},liveCurrentRunId:()=>'run',liveApprovals:{},liveGuardianStatusPayload:()=>({}),
    planningMessagesCache:[],liveGraphPayload:null,liveSelectedEventKey:'',liveSelectedGraphNodeId:'',
    liveRunEvents:[],liveRecentEvents:[],liveRunArtifacts:[],liveLastSyncAt:1,liveUtmVerificationSelection:{},
    compactText:String,liveLastSession:{state:{run_id:'run',stage:'design'}},
  });
}

test('Vision refreshes on runtime changes without waiting for an experiment event or replacing a healthy stream',()=>{
  const c=visionHost(),key=()=>c.liveCenterRenderKey();
  const poll=(pid,frames)=>c.acceptUtmRuntimePoll({ok:true,status:'running',pid},
    {active_profile:{ros_output_topic:'/image_utm'}},
    {ok:true,status:'running',frames,clients:1,topic:'/image_utm',measured_fps:29.6});
  const idle=key();
  poll(12,5);
  const first=key();
  assert.notEqual(first,idle);
  assert.equal(c.visionLiveFrameEvidence({}).preview_state,'waiting');
  poll(12,15);
  const playing=key();
  assert.notEqual(playing,first);
  assert.equal(c.visionLiveFrameEvidence({}).preview_state,'receiving');
  const stream=c.utmRuntimeFrameStreamUrl();
  poll(12,48);
  assert.equal(key(),playing);
  assert.equal(c.utmRuntimeFrameStreamUrl(),stream);
  poll(12,48);
  assert.notEqual(key(),playing);
  assert.equal(c.visionLiveFrameEvidence({}).preview_state,'waiting');
  assert.doesNotMatch(c.liveUtmRuntimeStreamRateLabel(),/actual/);
  c.liveUtmRuntimeFrame={data_url:'previous'};
  c.liveUtmRuntimeGraph={diagnostics:{camera_seen:true}};
  poll(13,100);
  assert.notEqual(key(),first);
  assert.notEqual(c.utmRuntimeFrameStreamUrl(),stream);
  assert.equal(c.visionLiveFrameEvidence({}).preview_state,'waiting');
  assert.equal(c.liveUtmRuntimeGraph,null);
  assert.equal(c.liveUtmRuntimeFrame,null);
  c.acceptUtmRuntimePoll(null,null,null);
  assert.equal(c.liveUtmRuntimeStatus.status,'error');
  const frame=c.visionLiveFrameEvidence({}, {live_frame:{data_url:'saved-still'}});
  assert.equal(frame.preview_state,'snapshot');
  assert.match(c.renderVisionLiveFrameEvidence(frame,{}),/Snapshot/i);
  c.liveSelectedAgent='bo';
  const other=key();
  poll(20,100);
  assert.equal(key(),other);
});

test('Vision never treats missing delivery, an unobserved topic or a disconnected viewer as receiving',()=>{
  const c=visionHost(),status={ok:true,pid:13,status:'running'};
  const config={active_profile:{ros_output_topic:'/image_utm'}};
  let frames=0;
  const poll=overrides=>c.acceptUtmRuntimePoll(status,config,
    {status:'running',ok:true,topic:'/image_utm',clients:1,frames:++frames,...overrides});
  for (const fault of [{topic:'/other'}, {clients:0}, {status:'idle'}, {ok:false}, {frames:'12'}]) {
    poll({});poll({});poll(fault);
    assert.equal(c.visionLiveFrameEvidence({}).preview_state,'waiting');
  }
  c.acceptUtmRuntimePoll({status:'stopped'},config,null);
  assert.equal(c.visionLiveFrameEvidence({}).preview_state,'offline');
});

test('Vision only reconnects a failed current viewer while the same ROS session is running',()=>{
  let changes=0;
  const image={
    complete:false,naturalWidth:0,getAttribute:()=>'/stream/owner1',
    setAttribute(name,value){assert.equal(name,'src');assert.equal(value,'/stream/owner1');changes++},
  };
  const c=host(['retryBrokenUtmViewer'],{document:{querySelector:()=>image},
    liveUtmRuntimeFrame:{},liveUtmRuntimeStatus:{ok:true,status:'running'},
    visionLiveCameraProfile:()=>({}),utmRuntimeFrameStreamUrl:()=>'/stream/owner1',
    liveUtmRuntimeStreamStats:{advancing:true}});
  c.retryBrokenUtmViewer();
  image.complete=true;
  image.naturalWidth=640;
  c.retryBrokenUtmViewer();
  assert.equal(changes,0);
  image.naturalWidth=0;
  c.retryBrokenUtmViewer();
  assert.equal(changes,1);
  assert.equal(c.liveUtmRuntimeStreamStats,null);
  c.utmRuntimeFrameStreamUrl=()=>'/stream/owner2';
  c.retryBrokenUtmViewer();
  c.utmRuntimeFrameStreamUrl=()=>'/stream/owner1';
  c.liveUtmRuntimeStatus={status:'stopped'};
  c.retryBrokenUtmViewer();
  assert.equal(changes,1);
});

test('ORC refreshes when the same approval moves to resolved or a new draft arrives without a chat message',()=>{
  const c=visionHost();
  c.liveSelectedAgent='orchestrator';
  const state=c.liveLastSession.state;
  const key=()=>c.liveCenterRenderKey();
  state.stage='idle';
  c.liveApprovals={pending:[{approval_id:'one'}],resolved:[]};
  const requested=key();
  c.liveApprovals={pending:[],resolved:[{approval_id:'one',decision:'approved'}]};
  const approved=key();
  assert.notEqual(requested,approved);
  c.liveApprovals.resolved[0].decision='rejected';
  const rejected=key();
  assert.notEqual(approved,rejected);
  state.research_draft={session_id:'s1',stage:'provide_inputs',setup_revision:11};
  const draft=key();
  assert.notEqual(draft,rejected);
  state.research_draft.setup_revision=12;
  assert.notEqual(draft,key());
});
