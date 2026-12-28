"use strict";
// Same-origin endpoints only. No model or device is contacted.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {connect} = require("../../web/static/live_turns.js");

function fixture(t, lost = false) {
  const events = [], values = new Map(), rows = new Map(), posted = [], reads = [];
  const storage = {getItem:k=>values.get(k), setItem:(k,v)=>values.set(k,v)};
  const previous = {fetch:global.fetch, localStorage:global.localStorage};
  global.localStorage = storage;
  const scope = {session_id:"S",run_id:"R",route_revision:"rev"};
  global.fetch = async (path, options) => {
    const url = new URL(path,"https://example.test");
    const reply = body => ({json:async()=>body,ok:true});
    if (url.pathname.endsWith("/turns")) {
      const row = JSON.parse(options.body);
      posted.push(row);
      const turn = {...row,turn_id:"t"+posted.length,status:"answered",result:{answer:"done"}};
      rows.set(turn.turn_id,turn);
      events.push({...turn,seq:events.length+1,event_id:"e"+events.length});
      if (lost) throw Error("Acknowledgement was lost.");
      return reply({...turn,status:"queued"});
    }
    if (path.includes("/events?")) {
      const after = Number(url.searchParams.get("after"));
      reads.push(after);
      const page = events.filter(row=>row.seq>after && path.includes(row.thread_id)).slice(0,1);
      return reply({events:page,has_more:!!page.length,next_cursor:page.at(-1)?.seq || after});
    }
    return reply(rows.get(url.pathname.split("/").at(-1)));
  };
  t.after(()=>Object.assign(global,previous));
  function open() {
    const updates = [];
    const client = connect(scope,{savedId:"saved",change:r=>updates.push(r),warning:()=>{}});
    t.after(()=>client.close());
    return {client,updates};
  }
  return {open,posted,reads,values};
}

test("Chat, planning, System and explicit tool calls share a cursor. Reload only reads.", async t=>{
  const {open,posted,reads,values} = fixture(t);
  const first = open();
  for (const target of ["chat","orc","system","operation"])
    await first.client.submit(target,{message:"private content"});
  assert.equal(new Set(posted.map(p=>p.thread_id)).size,1);
  assert.equal(new Set(posted.map(p=>p.client_turn_id)).size,4);
  assert.ok(!JSON.stringify([...values]).includes("private content"));
  first.client.close();
  const {client,updates} = open();
  await client.ready;
  await Promise.all([client.wake(),client.wake()]);
  assert.equal(reads.at(-1),4);
  assert.deepEqual(updates.map(row=>row.target),["chat","orc","system","operation"]);
  assert.equal(posted.length,4);
});

test("Lost acknowledgement and repeated click reconcile one setup change by client ID",async t=>{
  const {open,posted} = fixture(t,true);
  const {client,updates} = open();
  const apply = () => client.submit("setup_action",{request_id:"once"},"once");
  const [first,second] = await Promise.all([apply(),apply()]);
  assert.equal(first.result.answer,"done");
  assert.equal(first.turn_id,second.turn_id);
  assert.equal(posted.length,1);
  assert.equal(updates.length,1);
});

const {stepsFor,curve} = require("../../web/static/live_activity.js");

test("native IDs retain parallel calls and do not assign ambiguous model work", () => {
  const steps = ["a","b"].map(id=>({kind:"delegation",owner:"analysis",id,offset_ms:0,elapsed_ms:10}));
  steps.push({kind:"model",owner:"analysis",offset_ms:1,elapsed_ms:5});
  steps.push({kind:"tool",id:"t",name:"read",parent:"b",status:"running"});
  const result = {calls:[{call_id:"t",task_id:"b",tool:"read",status:"completed"}]};
  const {roots} = stepsFor({trace:{steps},result});
  assert.equal(roots.length,3);
  assert.equal(roots[2].kind,"model");
  assert.equal(roots[1].children.length,1);
  assert.equal(roots[1].children[0].status,"completed");
  const unique = stepsFor({trace:{steps:steps.slice(1)},result});
  assert.deepEqual(unique.roots[0].children.map(s=>s.kind),["model","tool"]);
  assert.equal(steps[3].status,"running");
  assert.equal(steps[1].children,undefined);
});

test("a load plot requires known dimensions and converts force to newtons", () => {
  const table=[["Time","Load","Disp"],["sec","kgf","mm"],["1","5","2.6"],["2","","3"],["3","490","35"]];
  const points=curve(table);
  assert.equal(points.length,2);
  assert.deepEqual(points.map(([x])=>x),[2.6,35]);
  assert.ok(Math.abs(points[1][1]-4805.2585)<1e-8);
  table[1][1]="unknown";
  assert.equal(curve(table),null);
});
