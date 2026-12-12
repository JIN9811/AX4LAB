const {test}=require("node:test");
const assert=require("node:assert/strict");
const view=require("../../web/static/live_presentation.js");
const load=()=>require("../../web/static/live_cards.js");

test("Print Connection Test remains a scoped one-shot when the camera card is hidden",async()=>{
  const s={state:{run_id:"run",run_metadata:{live_presentation_id:"d",live_presentation_facts:{"printer.available":true}}}};
  const layout={schema:"live.presentation.v1",source:"run",run_id:"run",layout_digest:"d",
    facts:{"printer.physical":true},canvas:{pages:{specimen:[{id:"print_monitor",hidden:true}]}},
    owners:[{id:"specimen",live_version:1,slots:[
      {id:"print_monitor",subscriptions:["printer.monitor"]},{id:"print_connection",when:{fact:"printer.physical",equals:true}}]}]};
  view.sync(s,layout);
  const calls=[],applied=[];
  const ctx={window:{AX4LABLivePresentation:view},liveLastSession:s,liveSelectedAgent:"specimen",
    liveCurrentView:"report",liveReportPage:"agent",livePrinterMonitorInFlight:null,
    livePrinterMonitorLastRefresh:0,liveCurrentRunId:()=>s.state.run_id,
    applyLivePrinterMonitorStatus(){},renderLiveRuntime(){},setChatStatus(){},
    fetchJsonOrThrowWithTimeout:async url=>{calls.push(url);return {ok:true}},
    applyPrinterMonitorSnapshotResult:r=>applied.push(r)};
  const source=require("node:fs").readFileSync("web/static/planning.js","utf8").split("\n");
  for(const name of ["runSpecimenConnectionTest","refreshLivePrinterMonitorStatus"]) {
    const i=source.findIndex(l=>l.startsWith("async function "+name+"("));
    require("node:vm").runInNewContext(source.slice(i,source.indexOf("}",i)+1).join("\n"),ctx);
  }
  try {
    await ctx.refreshLivePrinterMonitorStatus(s,{force:true});
    assert.deepEqual(calls,[]);
    await ctx.runSpecimenConnectionTest();
    assert.deepEqual(calls,["/api/printer/status?mode=live&emit=1"]);
    assert.deepEqual(applied,[{ok:true}]);
    const late=ctx.runSpecimenConnectionTest();
    s.state.run_id="second";
    await late;
    s.state.run_id="run";
    ctx.window.AX4LABReplay=true;
    await ctx.runSpecimenConnectionTest();
    ctx.window.AX4LABReplay=false;
    layout.facts["printer.physical"]=false;
    await ctx.runSpecimenConnectionTest();
    assert.equal(calls.length,2);
    assert.equal(applied.length,1);
  } finally {view.sync(null,null);}
});

test("switching to a run with no visible robot mounts leaves no targets for old telemetry",()=>{
  const window={AX4LABLivePresentation:view};
  const src=require("node:fs").readFileSync("agents/manipulation/frontend/live_report.js","utf8");
  require("node:vm").runInNewContext(src,{window});
  const report=window.AX4LABManipulationUI.createFrontend({
    escapeHtml:String, renderDashboardCard:(title,body)=>title+body,
  });
  function render(run, hidden) {
    const slots=["robot_pose","tracking"].map(id=>({id,subscriptions:["robot.telemetry"]}));
    view.sync({state:{run_id:run,run_metadata:{live_presentation_id:run,
      live_presentation_facts:{"motion.available":true}}}},
      {schema:"live.presentation.v1",source:"run",run_id:run,layout_digest:run,fields:[],
       owners:[{id:"manipulation",live_version:1,slots}],
       canvas:{pages:{manipulation:hidden.map(id=>({id,hidden:true}))}}});
    return report.renderDashboard({});
  }
  try {
    assert.match(render("A",["robot_pose"]),/data-atr-runtime-interlocks/);
    const offline=render("B",["robot_pose","tracking"]);
    assert.match(offline,/Interlocks/);
    assert.doesNotMatch(offline,/data-atr-|data-utm-clear-verification-step/);
    assert.match(offline,/telemetry unavailable/i);
    assert.match(render("C",[]),/data-atr-runtime-interlocks/);
  } finally {view.sync(null,null);}
});

test("hidden monitors cannot keep a feed open, sibling viewers still can",()=>{
  const session={state:{run_id:"run",run_metadata:{live_presentation_id:"snap",
    live_presentation_facts:{"robot.telemetry":true,"motion.available":true}}}};
  const layout={schema:"live.presentation.v1",source:"run",run_id:"run",layout_digest:"snap",
    owners:[{id:"manipulation",live_version:1,slots:[
      {id:"robot_pose",subscriptions:["robot.telemetry"]},{id:"tracking",subscriptions:["robot.telemetry"]}]}]};
  const demand=()=>view.demand(layout,session,"manipulation","robot.telemetry",true);
  assert.equal(demand(),true);
  const rows=[{id:"robot_pose",hidden:true}];
  layout.canvas={version:1,pages:{manipulation:rows}};
  assert.equal(demand(),true);
  rows.push({id:"tracking",hidden:true});
  assert.equal(demand(),false);
});

test("the manager and Live preserve fixed positions, pending slots and unknown cards",()=>{
  const cards=load(), list=["contract","audit","space","comparison","new"].map(id=>({id}));
  const rows=[{id:"comparison"},{id:"space",hidden:true},{id:"contract"}];
  assert.deepEqual(cards.arrange(list,rows).map(c=>c.id),["comparison","audit","space","contract","new"]);
  assert.deepEqual(cards.arrange(list,[]),list);
  assert.deepEqual(cards.arrange(list.slice(0,3),rows).map(c=>c.id),["space","audit","contract"]);
});

test("a display label never becomes HTML, or the key used by report evidence",()=>{
  const cards=load();
  const html=cards.shell({title:"<img src=x>",body:"<strong>measured</strong>",id:"metrics",
    span:7,density:"compact",attributes:'data-report-section-key="native_key"'});
  assert.match(html,/&lt;img src=x&gt;/);
  assert.doesNotMatch(html,/<img/);
  assert.match(html,/data-report-section-key="native_key"/);
  assert.match(html,/data-canvas-id="metrics"/);
  assert.match(html,/ar-span-7/);
  assert.match(html,/<strong>measured<\/strong>/);
});
