const test = require("node:test");
const assert = require("node:assert/strict");
const {workcell} = require("../../web/static/live_cards.js");
const render = (title, markup) => title + markup;
test("Queue has distinct lanes, progress and an escaped hold", () => {
  const state = {specimen_pipeline:{completed:1, limit:3, width:2, hold:"<delay>",
    items:[{ordinal:2,station:"printer_right",status:"printing"}, {ordinal:3,station:"printer_left",status:"ready"}]}};
  const html = workcell(state, "orchestrator", render);
  for (const label of ["Right","Left","printing","ready","1 / 3","&lt;delay&gt;"]) assert.ok(html.includes(label));
  assert.ok(!html.includes("<delay>"));
});
test("Task-owned acquisition is not a detection; missing mass is never estimated", () => {
  const state = {rs_workcell:{station:"printer_left", camera:"wrist", observation:"requested",
    task_id:"<task>", revision:12, phase:"ready", connected:{tasks:true}}};
  assert.match(workcell(state, "vision", render), /Requested/);
  assert.match(workcell(state, "manipulation", render), /&lt;task&gt;/);
  assert.doesNotMatch(workcell(state, "analysis", render), /estimated|0\.00 g/i);
  state.rs_workcell.mass_g = 12.5;
  assert.match(workcell(state, "bo", render), /12\.5 g/);
  assert.equal(workcell({}, "manipulation", render), "");
});
