const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const js = require("node:fs").readFileSync("web/static/planning.js","utf8").split("\n");
function page(overrides = {}) {
  const ctx = vm.createContext({
    liveLastSession: {state: {run_id: "a", loop_count: 0}}, liveLastSnapshot: {},
    liveRunArtifacts: [], liveApprovals: {pending: []}, liveGuardianStatus: null,
    liveDetailVersion: 0, liveSelectedAgent: "analysis", liveAgentLabel: s=>s,
    liveGraphPayload: null, liveSyncState: "ok", liveFaultChip: {}, liveReadFaultKeys:{},
    liveReadQuestionKeys:{}, pendingAgentQuestions:()=>[], escapeHtml:String, formatTime:String,
    agentIdFromEvent:e=>e.node_id || "guardian",
    renderReportSection:(name,body)=>name+body, renderReportList:(items,empty)=>items.length?items.join("|"):empty,
    syncOperatorReportStateFromEvents() {}, normalizedLiveApprovals: x=>x, normalizeGuardianStatusPayload: x=>x,
    renderLiveRuntime() {}, resetLiveEmergencyStopArm() {}, recordLiveIntentEvent: async()=>{},
    isResolvedEmergencyLifecycleEvent: ()=>false, isAgentQuestionEvent: ()=>false,
    ...overrides
  });
  for (const name of ["liveCurrentRunId","liveScopeKey","liveGraphBinding","refreshLiveGraphPayload",
      "refreshLiveRunDetails","firstPendingApproval","runLiveQuickAction","liveEmergencyEndpoint",
      "confirmOrRequestLiveEmergencyStop","timelineSourceEvents","findEventByKey","selectedTimelineEvent",
      "handleFaultAction","eventPayload","eventTimelineKind",
      "needsOperatorAction","isSupervisorNotice","isGuardianNotice","isLiveUnreadChatMessage",
      "messageCountsByAgent","liveNotificationCountsByAgent","isAgentNotificationEvent",
      "eventRequiresOperatorInput","isRuntimeFaultEvent","liveFaultEvents","updateLiveFaultChip",
      "eventStableKey","runtimeWarningSummary","pendingRuntimeFaults","liveAttentionCounts","renderFaultCard",
      "isBlockedDecisionEvent","decisionRegisterCounts","reviewApprovals",
      "renderAttentionReportPage","faultText","compactText","normalizeDisplayText","liveCenterRenderKey"]) {
    const start = js.findIndex(l=>l.startsWith("function "+name+"(")||l.startsWith("async function "+name+"("));
    if(start !== -1) vm.runInContext(js.slice(start,js.indexOf("}", start)+1).join("\n"),ctx);
  }
  return ctx;
}
const response = (id) => ({ok:true,json:async()=>({run_id:id, artifacts:[{run_id:id}],pending:[{approval_id:"old"}]})});
for (const change of [{run_id:"b"}, {loop_count:1}, {current_experiment_spec:{specimen_id:"new"}}]) {
  test("late details discarded after "+Object.keys(change)[0]+" changes",async()=>{
    const ctx = page({fetch: async()=>response("a")});
    const pending = ctx.refreshLiveRunDetails(ctx.liveLastSession);
    Object.assign(ctx.liveLastSession.state, change);
    await pending;
    assert.equal(ctx.liveGuardianStatus, null);
    assert.equal(ctx.liveRunArtifacts.length,0);
    assert.equal(ctx.liveApprovals.pending.length,0);
  });
}
test("details still update current run",async()=>{
  const ctx = page({fetch:async()=>response("a")});
  await ctx.refreshLiveRunDetails(ctx.liveLastSession);
  assert.equal(ctx.liveGuardianStatus.run_id, "a");
  assert.equal(ctx.liveRunArtifacts[0].run_id, "a");
});
test("revise opens a draft; a different agent cannot quick-approve",async()=>{
  const actions = [];
  const ctx = page({liveApprovals:{pending:[{approval_id:"item",stage:"vision"}]},
    resolveLiveApproval: (...args)=>actions.push(args), draftRuntimeChat: (_,mode)=>actions.push(mode),
    setChatStatus() {}});
  await ctx.runLiveQuickAction("revise");
  await ctx.runLiveQuickAction("approve_next_step");
  assert.deepEqual(actions, ["edit_report"]);
});
test("successful emergency POST followed by failed GET does not report command failure",async()=>{
  const events = [], statuses = [];
  const ctx = page({fetchJsonOrThrow:async()=>({ok:true}),refreshPlanningState:async()=>{throw Error("session HTTP 409")},
    appendLiveRuntimeEvent:e=>events.push(e.event_type),setChatStatus:s=>statuses.push(s)});
  await ctx.confirmOrRequestLiveEmergencyStop();
  assert.ok(!events.includes("run_emergency_stop_failed"));
  assert.match(statuses.at(-1), /SYNC/);
});
test("timeline pagination does not drop a fault; failed sync is not clear",()=>{
  let events = [{level:"ERROR",event_type:"node.failed",message:"Failed"},
    ...Array.from({length:80},()=>({level:"INFO",event_type:"workspace_monitor_snapshot"}))];
  const labels = [];
  const ctx = page({liveEventSources:()=>events,setRuntimeChip:(_,txt)=>labels.push(txt),faultText:e=>e.message});
  ctx.updateLiveFaultChip();
  assert.match(labels.pop(), /err/);
  events = []; ctx.liveSyncState = "error";
  ctx.updateLiveFaultChip();
  assert.notEqual(labels.pop(), "Clear");
});
test("one printer fault across alerts and polls stays one issue without removing history",()=>{
  const events = ["a","b"].flatMap(id => ["hardware.alert","workspace_monitor_snapshot"].map(event_type=>({
    event_type,level:"ERROR",run_id:"r",payload:{workflow:"printer_status_monitor",tool:"printer.status",
      hardware_alert:{alert_id:id,failure_code:"NO_CONNECTION",device_id:"printer-1"}}
  })));
  const ctx = page({liveLastSession:{state:{run_id:"r"}},liveEventSources:()=>events});
  assert.equal(ctx.liveFaultEvents().length,1);
  assert.equal(ctx.liveFaultEvents()[0].payload.hardware_alert.alert_id,"b");
  assert.equal(ctx.timelineSourceEvents().length,4);
  events.push({level:"ERROR",event_type:"hardware.alert",run_id:"r",payload:{...events[0].payload,
    hardware_alert:{alert_id:"c",failure_code:"NO_CONNECTION",device_id:"printer-2"}}});
  assert.equal(ctx.liveFaultEvents().length,2);
});
test("graph reads follow the active run",async()=>{
  const calls = [];
  const ctx = page({fetch:async url=>{calls.push(url);return {ok:true,json:async()=>({graph:{id:"alternate"}})}}});
  ctx.liveLastSession.state.run_metadata = {runtime_graph:{graph_id:"alternate"}};
  await ctx.refreshLiveGraphPayload();
  assert.deepEqual(calls, ["/api/graphs/alternate"]);
});
test("a graph with the right name but different revision is not presented as the run graph",async()=>{
  const ctx = page({fetch:async()=>({ok:true,json:async()=>({graph:{id:"alternate"},graph_hash:"wrong"})})});
  ctx.liveLastSession.state.run_metadata = {runtime_graph:{graph_id:"alternate",graph_hash:"expected"}};
  await ctx.refreshLiveGraphPayload();
  assert.equal(ctx.liveGraphPayload,null);
});
test("a failed approvals refresh preserves the existing hold",async()=>{
  const ctx = page({liveApprovals:{pending:[{approval_id:"held"}]},
    fetch:async url=>url.endsWith("/approvals")?{ok:false,status:500}:response("a")});
  await ctx.refreshLiveRunDetails(ctx.liveLastSession).catch(()=>{});
  assert.equal(ctx.liveApprovals.pending[0]?.approval_id,"held");
  assert.equal(ctx.liveRunArtifacts[0].run_id,"a");
  assert.equal(ctx.liveGuardianStatus.run_id,"a");
});
test("approvals render while artifacts hang and events fail; sync failure still propagates",async()=>{
  let finish;
  const hanging=new Promise(resolve=>{finish=resolve});
  const renders=[];
  const ctx=page({fetch:async url=>url.endsWith("/artifacts")?hanging:
    url.endsWith("/events")?{ok:false,status:500}:response("a"),
    renderLiveRuntime:()=>renders.push(ctx.liveApprovals.pending[0]?.approval_id)});
  const failed=assert.rejects(ctx.refreshLiveRunDetails(ctx.liveLastSession),/events HTTP 500/);
  await new Promise(resolve=>setImmediate(resolve));
  assert.ok(renders.includes("old"));
  finish(response("a"));
  await failed;
});
test("a timed out ancillary request releases the detail guard for the next approval refresh",async()=>{
  let approvals=0,expire;
  const ctx=page({AbortSignal:{timeout:ms=>({ms})},fetch:async (url,{signal})=>{
    assert.ok(signal.ms>0 && signal.ms<=5000);
    if(url.endsWith("/approvals")) approvals++;
    if(url.endsWith("/artifacts")&&!expire) return new Promise((_,reject)=>{expire=()=>reject(Error("timed out"))});
    return response("a");
  }});
  const pending=ctx.refreshLiveRunDetails(ctx.liveLastSession);
  expire();
  await assert.rejects(pending,/timed out/);
  await ctx.refreshLiveRunDetails(ctx.liveLastSession);
  assert.equal(approvals,2);
});

function warning(i, fields={}) {
  return {run_id:"a", event_id:"event-"+i, level:"WARNING", event_type:"guardian.gate",
    ts:new Date(Date.UTC(2026,11,22,9,i)).toISOString(), message:"Guardian warning",
    node_id:"guardian", payload:{}, ...fields};
}
function attention(events,metadata={}) {
  const chip={};
  return page({liveLastSession:{state:{run_id:"a",stage:"complete",run_metadata:metadata}},
    liveFaultChip:chip,liveEventSources:()=>events, setRuntimeChip:(node,label,cls,title)=>Object.assign(node,{label,cls,title}),
    liveAgentLabel:String});
}

test("older warnings remain actionable beyond the 80-row timeline",()=>{
  const early=warning(1);
  const events=[early,...Array.from({length:161},(_,i)=>warning(i+2,{level:"INFO",event_type:"runtime.tick",message:"ok"}))];
  const actions=[];
  const ctx=attention(events);
  Object.assign(ctx,{
    liveSelectedEventKey:"",selectTimelineEventByKey:key=>{ctx.liveSelectedEventKey=key;},
    setLiveView:view=>{ctx.liveCurrentView=view;},
    recordLiveAttentionAction:async (kind,action,event)=>actions.push([kind,action,event.event_id]),
  });
  assert.equal(ctx.timelineSourceEvents().length,80);
  assert.equal(ctx.liveAttentionCounts().faults,1);
  ctx.handleFaultAction("backend", early.event_id);
  assert.equal(ctx.selectedTimelineEvent(),early);
  assert.equal(ctx.liveCurrentView,"backend");
  ctx.handleFaultAction("read", early.event_id);
  assert.equal(ctx.liveAttentionCounts().faults,0);
  assert.deepEqual(actions,[["fault","backend","event-1"],["fault","read","event-1"]]);
  events.shift();
  assert.equal(ctx.findEventByKey(early.event_id),null);
});

test("report section keyboard selection does not swallow keys from its controls",()=>{
  const start=js.findIndex(line=>line.startsWith('document.addEventListener("keydown"'));
  const block=js.slice(start,js.indexOf("});",start)+1).join("\n");
  let keydown;
  const selected=[];
  vm.runInNewContext(block,{
    document:{addEventListener:(_,callback)=>{keydown=callback;}},
    liveDesignCaptureViewerOpen:false,runLiveKeyboardShortcut:()=>false,selectLiveReportSection:s=>selected.push(s)
  });
  const section={dataset:{reportSectionTitle:"ATT"},hasAttribute:()=>false,
    closest:selector=>selector.startsWith(".live-report-section")?section:null};
  for (const key of ["Enter"," "]) {
    let prevented=false;
    const e={key,target:{closest:section.closest},preventDefault:()=>{prevented=true;}};
    keydown(e);
    assert.equal(prevented,false);
    keydown({...e,target:section});
    assert.equal(prevented,true);
  }
  assert.deepEqual(selected,["ATT","ATT"]);
});

test("two paired Guardian incidents and ten chat warnings retain 12 distinct issues ordered by timestamp",()=>{
  const events=[];
  for(const i of [20,30]){
    events.push(warning(i,{payload:{guardian_gate:{gate_id:"g-"+i,decision:"allow_with_warning"}}}));
    events.push(warning(i+1,{event_type:"incident.recorded",payload:{guardian_gate_id:"g-"+i,
      incident_record:{incident_id:"g-"+i,status:"open",source:"guardian_gate"}}}));
  }
  // Derived transcript messages arrive after newer bus events.
  for(let i=1;i<=10;i++)events.push(warning(i,{event_type:"agent_chat",message:"Vision confidence follow-up",
    payload:{source:"planning_transcript"}}));
  const ctx=attention(events);
  const summary=ctx.runtimeWarningSummary();
  assert.equal(summary.signals,14);
  assert.equal(summary.open,2);
  assert.equal(summary.unknown,10);
  assert.equal(ctx.pendingRuntimeFaults().length,12);
  assert.deepEqual(Array.from(ctx.liveFaultEvents(3),e=>e.event_id),["event-31","event-21","event-10"]);
  assert.equal(ctx.liveAttentionCounts().total,12);
  ctx.updateLiveFaultChip();
  assert.match(ctx.liveFaultChip.title,/14 events/);
  let html=ctx.renderAttentionReportPage();
  assert.match(html,/8 of 12 unread/);
  assert.match(html,/2 open/);
  assert.match(html,/10 unconfirmed/);
  for(const e of ctx.pendingRuntimeFaults().slice(0,8))ctx.liveReadFaultKeys[e.event_id]=true;
  assert.equal(ctx.liveAttentionCounts().total,4);
  assert.equal(ctx.liveFaultEvents().length,12);
  html=ctx.renderAttentionReportPage();
  assert.match(html,/4 of 4 unread/);
  assert.match(html,/8 read/);
  assert.equal(ctx.runtimeWarningSummary().resolved.length,0);
});

test("an older error remains counted beyond the recent cards and reading does not resolve it",()=>{
  const events=[warning(0,{level:"ERROR",event_type:"node.failed",message:"Equipment failure"}),
    ...Array.from({length:15},(_,i)=>warning(i+1))];
  const ctx=attention(events);
  ctx.updateLiveFaultChip();
  assert.match(ctx.liveFaultChip.label,/1 err/);
  assert.match(ctx.liveFaultChip.title,/15 warnings/);
  assert.match(ctx.liveFaultChip.title,/Equipment failure/);
  for(const e of ctx.pendingRuntimeFaults())ctx.liveReadFaultKeys[e.event_id]=true;
  assert.equal(ctx.liveAttentionCounts().total,0);
  ctx.updateLiveFaultChip();
  assert.equal(ctx.liveFaultChip.cls,"error");
  assert.equal(ctx.runtimeWarningSummary().unknown,16);
  assert.match(ctx.renderAttentionReportPage(),/16 read/);
});

test("require an explicit matching resolution and preserve open incidents outside the event window",()=>{
  const alerts=["old","active","wrong","stale"].map((id,i)=>warning(10+i,{event_type:"hardware.alert",
    payload:{hardware_alert:{alert_id:id,lifecycle:"active",blocks_workflow:true}}}));
  const resolved=(i,id,run="a")=>warning(i,{level:"INFO",event_type:"hardware_alert.resolved",run_id:run,
    payload:{alert_id:id}});
  const events=[...alerts,resolved(40,"old"),resolved(41,"wrong","other"),resolved(1,"stale"),
    warning(42,{level:"INFO",event_type:"run_complete",message:"Completed test"}),
    warning(43,{event_type:"incident.recorded",payload:{incident_record:{incident_id:"gate",status:"open"}}})];
  const ctx=attention(events,{incident_records:[{incident_id:"older",status:"open"},{incident_id:"ignored",run_id:"other",status:"open"}]});
  let summary=ctx.runtimeWarningSummary();
  assert.equal(summary.outsideOpen,1);
  assert.equal(summary.open,4);
  assert.deepEqual(Array.from(summary.resolved,e=>e.event_id),["event-10"]);
  assert.equal(ctx.pendingRuntimeFaults().length,4);
  ctx.liveLastSession.state.run_metadata.incident_records.push({incident_id:"gate",status:"resolved",resolved_at:warning(44).ts});
  summary=ctx.runtimeWarningSummary();
  assert.equal(summary.resolved.length,2);
  assert.equal(summary.open,3);
  assert.equal(ctx.pendingRuntimeFaults().length,3);
  assert.match(ctx.renderAttentionReportPage(),/1 open incident record/);
});

test("identity and timestamp are required for snapshot closure and a new fault is independent",()=>{
  const events=["a1","a2","a3"].map((id,i)=>warning(10+i,{event_type:"hardware.alert",
    payload:{hardware_alert:{alert_id:id,lifecycle:"active"}}}));
  const metadata={hardware_alerts:[{alert_id:"a1",lifecycle:"resolved",resolved_at:warning(18).ts},
    {alert_id:"a2",lifecycle:"resolved"}, {alert_id:"a3",lifecycle:"resolved",run_id:"wrong",resolved_at:warning(18).ts}]};
  const ctx=attention(events,metadata);
  assert.equal(ctx.runtimeWarningSummary().resolved.length,1);
  assert.deepEqual(Array.from(ctx.pendingRuntimeFaults(),e=>e.event_id),["event-12","event-11"]);
});

test("a foreign run cannot close or merge with a current incident, and uncertain identities stay visible",()=>{
  const events=[
    warning(1,{event_type:"incident.recorded",payload:{incident_record:{incident_id:"id",source:"guardian_gate",status:"open"}}}),
    warning(2,{event_type:"hardware.alert",payload:{hardware_alert:{alert_id:"id",lifecycle:"active"}}}),
    warning(3,{event_type:"hardware.alert",run_id:"another",payload:{hardware_alert:{alert_id:"different"}}}),
    warning(4,{event_type:"hardware_alert.resolved",level:"INFO",payload:{alert_id:"id",run_id:"another"}}),
    warning(5,{event_type:"incident.recorded",run_id:null,payload:{incident_record:{incident_id:"id",status:"open"}}}),
    warning(6,{event_type:"approval.pending",payload:{approval_id:"hold",requires_human_approval:true}}),
  ];
  const ctx=attention(events,{incident_records:[
    {incident_id:"id",source:"hardware_alert",run_id:"a",status:"resolved",resolved_at:warning(9).ts},
  ]});
  const summary=ctx.runtimeWarningSummary();
  assert.equal(summary.signals,3);
  assert.equal(summary.open,2);
  assert.deepEqual(Array.from(summary.resolved,e=>e.event_id),["event-2"]);
  assert.equal(ctx.liveAttentionCounts().total,2);
});

test("acknowledgement, an older closure and an ambiguous open snapshot do not remove current incidents",()=>{
  const events=[
    warning(1,{event_type:"hardware.alert",payload:{hardware_alert:{alert_id:"printer",lifecycle:"active"}}}),
    warning(2,{event_type:"hardware_alert.resolved",level:"INFO",payload:{alert_id:"printer"}}),
    warning(3,{event_type:"incident.recorded",payload:{incident_record:{incident_id:"gate",status:"open"}}}),
    warning(4,{event_type:"incident.acknowledged",level:"INFO",payload:{incident_id:"gate"}}),
    warning(5,{event_type:"hardware.alert",payload:{hardware_alert:{alert_id:"other",lifecycle:"active"}}}),
  ];
  const ctx=attention(events,{hardware_alerts:[
    {alert_id:"printer",lifecycle:"active",blocks_workflow:true},
    {alert_id:"other",lifecycle:"resolved",resolved_at:warning(1).ts},
  ]});
  const summary=ctx.runtimeWarningSummary();
  assert.equal(summary.open,3);
  assert.equal(summary.resolved.length,0);
});

test("only a matching printer receipt closes a poll group, and a fresh failure returns to the list",()=>{
  const alert=(i,id)=>warning(i,{event_type:"hardware.alert",payload:{workflow:"printer_status_monitor",tool:"printer.status",
    hardware_alert:{alert_id:id,device_id:"printer-a",failure_code:"NO_CONNECTION",lifecycle:"active"}}});
  const events=[alert(1,"a"),alert(2,"b")];
  const metadata={hardware_alert_resolutions:[{run_id:"a",alert_id:"a",created_at:warning(3).ts}]};
  const ctx=attention(events,metadata);
  assert.equal(ctx.runtimeWarningSummary().open,1);
  assert.equal(ctx.pendingRuntimeFaults()[0].event_id,"event-2");
  metadata.hardware_alert_resolutions.push({run_id:"a",alert_id:"b",created_at:warning(4).ts});
  assert.equal(ctx.pendingRuntimeFaults().length,0);
  assert.equal(ctx.runtimeWarningSummary().resolved.length,1);
  events.push(alert(5,"b"));
  assert.equal(ctx.runtimeWarningSummary().open,1);
  assert.equal(ctx.pendingRuntimeFaults()[0].event_id,"event-5");
});

test("the ATT page updates for read flags, new events and resolutions at a fixed buffer length",()=>{
  const events=[warning(11,{event_type:"incident.recorded",
    payload:{incident_record:{incident_id:"one",status:"open"}}})];
  const ctx=attention(events);
  Object.assign(ctx,{liveCurrentView:"report",liveReportPage:"attention",liveSelectedEventKey:"",
    liveSelectedGraphNodeId:"",liveSelectedReportSectionTitle:"",liveLastSyncAt:1,
    liveUtmVerificationSelection:{},liveRunEvents:events,liveRecentEvents:[],planningMessagesCache:[],
    liveGuardianStatusPayload:()=>({})});
  const key=()=>ctx.liveCenterRenderKey();
  const initial=key();
  ctx.liveReadFaultKeys["event-11"]=true;
  const read=key();
  assert.notEqual(read,initial);
  ctx.liveLastSession.state.run_metadata.incident_records=[{
    incident_id:"one",status:"resolved",resolved_at:warning(12).ts}];
  const closed=key();
  assert.notEqual(closed,read);
  events.splice(0,1,warning(13));
  assert.notEqual(key(),closed);
  ctx.liveReportPage="agent";
  const unrelated=key();
  ctx.liveReadFaultKeys["event-13"]=true;
  assert.equal(key(),unrelated);
});

test("a shared gate reference alone does not merge a separate failure or an incomplete incident",()=>{
  const ctx=attention([
    warning(1,{payload:{guardian_gate:{gate_id:"gate-a"}}}),
    warning(2,{event_type:"node.failed",level:"ERROR",payload:{guardian_gate_id:"gate-a"}}),
    warning(3,{event_type:"incident.recorded",payload:{guardian_gate_id:"gate-a",status:"open"}}),
  ]);
  assert.equal(ctx.liveAttentionCounts().errors,1);
  assert.equal(ctx.liveAttentionCounts().total,3);
});

test("sub-millisecond ordering and ambiguous timestamps never let an old receipt close an alert",()=>{
  const ts=n=>"2026-12-22T09:10:00.012"+n+"Z";
  const ctx=attention([
    warning(1,{ts:ts(901),event_type:"hardware.alert",payload:{hardware_alert:{alert_id:"x",lifecycle:"active"}}}),
    warning(2,{ts:ts(822),event_type:"hardware_alert.resolved",level:"INFO",payload:{alert_id:"x"}}),
    warning(3,{ts:ts(804),event_type:"hardware.alert",payload:{hardware_alert:{alert_id:"y",lifecycle:"active"}}}),
    warning(4,{ts:ts(804),event_type:"hardware_alert.resolved",level:"INFO",payload:{alert_id:"y"}}),
    warning(5,{ts:ts(710),event_type:"agent_chat",message:"Vision confidence follow-up"}),
  ]);
  assert.deepEqual(Array.from(ctx.pendingRuntimeFaults(),e=>e.event_id),["event-1","event-3","event-5"]);
});

function gateWarning(id, minute, fields = {}) {
  return {gate_id:id, run_id:"a", experiment_id:"exp", loop_id:0, created_at:warning(minute).ts,
    stage:"runtime", phase:"pre_run", decision:"allow_with_warning", reason_code:"GRAPH_REVIEW_UNVERIFIED",
    ok_for_next_stage:true, alarms:[{severity:"warning",reason_code:"GRAPH_REVIEW_UNVERIFIED"}], ...fields};
}
function warningPair(gate, minute, level="WARNING") {
  const incident = {run_id:"a",incident_id:gate.gate_id,source:"guardian_gate",stage:gate.stage,
    status:"open",created_at:gate.created_at};
  return [warning(minute,{level,payload:{guardian_gate:{gate_id:gate.gate_id}}}),
    warning(minute+1,{level,event_type:"incident.recorded",payload:{guardian_gate_id:gate.gate_id,incident_record:incident}})];
}

test("blocked workcell stays visible while repeated nonblocking pre-run graph notices are folded",()=>{
  const gates=[gateWarning("check1",1),gateWarning("check2",4)];
  const events=gates.flatMap((g,i)=>warningPair(g,1+i*3));
  events.push(warning(9,{event_type:"workcell.held",message:"Admission held",
    payload:{status:"blocked",reason_code:"RS_CLEARANCE_TASK_REQUIRED"}}));
  const ctx=attention(events,{guardian_attention_gates:gates,
    incident_records:events.map(e=>e.payload.incident_record).filter(Boolean)});
  assert.deepEqual(Array.from(ctx.pendingRuntimeFaults(),e=>e.event_id),["event-9"]);
  assert.equal(ctx.liveAttentionCounts().errors,1);
  const html=ctx.renderAttentionReportPage();
  assert.match(html,/RS_CLEARANCE_TASK_REQUIRED/);
  assert.match(html,/<details[^>]*>\s*<summary>[^<]*2[^<]*<\/summary>/);
  assert.match(html,/GRAPH_REVIEW_UNVERIFIED/);
  assert.equal(ctx.runtimeWarningSummary().outsideOpen,0);
  assert.equal(ctx.runtimeWarningSummary().resolved.length,0);
  assert.equal(events.length,5);
});

test("never demote mixed, blocking, uncertain, foreign, or actionable warnings",()=>{
  for(const variation of [{decision:"block"}, {ok_for_next_stage:false}, {phase:"post"}, {run_id:"other"},
    {reason_code:"RESULT_NOT_OK"}, {alarms:[]}, {alarms:[{reason_code:"DEVICE_FAILURE",severity:"warning"}]},
    {alarms:[{reason_code:"GRAPH_REVIEW_UNVERIFIED",severity:"blocking"}]}]){
    const gate=gateWarning("g",2,variation);
    const ctx=attention(warningPair(gate,2),{guardian_gates:[gate]});
    assert.equal(ctx.pendingRuntimeFaults().length,1, JSON.stringify(variation));
  }
  const gate=gateWarning("g",2);
  assert.equal(attention(warningPair(gate,2,"ERROR"),{guardian_gates:[gate]}).pendingRuntimeFaults().length,1);
});

test("an open Guardian incident retires only with a matching later passing gate and scope",()=>{
  const blocked=gateWarning("pickup",1,{decision:"block",phase:"post",stage:"manipulation",
    reason_code:"AGENT_RESULT_FAILED",ok_for_next_stage:false, audit_log:{lifecycle:"resolved",resolved_by:"placed",resolved_at:warning(9).ts}});
  const passed=gateWarning("placed",8,{phase:"post",stage:"vision",decision:"allow",reason_code:"OK",alarms:[]});
  const events=warningPair(blocked,1,"ERROR");
  events.push(warning(3,{event_type:"stage_transition",payload:{status:"blocked",guardian_gate:{gate_id:"pickup"}}}));
  const metadata={guardian_attention_gates:[blocked],guardian_gates:[passed],incident_records:[events[1].payload.incident_record]};
  const ctx=attention(events,metadata);
  const summary=ctx.runtimeWarningSummary();
  assert.equal(summary.open+summary.outsideOpen+summary.unknown,0);
  assert.equal(summary.resolved.length,1);
  assert.equal(summary.resolved[0].warningEvents,3);
  assert.equal(metadata.incident_records[0].status,"open");
  for(const change of [{gate_id:"other"},{decision:"block"},{loop_id:1},{experiment_id:"other"},{run_id:"other"},
    {ok_for_next_stage:false},{created_at:warning(0).ts}]){
    metadata.guardian_gates=[{...passed,...change}];
    assert.ok(ctx.pendingRuntimeFaults().length>0,JSON.stringify(change));
  }
  metadata.guardian_gates=[passed];
  events.push(warning(11,{level:"ERROR",event_type:"incident.recorded",payload:events[1].payload}));
  assert.equal(ctx.pendingRuntimeFaults()[0].event_id,"event-11");
});

test("current workcell hold remains visible when the bounded event list rotates",()=>{
  const workcell={id:"ticket",run_id:"a",stage:"manipulation",status:"held",reason:"MISSING_TASK",at:warning(2).ts};
  const ctx=attention([],{workcell});
  assert.match(ctx.renderAttentionReportPage(),/MISSING_TASK/);
  assert.equal(ctx.liveAttentionCounts().errors,1);
  workcell.run_id="other";
  assert.equal(ctx.liveAttentionCounts().total,0);
});

test("a gate resolution must not close an unrelated incident using the same identifier",()=>{
  const blocked=gateWarning("pickup",1,{decision:"block",phase:"post",stage:"manipulation",
    reason_code:"AGENT_RESULT_FAILED",ok_for_next_stage:false,audit_log:{lifecycle:"resolved",resolved_by:"done",resolved_at:warning(6).ts}});
  const passed=gateWarning("done",5,{decision:"allow",stage:"vision",phase:"post",reason_code:"OK"});
  const events=warningPair(blocked,1,"ERROR");
  events.push(warning(3,{level:"ERROR",event_type:"incident.recorded",
    payload:{incident_record:{incident_id:"pickup",source:"operator",status:"open"}}}));
  const ctx=attention(events,{guardian_gates:[blocked,passed],incident_records:[events[1].payload.incident_record]});
  assert.equal(ctx.pendingRuntimeFaults().length,1);
  assert.equal(ctx.pendingRuntimeFaults()[0].event_id,"event-3");
});

test("an advisory that predates the event window stays in the expandable history",()=>{
  const gate=gateWarning("before-window",1);
  const ctx=attention([],{guardian_attention_gates:[gate],
    incident_records:[warningPair(gate,1)[1].payload.incident_record]});
  assert.match(ctx.renderAttentionReportPage(),/GRAPH_REVIEW_UNVERIFIED/);
  assert.equal(ctx.pendingRuntimeFaults().length,0);
  assert.equal(ctx.runtimeWarningSummary().outsideOpen,0);
});

test("an incident for a different stage cannot be demoted by a shared graph warning ID",()=>{
  const gate=gateWarning("key",1);
  const events=warningPair(gate,1);
  events[1].payload.incident_record.stage="equipment";
  const ctx=attention(events,{guardian_gates:[gate]});
  assert.ok(ctx.pendingRuntimeFaults().some(e=>e.event_id==="event-2"));
});

test("the current workcell error remains the first unread fault after later warnings",()=>{
  const workcell={id:"ticket",run_id:"a",stage:"manipulation",status:"held",reason:"TASK_REQUIRED",at:warning(2).ts};
  const ctx=attention([warning(2,{event_type:"workcell.held",message:"TASK_REQUIRED",payload:{status:"blocked"}}),
    ...Array.from({length:10},(_,i)=>warning(i+3))],{workcell});
  assert.equal(ctx.pendingRuntimeFaults()[0].event_id,"event-2");
  assert.match(ctx.renderAttentionReportPage(),/TASK_REQUIRED/);
  assert.equal(ctx.liveAttentionCounts().faults,11);
});

test("Attention folds prior hardware incidents into their alerts and keeps the severity",()=>{
  const incident = {run_id:"a",source:"hardware_alert",incident_id:"balance",status:"open"};
  const alert = {run_id:"a",alert_id:"balance",severity:"critical",lifecycle:"active",message:"Balance offline"};
  const events=[];
  const ctx=attention(events,{attention_history:{
    incident_records:[incident,{...incident,run_id:"b",incident_id:"other"}],hardware_alerts:[alert]}});
  const summary=ctx.runtimeWarningSummary();
  assert.equal(summary.outsideOpen,1);
  assert.equal(summary.outside[0].message,alert.message);
  assert.equal(ctx.eventTimelineKind(summary.outside[0]),"error");
  events.push(warning(1,{event_type:"hardware.alert",level:"INFO",payload:{hardware_alert:alert}}));
  assert.equal(ctx.runtimeWarningSummary().outsideOpen,0);
  assert.equal(ctx.runtimeWarningSummary().open,1);
});

test("the decision register counts decisions once across approvals, stages and live updates",()=>{
  const ticket={run_id:"a",approval_id:"one",stage:"equipment",status:"pending"};
  const route={decision_id:"route",decision:"route_next",stage:"equipment",loop_id:1};
  const ctx=attention([],{
    runtime_approvals:{one:ticket},
    orchestrator_decision_register:[route,route,{...route,loop_id:2},{...route,loop_id:3,run_id:"b"}],
    vision_decision_register:[{decision_id:"frame",status:"blocked",rationale:"Frame missing"}]
  });
  const report={state:ctx.liveLastSession.state,events:[warning(2,{event_type:"runtime.tick",level:"INFO"})]};
  ctx.liveApprovals={pending:[ticket,ticket],resolved:[]};
  const rows=[];
  assert.deepEqual({...ctx.decisionRegisterCounts(report,rows)},{pending:1,approved:0,blocked:1,info:2});
  assert.equal(rows[0].kind,"pending");
  assert.equal(rows.find(row=>row.owner==="vision").reason,"Frame missing");
  assert.equal(ctx.reviewApprovals().pending.length,1);
  ctx.liveApprovals.resolved.push({...ticket,status:"approved"});
  assert.equal(ctx.reviewApprovals().pending.length,0);
  assert.deepEqual({...ctx.decisionRegisterCounts(report)},{pending:0,approved:1,blocked:1,info:2});
});

test("permitted stage notices and supervisor feedback remain in the register without alarm badges",()=>{
  const gate=gateWarning("vision",1,{stage:"vision",phase:"post",reason_code:"VISION_CONFIDENCE_LOW",
    alarms:[{severity:"warning",reason_code:"VISION_CONFIDENCE_LOW"},{severity:"warning",reason_code:"WARN"}]});
  const events=warningPair(gate,1);
  const incident=events[1].payload.incident_record;
  const msg={message_id:"m1",role:"orchestrator",model:"orchestrator_supervisor",message_type:"warning",
    ok:true,severity:"warning",requires_response:false,content:"Vision confidence follow-up",timestamp:warning(3).ts};
  events.push(warning(3,{event_type:"agent_chat",message:msg.content,payload:{planning_message:msg}}));
  const ctx=attention(events,{guardian_attention_gates:[gate],attention_history:{incident_records:[incident]}});
  Object.assign(ctx,{LIVE_AGENTS:[{id:"vision"},{id:"orchestrator"}],currentRunEventSources:()=>events,
    eventAgentId:()=>"vision",agentIdFromMessage:()=>"orchestrator",isChatSurfaceMessage:()=>true,
    isOperatorPlanningMessage:()=>false,isPlanningSystemMessage:()=>false});
  ctx.liveLastSession.messages=[msg];
  const entries=[];
  const receipt=warning(4,{event_type:"planning_orchestrator_followup",payload:{latest:msg}});
  const report={state:ctx.liveLastSession.state,events:[...events,receipt]};
  assert.equal(ctx.decisionRegisterCounts(report,entries).info,2);
  assert.equal(entries.find(row=>row.owner==="orchestrator").reason,msg.content);
  assert.equal(entries.find(row=>row.owner==="guardian").reason,gate.reason_code);
  assert.equal(ctx.liveAttentionCounts().total,0);
  assert.equal(ctx.runtimeWarningSummary().signals,0);
  assert.equal(ctx.isLiveUnreadChatMessage(msg),false);
  assert.deepEqual({...ctx.liveNotificationCountsByAgent()},{vision:0,orchestrator:0});
  assert.equal(ctx.timelineSourceEvents().length,3);
  ctx.updateLiveFaultChip();
  assert.equal(ctx.liveFaultChip.cls,"idle");
  events.length=0;
  assert.equal(ctx.runtimeWarningSummary().outsideOpen,0);
  assert.equal(incident.status,"open");
  incident.requires_ack=true;
  assert.equal(ctx.runtimeWarningSummary().outsideOpen,1);
});

test("an error, blocking signal or requested operator action takes precedence over permission to continue",()=>{
  const gate=gateWarning("v",1,{stage:"vision",phase:"post",reason_code:"WARN",alarms:[{severity:"warning"}]});
  for (const change of [{ok_for_next_stage:false},{requires_ack:true},{blocks_workflow:true},
      {requires_response:true},{alarms:[{severity:"warning"},{severity:"error"}]}]) {
    assert.equal(attention(warningPair(gate,1),{guardian_gates:[{...gate,...change}]}).liveAttentionCounts().faults,1);
  }
  const pair=warningPair(gate,1);
  pair[0].payload.guardian_gate=gate;
  assert.equal(attention(pair).liveAttentionCounts().faults,0);
  pair[1].payload.incident_record.requires_ack=true;
  assert.equal(attention(pair).liveAttentionCounts().faults,1);
  const msg={role:"orchestrator",model:"orchestrator_supervisor",message_type:"warning",severity:"warning",
    ok:true,requires_response:false};
  for (const change of [{ok:false},{requires_response:true},{requires_response:undefined},{requires_connection_info:true}]) {
    assert.equal(attention([]).isSupervisorNotice({...msg,...change}),false);
  }
  const error=warning(3,{level:"ERROR",event_type:"agent_chat",payload:{planning_message:msg}});
  assert.equal(attention([error]).liveAttentionCounts().errors,1);
});
