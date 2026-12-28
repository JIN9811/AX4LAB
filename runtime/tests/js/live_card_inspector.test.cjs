const test = require("node:test");
const assert = require("node:assert/strict");
const {render} = require("../../web/static/live_card_inspector.js");

test("expanded workcell uses registered stations and task revisions, including zero", () => {
  const setup = {printers:[
    {label:"Left",station:"printer_left"},{label:"Right",station:"printer_right"},
    {label:"Disabled",enabled:false}
  ], candidates:[{id:"right-move",revision:0,pickup:"printer_right"},{id:"left-move",revision:4,pickup:"printer_left"}],
  utm:"QM100T",scaleConnected:false,removal:"clear",clearance:2};
  const html = render({report:{rsSelected:setup}},"workcell_setup");
  assert.match(html,/Left.*left-move · v4.*Right.*right-move · v0/);
  assert.match(html,/QM100T.*Check CAS.*clear · v2/);
  assert.doesNotMatch(html,/Disabled/);
});

test("expanded records respect run, cycle, specimen, missing evidence and alternate printer", () => {
  const ctx = {agent:"equipment",state:{run_id:"r",loop_count:1},report:{spec:{specimen_id:"s"}},
    record:{run_id:"r",loop_id:1,specimen_id:"s",step_trace:[{step:"start-pump",status:"ok"}]}};
  assert.match(render(ctx,"program"),/start-pump/);
  for (const diff of [{run_id:"x"},{loop_id:0},{specimen_id:"other"}]) {
    assert.doesNotMatch(render({...ctx,record:{...ctx.record,...diff}},"program"),/start-pump/);
  }
  assert.doesNotMatch(render(ctx,"program",[],true),/start-pump/);
  assert.doesNotMatch(render({...ctx,printer:{label:"other"}},"program"),/start-pump/);
  assert.doesNotMatch(render({agent:"equipment",state:{stage:"idle"},
    profile:{rows:[["bridge","- / unknown"],["screen","0\/0 passed"]]}},"bridge"),/Agent readings/);
});

test("inspector escapes dynamic labels, navigation keys and events without hiding false values", () => {
  const html=render({agent:"vision",state:{run_id:"r"},record:{zones:{bed:{state:"<b>clear</b>",observed:false}}},
    report:{events:[{run_id:"x",message:"wrong-run"},{message:"<script>"}]}},
  "camera",[{key:'"><img>',title:"A & B"}]);
  assert.match(html,/&lt;b&gt;clear&lt;\/b&gt;.*>No</);
  assert.match(html,/&lt;script&gt;/);
  assert.match(html,/A &amp; B/);
  assert.doesNotMatch(html,/<img>|<script>|wrong-run/);
});

test("evaluation history shows newest first without mutating the report", () => {
  const rows=Array.from({length:33},(_,n)=>({candidate_id:"spec-"+n,objective_score:n===32?0:0.123456789}));
  const html=render({agent:"analysis",state:{experiment_evaluations:rows}},"metrics");
  assert.match(html,/spec-32.*>0<.*spec-31.*0.123457/);
  assert.doesNotMatch(html,/spec-2</);
  assert.equal(rows[0].candidate_id,"spec-0");
  assert.equal(rows[0].objective_score,0.123456789);
});

test("live queue preserves print and test order and includes date across days", () => {
  const q={items:[{ordinal:1,specimen_id:"first",accepted_order:2,fabrication_started:"2025-07-10T00:00:00Z"},
    {ordinal:2,specimen_id:"second",accepted_order:1,testing_started:"2026-07-10T13:00:00Z"}]};
  const html=render({state:{specimen_pipeline:q}},"workcell_queue");
  assert.match(html,/first.*2025.*>2<.*second.*2026.*>1</);
  assert.doesNotMatch(html,/Invalid Date/);
});

test("workcell and knowledge records stay scoped to the current run", () => {
  const state={run_id:"new",current_experiment_spec:{specimen_id:"s"},
    rs_workcell:{run_id:"old",specimen:"s",task_id:"stale-task"}};
  assert.doesNotMatch(render({state},"workcell_transfer"),/stale-task/);
  const ctx={agent:"knowledge",state,ledger:{run_id:"old",cycles:[{cycle_id:"older-cycle"}]}};
  assert.doesNotMatch(render(ctx,"activity"),/older-cycle|false/);
});

test("BO values keep numeric and model scores separate, including zero risk", () => {
  const record={candidate_ranking:[{candidate_id:"A",numeric:{acquisition_value:0.23},
    llm:{preference_score:0.4},constraints:{risk_score:0}}]};
  assert.match(render({agent:"bo",record},"selection"),/Acquisition.*Preference.*Risk.*0.23.*0.4.*>0</);
});

test("only scoped UTM receipts are used for verification, never generic camera detections", () => {
  const ctx={agent:"vision",record:{signal_board:[{signal:"unrelated",value:true}]}};
  assert.doesNotMatch(render(ctx,"verification"),/unrelated|UTM checkpoints/);
  const verifications=[{title:"Placement",status:"pending"},{title:"Clearance",status:"occupied"}];
  const html=render({...ctx,verifications},"verification");
  assert.match(html,/Placement.*Pending.*Clearance.*Occupied/);
  assert.doesNotMatch(html,/unrelated/);
});
