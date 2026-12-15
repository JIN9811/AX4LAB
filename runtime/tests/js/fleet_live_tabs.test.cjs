const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const devices = fs.readFileSync("web/static/experiment_devices.js", "utf8");
const planning = fs.readFileSync("web/static/planning.js", "utf8");

const rows = [
  {profile_id:"p-left", label:"X2D", enabled:true, station:"printer_left"},
  {profile_id:"p-right", label:"X2D", enabled:true, station:"printer_right"},
  {profile_id:"observer", label:"450 <desk>", enabled:false, read_only:true},
];

function fixture() {
  const calls = [];
  const ctx = vm.createContext({
    window: {addEventListener() {}}, document: {addEventListener() {}, getElementById() {}},
    fetch: async (url, options) => {
      calls.push([url,options.method || "GET"]);
      return {ok:true, json:async () => ({active_profile_id:"p-left", available_printers:rows})};
    },
    liveLastSession: {state:{run_id:"run",run_metadata:{specimen_result:{
      device_assignment:{printer_profile_id:"p-right"}}}}},
    liveCurrentRunId: () => "run", livePrinterMonitorInFlight:null, livePrinterMonitorLastRefresh:0,
    livePrinterVideoStatusInFlight:null, livePrinterMonitorOverride:null, livePrinterMonitorEvent:null,
    timelineSourceEvents: () => [], eventPayload: event => event.payload,
    eventMatchesCurrentRun: () => true, eventTimestampMs: event => event.ts,
    applied: [], renderLiveRuntime(){},
  });
  ctx.applyLivePrinterMonitorStatus = status => ctx.applied.push(status);
  vm.runInContext(devices, ctx);
  for (const name of ["latestPrinterMonitorEvent", "refreshLivePrinterMonitorStatus", "refreshLivePrinterVideoStatus",
                      "printerVideoCameraPanel"]) {
    const start = planning.search(new RegExp("(?:async )?function " + name + "\\("));
    vm.runInContext(planning.slice(start, planning.indexOf("\n}", start) + 2), ctx);
  }
  return {ctx, calls, fleet:ctx.window.AXPrinterFleet, state:ctx.liveLastSession.state};
}

test("main and Live views distinguish duplicate names, keep observer non-actuating and link by ID", async () => {
  const {fleet, state, calls} = fixture();
  await fleet.load();
  const main = fleet.tabs("dashboard");
  assert.match(main, /X2D · …p-left/);
  assert.match(main, /X2D · …-right/);
  assert.match(main, /450 &lt;desk&gt;/);
  assert.match(main, /href="\/printer\?profile_id=p-left"/);
  assert.equal(fleet.primary(state), "p-right");
  assert.match(fleet.tabs("live",state), /href="\/printer\?profile_id=p-right"/);
  fleet.select("observer", state);
  assert.equal(fleet.primary(state), "p-right");
  const observer = fleet.tabs("live",state);
  assert.match(observer, /Read only/);
  assert.match(observer, /href="\/printer\?profile_id=observer"/);
  assert.equal(fleet.secondary(state), true);
  assert.equal(fleet.secondary({...state, run_id:"another"}), false);
  assert.deepEqual(calls, [["/api/printer/fleet","GET"]]);
});

test("only the assigned printer contributes telemetry even when another has newer data", () => {
  const {ctx} = fixture();
  const event = (id,ts) => ({ts,payload:{tool:"printer.status",monitor_snapshot:{selected_printer:{profile_id:id}}}});
  const assigned = event("p-right", 1);
  ctx.timelineSourceEvents = () => [assigned, event("p-left", 2), event(null, 3)];
  assert.equal(ctx.latestPrinterMonitorEvent(), assigned);
  ctx.livePrinterVideoOverride = {cameraPanel:{proxy_url:"wrong"},result:{selected_printer:{profile_id:"p-left"}}};
  assert.equal(ctx.printerVideoCameraPanel({proxy_url:"right"}).proxy_url, "right");
});

test("status and video require matching identities, and another tab cannot start new requests", async () => {
  const {ctx, fleet, state} = fixture();
  await fleet.load();
  const calls = [];
  ctx.fetchJsonOrThrowWithTimeout = async url => {
    calls.push(url);
    return {ok:true,selected_printer:{profile_id:"p-left"}};
  };
  assert.equal(await ctx.refreshLivePrinterMonitorStatus(), null);
  assert.equal(await ctx.refreshLivePrinterVideoStatus(), null);
  assert.equal(ctx.applied.length,0);
  fleet.select("observer",state);
  await ctx.refreshLivePrinterMonitorStatus(ctx.liveLastSession,{force:true});
  await ctx.refreshLivePrinterVideoStatus();
  assert.deepEqual(calls, ["/api/printer/status?mode=live&emit=1&profile_id=p-right",
                          "/api/printer/video-status?assigned=1&profile_id=p-right"]);
});

test("Live SPC alternate tab replaces assigned video and report with only its own queue", async () => {
  const {ctx, fleet, state} = fixture();
  await fleet.load();
  state.specimen_pipeline = {items:[{printer:"p-left",ordinal:5,status:"ready"},
                                   {printer:"p-right",ordinal:6,status:"printing"}]};
  Object.assign(ctx, {
    liveReportPanel:{dataset:{},addEventListener(){}},liveSelectedAgent:"specimen",liveReportPage:"agent",
    liveCurrentView:"report",liveLastSnapshot:{},liveSpecimenVideoPlaying:true,
    selectedReportModel: session => ({state:session.state}),liveAgentLabel:String,liveRunningFlag:()=>false,
    eventStatusForAgent:()=>"idle", renderLiveReportToolbar(){}, updateLiveReportPanel(html){ctx.html=html;return {};},
    renderLiveDashboardReportSections:()=>'<img src="right-stream">', renderPinnedFindings:()=>"",
    renderPinnedFindingComparison:()=>"", applyUtmClearCompletionVerification(){},hydrateDesignCaptureCanvases(){},
    attendLatestGeneratedSpecimen(){},renderDesignCaptureViewerOverlay(){},renderSpecimenProgressDetailOverlay(){},
    hydrateKnowledgeActivityChart(){}, stopSpecimenVideoPlayback(){ctx.liveSpecimenVideoPlaying=false;},
    escapeHtml:String,renderDashboardCard:(title,body)=>title+body,
  });
  const start = planning.indexOf("function renderReportPanel(");
  vm.runInContext(planning.slice(start, planning.indexOf("\n}",start)+2),ctx);
  ctx.renderReportPanel(ctx.liveLastSession);
  assert.match(ctx.html, /right-stream/);
  fleet.select("p-left",state);
  ctx.renderReportPanel(ctx.liveLastSession);
  assert.match(ctx.html, /#5 · ready/);
  assert.doesNotMatch(ctx.html, /right-stream|#6 · printing/);
  assert.equal(ctx.liveSpecimenVideoPlaying,false);
  ctx.window.AX4LABReplay = {};
  ctx.renderReportPanel(ctx.liveLastSession);
  assert.doesNotMatch(ctx.html, /data-printer-workspace/);
});

test("a stale assignment cannot turn an observer into the monitored runtime printer", async () => {
  const {ctx,fleet,state} = fixture();
  await fleet.load();
  state.run_metadata.specimen_result.device_assignment.printer_profile_id = "observer";
  let calls = 0;
  ctx.fetchJsonOrThrowWithTimeout = async () => { calls++; };
  await ctx.refreshLivePrinterMonitorStatus();
  await ctx.refreshLivePrinterVideoStatus();
  assert.equal(calls, 0);
  assert.equal(fleet.secondary(state), true);
});

test("a pending response from a previous live assignment cannot update the new view", async () => {
  const {ctx,fleet,state} = fixture();
  await fleet.load();
  const pending = [];
  ctx.fetchJsonOrThrowWithTimeout = () => new Promise(resolve => pending.push(resolve));
  const first = ctx.refreshLivePrinterMonitorStatus();
  const second = ctx.refreshLivePrinterVideoStatus();
  assert.equal(pending.length, 2);
  state.run_metadata.specimen_result.device_assignment.printer_profile_id = "p-left";
  pending.forEach(resolve => resolve({ok:true,selected_printer:{profile_id:"p-right"}}));
  assert.equal(await first,null);
  assert.equal(await second,null);
  assert.equal(ctx.applied.length,0);
});

test("clicking and keyboard navigation change only the linked workspace", async () => {
  const {fleet,calls} = fixture();
  const events = {};
  let html;
  const host = {addEventListener:(type, handler) => {events[type] = handler;}, querySelector:()=>null};
  fleet.mount(host, () => null, () => {html=fleet.tabs("dashboard");});
  await fleet.load();
  const target = {closest:() => ({dataset:{printerId:"p-right"}})};
  events.click({type:"click",target});
  assert.match(html,/href="\/printer\?profile_id=p-right"/);
  events.keydown({type:"keydown",target,key:"ArrowRight",preventDefault(){}});
  assert.match(html,/href="\/printer\?profile_id=observer"/);
  assert.equal(fleet.primary(),"p-left");
  assert.deepEqual(calls,[["/api/printer/fleet","GET"]]);
});
