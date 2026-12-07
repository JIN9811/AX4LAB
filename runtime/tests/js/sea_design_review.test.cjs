const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const workspace = require("../../web/static/design_workspace.js");
const code = fs.readFileSync(path.join(__dirname,"../../web/static/bo.js"),"utf8");
const saved = process.env.SEA_DESIGN_EVIDENCE && JSON.parse(fs.readFileSync(process.env.SEA_DESIGN_EVIDENCE));
const key = saved?.proposal_sha256 || "a".repeat(64);
const draft = saved?.draft || {id:"draft-1", revision:1, review_pending:true};
const study = {status:"proposal", proposal_sha256:key, next:{gain_j_per_g:0.005,cost:1}};

test("only explicit selection posts the issued key and opens the pinned Design draft", async () => {
  const requests = [], visits = [], button = {};
  let result = {ok:true,benchmark:{strategies:{multi_fidelity_bo:study}}};
  const context = vm.createContext({boStatusDot:{}, boStatusLabel:{}, boStatusDetail:{}, btnSeaDraft:button,
    strategyInput:{value:"multi_fidelity_bo"},
    window:{location:{assign:url=>visits.push(url)}}, setDot(){}, resetVisualizationRun(){}, renderResult(){},
    settingsPayload:()=>({strategy:"multi_fidelity_bo"}), URLSearchParams,
    async postJson(url,body) {
      requests.push([url,JSON.parse(JSON.stringify(body))]);
      if (url === "/api/bo/benchmark") return result;
      if (result instanceof Error) throw result;
      return draft;
    }});
  vm.runInContext('let seaRevision = 0, selectedProposal = null;',context);
  for (const name of ["clearSeaSelection","runBenchmark","openSeaDraft"]) {
    const declaration=code.match(new RegExp("^(?:async )?function "+name+"\\([^]*?^\\}","m"));
    assert.ok(declaration,name);
    vm.runInContext(declaration[0],context);
  }
  await context.runBenchmark();
  assert.equal(requests.length,1);
  assert.equal(button.hidden,false);
  await context.openSeaDraft();
  assert.deepEqual(requests[1],["/api/design/profiles/from-sea-proposal",{proposal_sha256:key}]);
  assert.deepEqual(visits,["/design?"+new URLSearchParams({profile:draft.id,revision:draft.revision})]);
  await context.runBenchmark();
  result = new Error("The proposal evidence changed");
  await context.openSeaDraft();
  assert.equal(visits.length,1);
  assert.match(context.boStatusDetail.textContent,/evidence changed/);
  context.clearSeaSelection();
  const count = requests.length;
  await context.openSeaDraft();
  assert.equal(requests.length,count);
  assert.equal(button.hidden,true);
  result = {ok:true, benchmark:{strategies:{multi_fidelity_bo:{
    unit:"J/g", status:"stopped", stop:"budget", charged_cost:5, remaining_budget:0}}}};
  await context.runBenchmark();
  assert.equal(context.boStatusLabel.textContent,"Budget exhausted");
  assert.match(context.boStatusDetail.textContent,/remaining 0/);
  assert.equal(button.hidden,true);
});
test("Design opens only the exact pending revision from the link", () => {
  const url = new URLSearchParams({profile:draft.id,revision:"1"});
  assert.equal(workspace.pinnedReview(url,[draft]),draft);
  assert.equal(workspace.pinnedReview(new URLSearchParams(),[draft]),null);
  for (const profiles of [[], [{...draft,revision:2}], [{...draft,review_pending:false}]])
    assert.throws(()=>workspace.pinnedReview(url,profiles),/changed|unavailable/);
});
