const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const js = require("node:fs").readFileSync("web/static/planning.js","utf8").split("\n");
function page(overrides = {}) {
  const ctx = vm.createContext({
    liveLastSession: {state: {run_id: "a", loop_count: 0}}, liveLastSnapshot: {},
    liveRunArtifacts: [], liveApprovals: {pending: []}, liveGuardianStatus: null,
    liveDetailVersion: 0, liveSelectedAgent: "analysis", liveAgentLabel: s=>s,
    liveGraphPayload: null, liveSyncState: "ok", liveFaultChip: {},
    syncOperatorReportStateFromEvents() {}, normalizedLiveApprovals: x=>x, normalizeGuardianStatusPayload: x=>x,
    renderLiveRuntime() {}, resetLiveEmergencyStopArm() {}, recordLiveIntentEvent: async()=>{},
    isResolvedEmergencyLifecycleEvent: ()=>false, isAgentQuestionEvent: ()=>false,
    ...overrides
  });
  for (const name of ["liveCurrentRunId","liveScopeKey","liveGraphBinding","refreshLiveGraphPayload",
      "refreshLiveRunDetails","firstPendingApproval","runLiveQuickAction","liveEmergencyEndpoint",
      "confirmOrRequestLiveEmergencyStop","timelineSourceEvents","eventPayload","eventTimelineKind",
      "eventRequiresOperatorInput","isRuntimeFaultEvent","liveFaultEvents","updateLiveFaultChip"]) {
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
  const ctx = page({liveEventSources:()=>events});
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
