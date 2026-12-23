const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(require.resolve('../../web/static/planning.js'), 'utf8');
const action = source.slice(source.indexOf('async function runLiveQuickAction('), source.indexOf('function openWorkcellRecovery('));

async function resume(state, response) {
  const calls = [];
  const popups = [];
  const sandbox = {
    liveLastSession:{state:{run_id:'sample', ...state}},
    firstPendingApproval:()=>null,
    fetchJsonOrThrow:async (path,options)=>{
      calls.push([path, options.method || 'GET']);
      return response;
    },
    setChatStatus:()=>{}, refreshPlanningState:async()=>{}, recordLiveIntentEvent:async()=>{},
    openWorkcellRecovery:(...args)=>popups.push(args)
  };
  vm.runInNewContext(action,sandbox);
  await sandbox.runLiveQuickAction('resume_run');
  return {calls,popups};
}

const review = ['/api/experiments/workcell/recovery', 'GET'];
const proceed = ['/api/runs/sample/resume', 'POST'];

test('restored preparation opens the existing workcell dialog without resuming',async()=>{
  const response = {status:'review_required',run_id:'sample'};
  const result = await resume({rs_preparation_review_required:true},response);
  assert.deepEqual(result.calls,[review]);
  assert.deepEqual(result.popups,[[response]]);
});
test('a changed restored run cannot submit a resume',async()=>{
  const result = await resume({rs_preparation_review_required:true},{run_id:'other',status:'ready'});
  assert.deepEqual(result.calls,[review]);
  assert.equal(result.popups[0][0],null);
});
test('in-memory retry and confirmed restoration use the normal Resume action',async()=>{
  const result = await resume({rs_workcell:{phase:'blocked'}});
  assert.deepEqual(result.calls,[proceed]);
  assert.deepEqual(result.popups,[]);
});
test('a stale review display can see the completed review and concurrent queue is unchanged',async()=>{
  for(const state of [{rs_preparation_review_required:true},{specimen_pipeline:{}},{run_metadata:{specimen_pipeline:{}}}]) {
    const result = await resume(state,{run_id:'sample',status:'ready'});
    assert.deepEqual(result.calls,[review,proceed]);
    assert.deepEqual(result.popups,[]);
  }
});
