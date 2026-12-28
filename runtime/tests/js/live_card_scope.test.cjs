"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const source = require("node:fs").readFileSync(require.resolve("../../web/static/planning.js"), "utf8");
const cards = require("../../web/static/live_cards.js");
const inspector = require("../../web/static/live_card_inspector.js");
const model = require("../../web/static/equipment_agentic_task_model.js");

function host(names, bindings = {}) {
  const env = vm.createContext({AX4LABLiveCards: cards, ATREquipmentAgenticTaskModel: model, ...bindings});
  env.window = env;
  for (const name of names) {
    const start = source.indexOf("function " + name + "(");
    assert.notEqual(start, -1);
    vm.runInContext(source.slice(start, source.indexOf("\n}", start) + 2), env);
  }
  return env;
}

const spec = {specimen_id:"part-b"};
const state = {stage:"equipment", run_id:"R", loop_count:1, current_experiment_spec:spec};

test("current cards omit mismatched nested readings without deleting run history", () => {
  const metadata = {
    latest_design_agent_report:{run_id:"previous"},
    last_stage_payload:{data:{equipment_result:{specimen_id:"part-a"}, equipment_report:{loop_id:1}}},
    fabrication_report:{digital_thread:{specimen_id:"part-a"}},
    vision_signal:{loop_id:0},
    trials:[{specimen_id:"part-a"}]
  };
  const session = {...state, run_metadata:metadata, rs_workcell:{specimen:"part-a",placed:true}};
  const view = cards.reportState(session);
  assert.deepEqual(view.run_metadata,{trials:metadata.trials,last_stage_payload:{data:{equipment_report:{loop_id:1}}}});
  assert.equal(view.rs_workcell,null);
  assert.equal(session.rs_workcell.placed,true);
  assert.equal(metadata.last_stage_payload.data.equipment_result.specimen_id,"part-a");
  assert.equal(cards.reportState(view),view);
  assert.equal(cards.currentRecord(state,{loop_id:"loop-0",...spec}),false);
  assert.equal(cards.currentRecord({...state,stage:"complete"},{loop_id:0,...spec}),true);
  assert.equal(cards.currentRecord(state,{}),true);
});

test("expanded activity and pinned analysis do not mix specimens", () => {
  const report = {spec, events:[
    {message:"old event",payload:{data:{loop_id:0}}},
    {message:"other event",payload:{specimen_id:"part-a"}},
    {message:"new event",payload:{...spec,loop_id:1}}
  ]};
  const html = inspector.render({state,report,agent:"analysis"},"metrics");
  assert.match(html,/new event/);
  assert.doesNotMatch(html,/old event|other event/);
  const pinned = inspector.render({state,report,agent:"analysis",archiveCycle:1},"metrics");
  assert.match(pinned,/Archived cycle/);
  assert.doesNotMatch(pinned,/part-b|new event/);
});

test("equipment keeps current terminal evidence but discards a prior specimen in this run", () => {
  const env=host(["equipmentCycleContext"], {liveCurrentRunId:()=>"R"});
  const workflow_agentic_task={task_id:"compression",specimen_id:"part-a",block_order:["start_test"]};
  const flow={run_id:"R",workflow_agentic_task,terminal:"__complete__",
    transitions:[{block_id:"start_test",phase:"skill",outcome:"completed"}]};
  const ctx={report:{state,spec},skillFlowExecution:flow,canonicalExecution:flow};
  assert.equal(env.equipmentCycleContext(ctx).available,false);
  workflow_agentic_task.specimen_id="part-b";
  assert.equal(model.progressSteps(env.equipmentCycleContext(ctx))[0].status,"complete");
});

test("idle progress follows the selected pickup mode, and an observation request is not a capture", () => {
  const env=host(["specimenAgenticProgressSteps","derivedVisionProgressSteps"], {
    specimenCurrentPrintProgressStatus:()=>"pending",specimenCurrentAutoejectionProgressStatus:()=>"pending"
  });
  const ctx={state:{stage:"idle"},thread:{},spec:{},spcReadiness:{},gcodeValidation:{},printReadiness:{}};
  assert.equal(env.specimenAgenticProgressSteps(ctx).at(-1).id,"auto_ejection");
  const steps=env.specimenAgenticProgressSteps({...ctx,robotPickup:true});
  assert.equal(steps.at(-1).id,"mtc_pickup");
  assert.ok(steps.every(step=>step.status==="waiting"));
  const stages=observation=>env.derivedVisionProgressSteps({}, {}, {}, {data_url:"preview"}, {observation});
  assert.equal(stages("requested")[0].status,"waiting");
  assert.equal(stages("executed")[0].status,"complete");
  assert.equal(stages("executed")[1].status,"waiting");
});

test("queue status repaints without another event and leaves optimizer telemetry out of the key", () => {
  const q={items:[{ordinal:1,status:"printing",specimen_id:"part-b"}]};
  const before=cards.queueKey(q);
  q.items[0].stage_times={design:50};
  assert.equal(cards.queueKey(q),before);
  q.items[0].status="testing";
  assert.notEqual(cards.queueKey(q),before);
});

test("printer job progress follows the current job, including shared filename prefixes", () => {
  const env=host(["specimenFirstValue","normalizeSpecimenPrinterJobName","specimenMonitorMatchesCurrentJob"]);
  const ctx={specimenResult:{},spec:{specimen_id:"specimen-1"},thread:{},screen:{},printerStatus:{},
    progressPanel:{job_name:"specimen-10.gcode.3mf"}};
  assert.equal(env.specimenMonitorMatchesCurrentJob(ctx),false);
  ctx.progressPanel.job_name="specimen-1_PLA.gcode.3mf";
  assert.equal(env.specimenMonitorMatchesCurrentJob(ctx),true);
  ctx.thread.printer_job_id="new-job";
  ctx.progressPanel.job_id="earlier-job";
  assert.equal(env.specimenMonitorMatchesCurrentJob(ctx),false);
  ctx.progressPanel.job_id="new-job";
  assert.equal(env.specimenMonitorMatchesCurrentJob(ctx),true);
});

test("the run file summary excludes internal locks without modifying the inventory", () => {
  const files=[{path:".experimental_setup.lock"},{name:"experimental_setup.json"},{name:"prior.csv", run_id:"previous"}];
  const env=host(["liveReportRunFiles"],{liveRunArtifacts:files});
  assert.deepEqual(env.liveReportRunFiles("R"),[files[1]]);
  assert.equal(files.length,3);
});
