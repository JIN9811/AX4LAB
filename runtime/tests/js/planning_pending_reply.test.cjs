const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/static/planning.js','utf8');
function part(name,next,prefix='function ') { return prefix+name+source.split(prefix+name)[1].split(next)[0]; }
function deferred() { let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject}; }
function setup() {
  const network=deferred();let calls=0;
  const c=vm.createContext({URLSearchParams,Set,Number,String,Boolean,
    location:{search:'?auto=1'}, window:{location:{search:'?auto=1'},performance:{getEntriesByType:()=>[{type:'navigate'}]}},liveLastSession:{message_total:0},
    document:{body:{classList:new Set()}},liveRuntimeTitle:{classList:new Set()},
    liveOrchestratorReady:false,planningChatStatus:{},compactText:s=>s,liveHumanizeStatus:s=>s,
    planningBootstrapStarted:false,planningMessageSubmitInFlight:false,planningMessagesCache:[],
    planningPendingRequestSeq:0,planningPendingRequestIds:new Set(),PLANNING_RENDER_CACHE_LIMIT:240,
    liveBackendPlanningBusy:false,planningThinkingCount:0,liveQuickActionBusy:false,
    planningPendingSpecimenInput:false,planningMessageInput:{value:''},liveSetupTransportVersion:0,
    collectPlanningContextPayload:()=>({}),collectPlanningPayload:()=>({}),setChatStatus:()=>{},
    updatePlanningControls:()=>{},renderLiveExperimentSetupPanel:()=>{},refreshLiveSetupState:async()=>{},
    fetch:()=>{calls++;return network.promise;}});
  c.renderPlanningMessages=messages=>{c.planningMessagesCache=c.limitPlanningMessageCache(messages);};
  c.applyPlanningSession=session=>{c.syncLiveEndpointReady(session);c.liveLastSession=session;c.renderPlanningMessages([...c.planningMessagesCache,...(session.messages||[])]);};
  c.pushPlanningThinking=()=>c.planningThinkingCount++;
  c.popPlanningThinking=()=>c.planningThinkingCount--;
  c.refreshPlanningState=async()=>{throw new Error('offline');};
  vm.runInContext(part('setLiveOrchestratorReady(', 'function relativeTimeLabel(')
    +part('createPlanningPendingMessage(', 'function mergePlanningMessages(')
    +part('sendPlanningMessage(', 'function collectPlanningContextPayload(', 'async function ')
    +part('isFreshIdleSession(', 'async function bootstrapLiveOrchestrator(')
    +part('bootstrapLiveOrchestrator(', 'function shouldRefreshPlanningForRuntimeEvent(', 'async function '),c);
  return {c,network,calls:()=>calls};
}
test('restored busy run keeps bootstrap ready glow but clears only its response placeholder',async()=>{
  const {c,network,calls}=setup();
  c.liveLastSession={is_running:true,message_total:395};
  c.liveBackendPlanningBusy=true;
  const p=c.bootstrapLiveOrchestrator();
  assert.equal(calls(),1);
  assert.equal(c.planningMessagesCache.some(m=>m.pendingReasoning),true);
  assert.equal(c.liveOrchestratorReady,false);
  network.resolve({ok:true,json:async()=>({ok:true,session:{
    is_running:true,is_planning_busy:true,chat_options:{available:true,ready:true},messages:[{content:'Original greeting'}]}})});
  await p;
  assert.equal(c.liveOrchestratorReady,true);
  assert.equal(c.document.body.classList.has('live-orchestrator-ready'),true);
  assert.equal(c.liveRuntimeTitle.classList.has('orchestrator-ready'),true);
  assert.equal(c.planningMessagesCache.some(m=>m.pendingReasoning),false);
  assert.equal(c.liveBackendPlanningBusy,true);
  assert.equal(c.planningMessagesCache[0].content,'Original greeting');
});
test('pending is local to active request; restored and old anonymous placeholders are dropped',()=>{
  const {c}=setup();const active=c.createPlanningPendingMessage('orchestrator','test');
  c.renderPlanningMessages([{pendingReasoning:true},{pendingReasoning:true,message_id:'local-pending:old'},active,{content:'real'}]);
  assert.equal(c.planningMessagesCache.length,2);
  c.finishPlanningPendingMessage(active);
  assert.deepEqual(Array.from(c.planningMessagesCache,m=>m.content),['real']);
});
test('successful bootstrap removes placeholder without discarding events received in-flight',async()=>{
  const {c,network}=setup();const p=c.bootstrapLiveOrchestrator();
  assert.equal(c.planningMessagesCache[0].pendingReasoning,true);
  c.renderPlanningMessages([...c.planningMessagesCache,{content:'print progress'}]);
  network.resolve({ok:true,json:async()=>({ok:true,session:{messages:[{content:'Hello',role:'orchestrator',bootstrap:true,ok:true,model:'fixture'}]}})});await p;
  assert.deepEqual(Array.from(c.planningMessagesCache,m=>m.content),['print progress','Hello']);
  assert.equal(c.planningPendingRequestIds.size,0);assert.equal(c.planningThinkingCount,0);
  assert.equal(c.liveOrchestratorReady,true);
});
test('bootstrap failure and submitted-message rejection never leave response spinner',async()=>{
  for (const type of ['bootstrap-error','send-rejected','send-error','send-success']) {
    const {c,network}=setup();const p=type.startsWith('bootstrap')?c.bootstrapLiveOrchestrator():c.sendPlanningMessage('hello');
    if (type.endsWith('error')) network.reject(new Error('offline'));
    else network.resolve({ok:type.endsWith('success'),status:409,json:async()=>({ok:true,detail:'conflict',session:{messages:[{content:'accepted'}]}})});
    await p;
    assert.equal(c.planningMessagesCache.some(m=>m.pendingReasoning),false,type);
    assert.equal(c.planningPendingRequestIds.size,0);assert.equal(c.planningThinkingCount,0);
  }
});
test('finishing an older request does not erase a different active pending reply',()=>{
  const {c}=setup(),a=c.createPlanningPendingMessage('orchestrator','a'),b=c.createPlanningPendingMessage('printer_ai','b');
  c.renderPlanningMessages([a,b]);c.finishPlanningPendingMessage(a);
  assert.equal(c.planningMessagesCache.length,1);assert.equal(c.planningMessagesCache[0].message_id,b.message_id);
});
test('a rejected edit removes just its local echo and keeps new workcell events and newer typing',async()=>{
  const {c,network}=setup();
  c.planningMessagesCache=[{content:'previous'}];
  const sending=c.sendPlanningMessage('my edit');
  c.planningMessageInput.value='new idea';
  c.renderPlanningMessages([...c.planningMessagesCache,{role:'printer_ai',content:'progress'}]);
  network.resolve({ok:false,status:409,json:async()=>({detail:'conflict'})});
  await sending;
  assert.deepEqual(Array.from(c.planningMessagesCache,m=>m.content),['previous','progress']);
  assert.equal(c.planningMessageInput.value,'new idea');
});

test('lost chat and refresh preserve incoming progress and do not post twice',async()=>{
  const {c,network,calls}=setup();
  const status=[];
  c.setChatStatus=value=>status.push(value);
  const sending=c.sendPlanningMessage('continue');
  c.renderPlanningMessages([...c.planningMessagesCache,{content:'finished'}]);
  network.reject(Error('transport lost'));
  await sending;
  assert.equal(calls(),1);
  assert.equal(status.at(-1),'UNCONFIRMED');
  assert.deepEqual(Array.from(c.planningMessagesCache,m=>m.content),['finished']);
  assert.equal(c.planningThinkingCount,0);
});

test('busy reload does not bootstrap the old session again or assert endpoint readiness',async()=>{
  const {c,calls}=setup();
  c.window.performance.getEntriesByType=()=>[{type:'reload'}];
  c.liveLastSession={is_running:true,message_total:54,state:{stage:'specimen'}};
  await c.bootstrapLiveOrchestrator();
  assert.equal(calls(),0);
  assert.equal(c.liveOrchestratorReady,false);
});

function activeRunComposer() {
  const {c,network}=setup();
  const sent=[];
  const events={};
  const record=(key,listener)=>{events[key]=listener;};
  Object.assign(c,{
    btnPlanningSend:{addEventListener:record},btnPlanningGenerate:{},planningChatStatus:{dataset:{}},
    planningMessageInput:{value:'Change the next design review',dataset:{},addEventListener:record},
    liveLastSession:{planning_session_id:'session-fixture',message_total:4,is_running:true,is_planning_busy:true,state:{
      run_id:'test-run',experiment_id:'gyroid',loop_count:3,current_experiment_spec:{specimen_id:'sample-4'},mode:'test',stage:'analysis'}},
    liveLastSnapshot:{},liveChatTarget:null,liveChatMode:null,liveSelectedAgent:'orchestrator',liveCurrentView:'report',
    liveSelectedGraphNodeId:'',liveSelectedEventKey:'',liveTimelineFilter:'',livePinnedFindings:[],
    selectedReportSectionLabel:()=>'',selectedReportSectionText:()=>'',resolveLiveChatTarget:()=>'orchestrator',
    planningMaterialInput:null,planningSizeInput:null,planningGoalInput:null,queryGoal:'',queryBackend:'fixture',
    liveSetupSessionId:'session-fixture',acceptedRouteSession:null,researchReviewDialog:null,liveSetupEditContext:null,
    fetch:async(url,request)=>{sent.push({url,body:JSON.parse(request.body)});return network.promise;},
  });
  for(const name of ['collectOptionalConstraints','collectPlanningPayload','reviewActionPayload','liveRunningFlag',
    'updatePlanningControls','setLiveBackendPlanningBusy','pushPlanningThinking','popPlanningThinking']) {
    const start=source.indexOf('function '+name+'(');
    assert.ok(start>=0,name);
    vm.runInContext(source.slice(start,source.indexOf('\n}',start)+2),c);
  }
  const start=source.indexOf('if (btnPlanningSend) {\n  btnPlanningSend.addEventListener');
  assert.notEqual(start,-1);
  vm.runInContext(source.slice(start,source.indexOf('function initializeLiveAgentLanding(',start)),c);
  c.setLiveBackendPlanningBusy(true);
  const click=()=>{if(!c.btnPlanningSend.disabled)events.click();};
  const keys=()=>events.keydown({key:'Enter',ctrlKey:true,isComposing:false,preventDefault(){}});
  const finish=async(data={ok:true},status=200)=>{
    network.resolve({ok:status<400,status,json:async()=>data});await new Promise(setImmediate);
  };
  return {c,sent,click,keys,finish,network,events};
}

for(const mode of ['click','keys']){
  test('an active planning handoff accepts one scoped ORC follow-up via '+mode,async()=>{
    const h=activeRunComposer();
    assert.equal(h.c.btnPlanningGenerate.disabled,true);
    h[mode]();
    assert.equal(h.sent.length,1,'The composer must allow a follow-up on an active handoff');
    const {url,body}=h.sent[0];
    assert.equal(url,'/api/planning/message');
    assert.equal(body.session_id,'session-fixture');
    assert.equal(body.constraints.live_runtime_followup_queue_only,true);
    assert.equal(body.constraints.live_followup_source,'live_gui_busy_chat');
    assert.equal(body.constraints.live_pending_id,'');
    assert.equal(body.constraints.live_run_id,'test-run');
    assert.equal(body.constraints.live_specimen_id,'sample-4');
    assert.equal(body.constraints.live_loop_id,3);
    assert.equal(body.constraints.live_is_running,true);
    assert.equal(h.c.btnPlanningSend.disabled,true);
    h.c.planningMessageInput.value='next';
    h.keys();h.click();assert.equal(h.sent.length,1);
    await h.finish();
    assert.equal(h.c.planningMessageInput.value,'next');
    assert.equal(h.c.btnPlanningSend.disabled,false);
  });
}
test('busy preflight, local request, quick action and replay keep the send button disabled',()=>{
  for(const reason of ['idle','inflight','thinking','quick','replay','preflight','terminal','paused','stop','unsynced','missing checkpoint']){
    const {c,click,keys,sent}=activeRunComposer();
    if(reason==='idle')c.liveLastSession.is_running=false;
    if(reason==='thinking')c.planningThinkingCount=1;
    if(reason==='inflight')c.planningMessageSubmitInFlight=true;
    if(reason==='quick')c.liveQuickActionBusy=true;
    if(reason==='replay')c.window.AX4LABReplay=true;
    const state=c.liveLastSession.state;
    if(reason==='preflight')state.stage='idle';
    if(reason==='terminal')state.stage='complete';
    if(reason==='paused')state.is_paused=true;
    if(reason==='stop')state.stop_requested=true;
    if(reason==='unsynced')state.run_id='';
    if(reason==='missing checkpoint')state.pending_request={kind:'runtime_boundary'};
    c.updatePlanningControls();
    assert.equal(c.btnPlanningSend.disabled,true,reason);
    click();keys();assert.equal(sent.length,0,reason);
  }
});

test('direct run chat still sends live identity and next-run Setup edits without forcing a queue',async()=>{
  for(const editing of [false,true]){
    const {c,sent,click,finish}=activeRunComposer();
    c.liveLastSession.is_planning_busy=false;
    c.setLiveBackendPlanningBusy(false);
    if(editing)c.liveSetupEditContext={block_id:'next-test-count',revision:8};
    click();
    assert.equal(sent.length,1);
    assert.equal(sent[0].body.constraints.live_is_running,true);
    assert.equal(sent[0].body.constraints.live_runtime_followup_queue_only,undefined);
    assert.equal(sent[0].body.constraints.live_followup_source,'live_gui_run_chat');
    assert.equal(sent[0].body.constraints.live_pending_id,'');
    assert.deepEqual(sent[0].body.setup_context,c.liveSetupEditContext || undefined);
    await finish();
  }
});

test('runtime and observation replies pin the displayed checkpoint even when a held run is paused',async()=>{
  for(const kind of ['runtime_boundary','refresh_observation','planning_boundary']){
    const {c,sent,click,finish}=activeRunComposer();
    const held=kind!=='planning_boundary';
    c.liveLastSession.is_running=held;
    c.liveLastSession.state.is_paused=true;
    c.liveLastSession.state.pending_request={kind,pending_id:'review-1'};
    c.setLiveBackendPlanningBusy(held);
    click();
    assert.equal(sent.length,1,kind);
    assert.equal(sent[0].body.expected_pending_id,'review-1');
    assert.equal(sent[0].body.constraints.live_pending_id,held?'review-1':undefined);
    assert.equal(sent[0].body.constraints.orchestrator_action,undefined);
    await finish();
  }
});

test('busy handoff allows explicit stop commands but no implicit or quoted ones',async()=>{
  for(const command of ['정지','긴급 정지','STOP','emergency stop','Do not stop','정지를 설명해줘']){
    const {c,sent,keys,events,finish}=activeRunComposer();
    c.liveLastSession.state.stage='idle';
    c.liveLastSession.is_running=false;
    c.planningMessageInput.value=command;
    c.updatePlanningControls();
    events.input?.();
    keys();
    assert.equal(sent.length,command==='Do not stop'||command==='정지를 설명해줘'?0:1,command);
    await finish();
  }
});
test('a late reply cannot replace a newer run, session, transcript or draft',async()=>{
  for(const change of ['run','session']){
    for(const status of [200,409,'lost']){
      const {c,click,sent,finish,network}=activeRunComposer();
      const previous=c.liveLastSession;
      click();
      const current={...previous,state:{...previous.state}};
      if(change==='run')current.state.run_id='replacement';
      else current.planning_session_id='replacement';
      c.liveLastSession=current;
      c.planningMessageInput.value='draft for the replacement';
      c.renderPlanningMessages([{role:'operator',content:'replacement progress'}]);
      if(status==='lost'){
        network.reject(Error('lost'));
        await new Promise(setImmediate);
      } else await finish({ok:true,session:previous},status);
      assert.equal(c.liveLastSession,current,change);
      assert.equal(c.planningMessageInput.value,'draft for the replacement');
      assert.equal(c.planningMessagesCache[0].content,'replacement progress');
      assert.equal(c.planningPendingRequestIds.size,0);
      assert.equal(c.planningMessageSubmitInFlight,false);
      assert.equal(sent.length,1);
    }
  }
});

test('the current request may move an idle planning session from run A to run B',async()=>{
  const {c,click,sent,finish}=activeRunComposer();
  c.liveLastSession.is_running=false;
  c.liveLastSession.state.stage='idle';
  c.setLiveBackendPlanningBusy(false);
  click();
  assert.equal(sent[0].body.constraints.live_followup_source,undefined);
  const next={...c.liveLastSession,is_running:true,state:{...c.liveLastSession.state,run_id:'new-run'}};
  await finish({ok:true,status:'started',session:next});
  assert.equal(c.liveLastSession,next);
  assert.equal(sent.length,1);
});

test('an HTTP 200 rejection recovers only an unrecorded draft and never resends it',async()=>{
  for(const variant of ['unrecorded','new typing','already recorded']){
    const {c,click,sent,finish}=activeRunComposer();
    const message=c.planningMessageInput.value;
    const earlier={role:'operator',content:message,transcript_index:0};
    const newRow={...earlier,transcript_index:4};
    c.planningMessagesCache=[earlier];
    click();
    if(variant==='new typing')c.planningMessageInput.value='different message';
    const messages=variant==='already recorded'?[newRow]:[];
    await finish({ok:false,message:'The request changed.',session:{...c.liveLastSession,messages}});
    const draft=variant==='unrecorded'?message:variant==='new typing'?'different message':'';
    assert.equal(c.planningMessageInput.value,draft,variant);
    assert.equal(c.planningMessagesCache.length,1+messages.length,variant);
    assert.equal(sent.length,1);
  }
});

test('queued acknowledgement is distinguished from a completed turn, with one delivery only',async()=>{
  const {c,click,sent,finish}=activeRunComposer();
  const statuses=[];
  c.setChatStatus=key=>statuses.push(key);
  click();
  await finish({ok:true,status:'queued',followup_id:'accepted-once'});
  assert.equal(statuses.at(-1),'QUEUED');
  assert.equal(sent.length,1);
});

test('a refresh dispatched before a successful start cannot paint the previous run over it',async()=>{
  const {c,click,sent,finish}=activeRunComposer();
  const old=c.liveLastSession;
  old.is_running=false;
  old.state.stage='idle';
  c.setLiveBackendPlanningBusy(false);
  const read=deferred(),post=c.fetch,noop=()=>{};
  let reads=0;
  Object.assign(c,{
    liveSessionRequestVersion:0,liveSetupAppliedVersion:0,liveRefreshInFlight:null,liveGuardianStatus:null,
    fetch:(url,options)=>{
      if(options.method==='POST')return post(url,options);
      reads++;
      return read.promise;
    },
    markLiveSyncRefreshStart:noop,markLiveSyncComplete:noop,markLiveSyncError:error=>{throw error;},
    refreshLiveAgentManifest:async()=>{},refreshPlanningAuxiliaryState:noop,shouldFreezeCompletedTestRun:()=>false,
    liveScopeKey:()=>'',scheduleLiveOwnerReportHydration:noop
  });
  const start=source.indexOf('async function refreshPlanningState(');
  vm.runInContext(source.slice(start,source.indexOf('\n}',start)+2),c);
  const refresh=c.refreshPlanningState();
  await new Promise(setImmediate);
  assert.equal(reads,1);
  click();
  const current={...old,is_running:true,state:{...old.state,stage:'design',run_id:'new-run'}};
  await finish({ok:true,status:'started',session:current});
  assert.equal(c.liveLastSession,current);
  read.resolve({ok:true,json:async()=>old});
  await refresh;
  assert.equal(c.liveLastSession,current);
  assert.notEqual(c.liveLastSnapshot.state?.run_id,old.state.run_id);
  assert.equal(sent.length,1);
});

test('an explicit next-run Setup edit stays scoped during a background handoff',async()=>{
  const {c,click,sent,finish}=activeRunComposer();
  c.liveSetupEditContext={block_id:'reviewed-printer',revision:5};
  c.updatePlanningControls();
  click();
  assert.equal(sent.length,1);
  assert.deepEqual(sent[0].body.setup_context,c.liveSetupEditContext);
  assert.equal(sent[0].body.constraints.live_runtime_followup_queue_only,true);
  await finish({ok:true,decision:{status:'proposed'}});
});

test('no stale rejection or lost connection should pre-fill an old command in the new run',async()=>{
  for(const status of [200,409,'lost']){
    const {c,click,sent,finish,network}=activeRunComposer();
    const previous=c.liveLastSession;
    click();
    c.liveLastSession={...previous,state:{...previous.state,run_id:'replacement'}};
    if(status==='lost'){
      network.reject(Error('connection lost'));
      await new Promise(setImmediate);
    }else await finish({ok:false,session:previous},status);
    assert.equal(c.planningMessageInput.value,'',String(status));
    assert.equal(c.liveLastSession.state.run_id,'replacement');
    assert.equal(sent.length,1);
  }
});

test('a pending next-run setup adjustment can be reviewed in the same active conversation',async()=>{
  for(const busy of [true,false]){
    const {c,click,sent,finish}=activeRunComposer();
    c.liveLastSession.state.pending_request={kind:'setup_proposal',pending_id:'reviewed-limit'};
    c.setLiveBackendPlanningBusy(busy);
    click();
    assert.equal(sent.length,1);
    assert.equal(sent[0].body.expected_pending_id,undefined);
    assert.equal(sent[0].body.constraints.live_pending_id,'reviewed-limit');
    assert.equal(sent[0].body.constraints.live_followup_source,busy?'live_gui_busy_chat':'live_gui_run_chat');
    await finish();
  }
});
test('an idle research conversation retains its ordinary payload and no runtime origin',async()=>{
  const {c,keys,sent,finish}=activeRunComposer();
  c.liveLastSession.is_running=false;
  c.liveLastSession.state.stage='idle';
  c.liveLastSession.state.pending_request={kind:'conversation',pending_id:'research-2',purpose:'provide_inputs'};
  c.setLiveBackendPlanningBusy(false);
  keys();
  assert.equal(sent.length,1);
  assert.equal(sent[0].body.constraints.live_is_running,false);
  assert.equal(sent[0].body.constraints.live_followup_source,undefined);
  assert.equal(sent[0].body.constraints.live_runtime_followup_queue_only,undefined);
  assert.equal(sent[0].body.expected_pending_id,undefined);
  assert.equal(sent[0].body.constraints.live_pending_id,undefined);
  await finish();
});
