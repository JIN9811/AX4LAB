const {test}=require("node:test");
const assert=require("node:assert/strict");
const view=require("../../web/static/live_presentation.js");
const load=()=>require("../../web/static/live_cards.js");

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
