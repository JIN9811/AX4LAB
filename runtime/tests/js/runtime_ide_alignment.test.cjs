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
test('module search preserves draggable records and never filters the source registry',()=>{
  const templateListOutput={querySelectorAll:()=>[],set textContent(value){this.innerHTML=value}};
  const ctx=load({templateListOutput,moduleSearchInput:{value:'  DESIGN_AGENT '},
    availableModules:[{id:'dsn',label:'Design',handler:'agent.design_agent',category:'experiment'},
      {id:'spc',label:'Specimen',handler:'agent.maker',category:'production'}],
    deepLinkModuleId:()=>'',runtimeNodeIconMarkup:()=>'',moduleIconName:()=>'',escapeHtml:String},'renderModuleCatalog');
  ctx.renderModuleCatalog();
  assert.match(templateListOutput.innerHTML,/draggable="true".*data-module-catalog-id="dsn"/);
  assert.doesNotMatch(templateListOutput.innerHTML,/data-module-catalog-id="spc"/);
  ctx.moduleSearchInput.value='missing';
  ctx.renderModuleCatalog();
  assert.doesNotMatch(templateListOutput.innerHTML,/draggable=/);
  ctx.moduleSearchInput.value='';
  ctx.renderModuleCatalog();
  assert.equal(templateListOutput.innerHTML.match(/draggable="true"/g).length,2);
});
test('opening Graph settings starts at the top without moving an unfinished draft cursor',()=>{
  const graphJson={value:'{ "example": 12 }',selectionStart:17,scrollTop:500,
    setSelectionRange(s){this.selectionStart=s},focus(){},scrollIntoView(){}};
  const tab={};
  const ctx=load({graphJson,activeGraphTab:()=>tab,log(){}},'openSettingsFocus');
  ctx.openSettingsFocus();
  assert.equal(graphJson.selectionStart,0);
  assert.equal(graphJson.scrollTop,0);
  graphJson.selectionStart=8;
  graphJson.scrollTop=70;
  tab.unfinishedJson=graphJson.value;
  ctx.openSettingsFocus();
  assert.equal(graphJson.selectionStart,8);
  assert.equal(graphJson.scrollTop,70);
});
test('recorded approvals cannot become current decisions; duplicate answers are suppressed',async()=>{
  const calls=[];
  const ctx=load({currentRunId:'now',latestStateSnapshot:{state:{run_id:'now'}},
    recentRuntimeEvents:[{event_type:'replay_event',run_id:'past',payload:{requires_approval:true,id:'past'}}],
    currentApprovals:{run_id:'now',pending:[]},isAuthoredReviewTab:()=>false,
    pendingDecisions:new Set(),log(){},renderApprovalQueue(){},loadRunContext:async()=>{},
    selectedTimelineEvent:()=>null,renderSelectedEventDetail(){},controlFeedback:{},AbortSignal,
    requestJson:url=>new Promise(resolve=>calls.push({url,resolve}))},
    'derivedPendingApprovalItems','resolveApproval');
  assert.equal(ctx.derivedPendingApprovalItems().length,0);
  ctx.currentApprovals.pending=[{approval_id:'a',status:'pending'},{approval_id:'z',run_id:'past'}];
  assert.equal(ctx.derivedPendingApprovalItems().length,1);
  await ctx.resolveApproval('past','approved');
  const first=ctx.resolveApproval('a','approved');
  const second=ctx.resolveApproval('a','rejected');
  assert.equal(calls.length,1);
  calls[0].resolve({ok:true,run_id:'now',approval_id:'a',pending:[]});
  await Promise.all([first,second]);
  assert.equal(ctx.derivedPendingApprovalItems().length,0);
  assert.equal(ctx.pendingDecisions.size,0);
});
test('good graph evidence alone cannot imply execution readiness',()=>{
  const ctx=load({availableHandlers:['h'],availableModules:[{}],moduleCatalogById:()=>new Map(),
    logicalTransitionEdges:()=>[],nodeMapByStageOrId:()=>new Map(),runModeSelect:{value:'test'},
    activationEvidence:{validation:{ok:true},dry_run:{ok:true},compile:{ok:true}},
    livePreflightStatus:()=>({ready:false,gateOk:true,draftClean:true})},'runtimeReadinessStatus');
  for (const snapshot of [{},{is_running:true}]) {
    const status=ctx.runtimeReadinessStatus({},snapshot);
    assert.equal(status.readyForTest,false);
    assert.equal(status.readyForLive,false);
  }
});
test('launch failures retain safe nested reasons and never inherit another run ID',()=>{
  const ctx=load({operator,currentRunId:'earlier',escapeHtml:String},'runStartResultMarkup','launchRejection');
  assert.equal(ctx.launchRejection({run:{message:'Trace unavailable'}},'failed'),'Trace unavailable');
  assert.equal(ctx.launchRejection({errors:['Missing handler']},'failed'),'Missing handler');
  assert.doesNotMatch(ctx.launchRejection({errors:['password=abc']},'failed'),/abc/);
  assert.doesNotMatch(ctx.runStartResultMarkup({ok:true,graph_id:'g'},'test'),/earlier/);
});
test('live updates and evidence inspection leave unfinished JSON alone',async()=>{
  const noop=()=>{};
  let refreshed=0;
  const ctx=load({activeGraph:{id:'g'},selectedTimelineEventIndex:-1,recentRuntimeEvents:[{}],
    renderRuntimeTasks:noop,renderRuntimeHeader:noop,renderGraphExplorer:noop,renderDashboardPanels:noop,
    renderLiveStatus:noop,renderRunTimeline:noop,renderEventLog:noop,renderSelectedEventDetail:noop,
    eventStage:noop,replayOutput:{},parseGraphEditor(){throw Error('unfinished')},renderGraph:g=>{assert.equal(g.id,'g');refreshed++}},
    'inspectTimelineEvent','renderRuntimeIdeLivePanels');
  await ctx.inspectTimelineEvent(0);
  ctx.renderRuntimeIdeLivePanels({graph:true});
  assert.equal(refreshed,2);
});
test('explicitly loading a valid version replaces the unfinished text on that tab',async()=>{
  const tab={id:'main',kind:'main',dirty:true,unfinishedJson:'{'};
  const ctx=load({activeGraphTab:()=>tab,activeGraph:{id:'g'},graphJson:{value:'{'},moduleJson:{},
    graphVersionOutput:{},window:{confirm:()=>true},requestJson:async()=>({version:{graph:{id:'g'}}}),
    markActivationDirty(){},refreshExperimentalPackageRefs(){},renderGraph(){},setStatus(){},dryRunOutput:{},log(){}},
    'loadGraphVersionDraft','setGraphJson');
  await ctx.loadGraphVersionDraft('v2');
  assert.equal(JSON.parse(ctx.graphJson.value).id,'g');
});
test('related files action reveals its destination even for an empty result',()=>{
  let panel;
  const ctx=load({AX4LABWorkbench:{dock:name=>panel=name},artifactPreviewOutput:{},relatedArtifactsForEvent:()=>[]},
    'renderRelatedArtifactsForSelectedEvent');
  ctx.renderRelatedArtifactsForSelectedEvent({});
  assert.equal(panel,'artifacts');
});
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
