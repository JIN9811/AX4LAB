const {test}=require("node:test");
const assert=require("node:assert/strict");
const {slot,summary,source}=require("../../web/static/tool_evidence.js");
const record=(run="one")=>({
  schema:"ax4lab.tool_evidence.v1",run_id:run,commands_confirmed:false,
  executions:24,runtime_calls:304,native_responses:6,status_queries:277,functions:4,provider_finishes:2,
  incomplete_archives:20,owners:{
    equipment:{executions:1,native_responses:2,functions:0,provider_finishes:2,runtime_calls:13,status_queries:0,actions:{}},
    design:{executions:2,native_responses:4,functions:4,provider_finishes:0,runtime_calls:2,status_queries:0,actions:{inspect_candidate:2,accept_candidate:2}},
  },cycles:{
    0:{executions:21,native_responses:4,functions:2,provider_finishes:2,runtime_calls:303,status_queries:277},
    1:{executions:3,native_responses:2,functions:2,provider_finishes:0,runtime_calls:1,status_queries:0}
  }});
test("the current run, the visible cycle and one agent have distinct totals",()=>{
  const data=record();
  const all=summary(data);
  assert.match(all,/Native/);
  assert.match(all,/6건/);
  assert.match(all,/304건/);
  assert.match(all,/277건/);
  assert.match(all,/inspect_candidate/);
  assert.match(all,/tool_calls/);
  assert.doesNotMatch(all,/장비 실행 304/);
  assert.match(summary(data,{owner:"equipment"}),/13건/);
  assert.doesNotMatch(summary(data,{owner:"equipment"}),/inspect_candidate|304건/);
  assert.match(summary(data,{loop:0}),/303건/);
  assert.doesNotMatch(summary(data,{loop:1}),/303건|304건/);
  assert.match(summary(data,{loop:9}),/확인할 .*기록|기록이 없/);
  assert.match(summary({...data,partial:true}),/일부/);
  assert.match(summary({...data,native_responses:0,functions:0,provider_finishes:0}),/미확인/);
});
test("never expose function arguments or copy unsafe attributes into the DOM",()=>{
  assert.equal(slot({run_id:"../foreign"}),"");
  assert.equal(slot({run_id:"ok",stage:"idle"}),"");
  assert.equal(slot({run_id:"ok",mode:"replay"}),"");
  assert.equal(slot({run_id:"ok",stage:"design"},{owner:'"><script>'}),"");
  assert.match(slot({run_id:"ok",stage:"design"},{owner:"design"}),/data-run="ok"/);
  const malicious=record();malicious.owners.design.actions['<img src=x>']=1;
  assert.doesNotMatch(summary(malicious),/<img/);
});
test("one request per run, no mismatched responses, forced refresh after expiry",async()=>{
  let now=0,requests=0;
  const access=source(async id=>{requests+=1;return record(id==="bogus"?"other":id)},()=>now);
  const [a,b]=await Promise.all([access("one"),access("one")]);
  assert.equal(requests,1);assert.equal(a,b);
  assert.equal((await access("two")).run_id,"two");
  await assert.rejects(access("bogus"));
  await assert.rejects(access("../other"));
  assert.equal(requests,3);
  now=6000;await access("one");assert.equal(requests,4);
});
