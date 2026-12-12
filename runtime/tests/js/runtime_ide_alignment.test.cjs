const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync(require.resolve('../../web/static/runtime_ide.js'),'utf8');
function load(ctx,...names) {
  for(const name of names) {
    const i=source.search(new RegExp('(?:async )?function '+name+'\\('));
    assert.notEqual(i,-1,name);
    vm.runInNewContext(source.slice(i,source.indexOf('\n}',i)+2),ctx);
  }
  return ctx;
}
const operator=require('../../web/static/operator_interaction.js');
test('switching documents preserves invalid JSON and closing a changed tab needs consent',()=>{
  const tab={kind:'module',id:'design',graph:{id:'design'},title:'Design'};
  const editor={value:'{"id":'};
  let prompted=false;
  const ctx=load({graphTabs:[tab],activeGraphTabId:'main',activeGraphTab:()=>tab,
    normalizeGraphTabId:x=>x,graphJson:editor,isAuthoredReviewTab:()=>false,renderGraphTabs(){},
    showRuntimeEquipmentFlowWorkspace(){},window:{confirm(){prompted=true;return false;}}},
    'setGraphJson','parseGraphEditor','rememberActiveGraphDraft','closeGraphTab');
  ctx.rememberActiveGraphDraft();
  editor.value='';
  ctx.setGraphJson(tab.graph);
  assert.equal(editor.value,'{"id":');
  assert.equal(tab.dirty,true);
  ctx.closeGraphTab('design');
  assert.equal(prompted,true);
  assert.equal(ctx.graphTabs.length,1);
});
test('inspect timeline evidence passively; only explicit replay submits a dry run',async()=>{
  let calls=0;
  const ctx=load({recentRuntimeEvents:[{stage:'design'}],selectedTimelineEventIndex:-1,
    activeGraph:{stage_dispatch:{design:'design'}},eventStage:e=>e.stage,findNodeByStage:()=>null,
    renderRunTimeline(){},renderSelectedEventDetail(){},parseGraphEditor(){},renderGraph(){},
    eventTypeName:()=> 'entered',escapeHtml:String,replayOutput:{},dryRunGraph:async()=>calls++},
    'inspectTimelineEvent','selectedTimelineEvent','replaySelectedTimelineEvent');
  await ctx.inspectTimelineEvent(0);
  assert.equal(ctx.selectedTimelineEventIndex,0);
  assert.equal(calls,0);
  await ctx.replaySelectedTimelineEvent();
  assert.equal(calls,1);
});
test('timeline uses measured timestamp offsets and retains source indices, never invents times',()=>{
  const {timelinePoints}=load({},'eventTimestamp','timelinePoints');
  const events=[{ts:'2026-12-12T01:00:10Z'},{},{created_at:'invalid'},
    {timestamp:'2026-12-12T01:00:02Z'},{ts:'2026-12-12T01:00:00Z'}];
  assert.deepEqual(Array.from(timelinePoints(events),p=>[p.index,p.offset]),[[4,0],[3,2000],[0,10000]]);
  assert.equal(timelinePoints([{}]).length,0);
  assert.equal(timelinePoints(events.slice(0,1))[0].offset,0);
});
test('header distinguishes missing evidence, completed stops and emergency requests',()=>{
  const {statusFromSnapshot:status}=load({operator},'statusFromSnapshot');
  assert.equal(status({}),'UNKNOWN');
  assert.equal(status({is_running:true,state:{emergency_stop_requested:true}}),'E-STOP');
  assert.equal(status({is_running:false,state:{stage:'complete',stop_requested:true}}),'STOPPED');
  assert.equal(status({is_running:true,state:{is_paused:true}}),'PAUSED');
  assert.equal(status({is_running:false,state:{stage:'complete'}}),'COMPLETE');
});
test('read-only proposals cannot write, global controls remain bound to the current run',async()=>{
  const calls=[],messages=[];
  const ctx=load({operator,currentRunId:'a/b',isAuthoredReviewTab:()=>true,
    latestStateSnapshot:{is_running:true,state:{run_id:'a/b'}},pendingControls:new Set(),
    controlFeedback:{},pauseRunBtn:{textContent:'Pause'},resumeRunBtn:{textContent:'Resume'},stopRunBtn:{textContent:'Stop'},
    log:m=>messages.push(m),loadRunContext:async()=>{},AbortSignal,
    fetch:url=>new Promise(resolve=>calls.push({url,resolve}))},
    'requestJson','statusFromSnapshot','syncGlobalControls','controlRuntimeRun');
  await assert.rejects(ctx.requestJson('/api/graphs/draft',{method:'POST'}),/read only/);
  const pause=ctx.controlRuntimeRun('pause');
  const duplicate=ctx.controlRuntimeRun('pause');
  const stop=ctx.controlRuntimeRun('stop');
  assert.deepEqual(calls.map(c=>c.url),['/api/runs/a%2Fb/pause','/api/runs/a%2Fb/stop']);
  calls[1].resolve({ok:true,json:async()=>({ok:false,status:'blocked',message:'Check PLC.'})});
  await stop;
  assert.match(ctx.controlFeedback.textContent,/Check PLC/);
  ctx.currentRunId='b';
  ctx.controlFeedback.textContent='';
  calls[0].resolve({ok:true,json:async()=>({ok:true})});
  await Promise.all([pause,duplicate]);
  assert.equal(ctx.controlFeedback.textContent,'');
  assert.equal(ctx.pendingControls.size,0);
  await ctx.controlRuntimeRun('stop');
  assert.equal(calls.length,2);
});
test('IDE trace replay distinguishes a valid graph from a playable archive',()=>{
  const ctx=load({graphTabs:[],latestStateSnapshot:{},escapeHtml:String},'runTargetSummaryMarkup');
  const view=ctx.runTargetSummaryMarkup({mode:'replay',draftClean:true,issues:[],ready:true});
  assert.match(view,/last.*trace/i);
  assert.doesNotMatch(view,/Run Saved replay|Ready. This will execute/);
});

test('run mode controls send selected mode, suppress irrelevant fault values and bind revision',()=>{
  const tab={kind:'main',graphDigest:'abc',moduleDigests:{design:'def'}};
  const ctx=load({runModeSelect:{value:'replay'},activeGraphTab:()=>tab,runBackendSelect:{},runGoalInput:{},
    runFaultInput:{value:'error'},runFaultStageInput:{value:'design'}},'runLauncherPayload');
  const replay=ctx.runLauncherPayload();
  assert.equal(replay.mode,'replay');assert.equal(replay.fault,undefined);
  assert.equal(replay.expected_graph_digest,'abc');assert.equal(replay.expected_module_digests.design,'def');
  ctx.runModeSelect.value='fault-injection';
  assert.equal(ctx.runLauncherPayload().fault_stage,'design');
});
test('module history requests module versions; error clears loading',async()=>{
  const tab={kind:'module',moduleId:'design'};
  const ctx=load({activeGraphTab:()=>tab,activeGraph:{id:'module:design'},graphVersionOutput:{},graphVersionPanel:{},escapeHtml:String,log:()=>{},
    requestJson:async(url)=>{ctx.url=url;throw Error('missing history')}},'loadGraphVersions');
  await ctx.loadGraphVersions().catch(()=>{});
  assert.equal(ctx.url,'/api/modules/design/versions');
  assert.match(ctx.graphVersionOutput.innerHTML,/missing history/);
});

test('observations never adopt another run or advance from internal task/node events',()=>{
  const ctx=load({currentRunId:'a',consumeAgentReviewEvent(){}, requestRunSync(){ctx.sync=true;},
    activeRuntimeStage:'design',recentRuntimeEvents:[],selectedTimelineEventIndex:-1,
    visitedRuntimeStages:new Set(),scheduleRuntimeIdeLiveRender(){}},'eventTypeName','eventUpdatesRuntimeState',
    'eventUpdatesActiveStage','consumeRuntimeEvent');
  ctx.consumeRuntimeEvent({run_id:'b',timestamp_stage:'manipulation',type:'run.started'});
  assert.equal(ctx.sync,true);
  assert.equal(ctx.activeRuntimeStage,'design');
  assert.equal(ctx.recentRuntimeEvents.length,0);
  assert.equal(ctx.eventUpdatesActiveStage({type:'execution.task.running'}),false);
  assert.equal(ctx.eventUpdatesActiveStage({type:'execution.node.started'}),false);
});
test('an older state response cannot change the newly observed run',async()=>{
  let finish;
  const ctx=load({selectedTimelineEvent:()=>null,runContextRequest:0,currentRunId:'b',
    requestJson:()=>new Promise(resolve=>{finish=resolve;})},'loadRunContext');
  const pending=ctx.loadRunContext();
  ctx.runContextRequest++;
  finish({state:{run_id:'a'}});
  await pending;
  assert.equal(ctx.currentRunId,'b');
});
test('task attempts are scoped to the run and cannot regress to an older sequence',()=>{
  const ctx=load({currentRunId:'b',runtimeTasks:new Map()},'mergeRuntimeTask');
  const task={run_id:'b',task_id:'t',module_id:'design',sequence:3,status:'completed'};
  ctx.mergeRuntimeTask(task);
  ctx.mergeRuntimeTask({...task,sequence:1,status:'running'});
  ctx.mergeRuntimeTask({...task,run_id:'a',task_id:'other'});
  assert.deepEqual([...ctx.runtimeTasks.values()],[task]);
});
test('layout filters affect only the displayed links; stage owner is from the run contract',()=>{
  const ctx=load({latestStateSnapshot:{runtime_ide_contract:{stage_handlers:{design:'agent.design_agent'}}}},
    'stageAgentLabel','visibleRuntimeEdge');
  assert.equal(ctx.stageAgentLabel('design'),'design_agent');
  assert.equal(ctx.visibleRuntimeEdge({runtimeEdgeType:'logical_transition',isDefault:true},'execution'),true);
  assert.equal(ctx.visibleRuntimeEdge({runtimeEdgeType:'runtime_sidecar'},'execution'),false);
  assert.equal(ctx.visibleRuntimeEdge({runtimeEdgeType:'runtime_sidecar'},'control'),true);
  assert.equal(ctx.visibleRuntimeEdge({runtimeEdgeType:'device_bridge'},'devices'),true);
  assert.equal(ctx.visibleRuntimeEdge({runtimeEdgeType:'evidence_flow'},'all'),true);
});

test('historical replay envelopes remain inspectable without taking over active stage or controls',()=>{
  const ctx=load({currentRunId:'current',latestStateSnapshot:{is_running:true,state:{mode:'replay'}},
    recentRuntimeEvents:[], selectedTimelineEventIndex:-1, activeRuntimeStage:'idle',
    scheduleRuntimeIdeLiveRender(){}, consumeAgentReviewEvent(){}, requestRunSync(){ctx.sync=true;}},
    'eventTypeName','consumeRuntimeEvent','observedTransition','eventUpdatesActiveStage','eventUpdatesRuntimeState');
  ctx.consumeRuntimeEvent({run_id:'past',timestamp_stage:'equipment',event_type:'replay_event',type:'run.started'});
  assert.equal(ctx.recentRuntimeEvents[0]?.run_id,'past');
  assert.equal(ctx.activeRuntimeStage,'idle');
  assert.equal(ctx.sync,undefined);
});

test('completed replay retains historical events across same-run refresh but clears on a different run',async()=>{
  const noop=()=>{};
  let run='replay';
  const replay={event_type:'replay_event',run_id:'recorded',event_id:'event-1'};
  const ctx=load({currentRunId:run, controlFeedback:{textContent:'old'}, recentRuntimeEvents:[replay],runContextRequest:0,selectedTimelineEvent:noop,
    renderLivePreflight:noop,renderRuntimeHeader:noop,renderInfraList:noop,renderRuntimeIdeLivePanels:noop,
    renderArtifactLineage:noop,activeGraph:null,visitedRuntimeStages:new Set(),runtimeTasks:new Map(),
    observedRuntimeEdge:null,runLiveConfirmInput:{},requestJson:async url=>url.startsWith('/api/state')
      ? {state:{run_id:run,stage:'complete'},is_running:false} : {events:[]}},
    'loadRunContext','observedTransition','eventTypeName','eventUpdatesActiveStage');
  await ctx.loadRunContext();
  assert.equal(ctx.recentRuntimeEvents[0]?.event_id,'event-1');
  run='new';
  await ctx.loadRunContext();
  assert.equal(ctx.recentRuntimeEvents.length,0);
  assert.equal(ctx.controlFeedback.textContent,'');
});
