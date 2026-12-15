const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const script = fs.readFileSync(require('node:path').join(__dirname,'../../web/static/planning.js'),'utf8');
const ctx={queryGoal:'',normalizeDisplayText:String};
test('Live sends the displayed confirmed experiment on direct entry without sending the title',()=>{
  const direct={URLSearchParams,location:{search:''},liveLastSession:{state:{
    selected_experiment:{name:'Experiment',id:'current',revision:'a'.repeat(64)}}}};
  vm.runInNewContext(script.slice(script.indexOf('function planningExperiment('),script.indexOf('function collectPlanningContextPayload(')),direct);
  assert.deepEqual({...direct.planningExperiment()},{id:'current',revision:'a'.repeat(64)});
  direct.location.search='?experiment=prior&revision=old';
  assert.equal(direct.planningExperiment().id,'prior');
});
vm.runInNewContext(script.slice(script.indexOf('function liveMissionTopbarLabel('),script.indexOf('function liveRunTopbarLabel(')),ctx);
test('Live reads the applied selection before the conversation goal',()=>{
  assert.equal(ctx.liveMissionTopbarLabel({selected_experiment:{name:'Run A'},active_goal:'test'}),'Run A');
  assert.equal(ctx.liveMissionTopbarLabel({run_metadata:{runtime_graph:{experiment:{id:'experiment_a'}}}}),'experiment_a');
  assert.equal(ctx.liveMissionTopbarLabel({pending_request:{request:{review:{graph:{id:'draft'}}}}}),'Draft · draft');
  assert.equal(ctx.liveMissionTopbarLabel({active_goal:'Measure'}),'Measure');
});
test('workcell summary uses actual completions, printers and holds',()=>{
  const text=ctx.liveQueueLabel({completed:1,limit:3,items:[{ordinal:3,printer:'right',status:'printing'}]});
  assert.match(text,/1\/3/);assert.match(text,/right/);
  assert.match(ctx.liveQueueLabel({completed:0,limit:2,items:[{ordinal:1,printer:'Left',status:'waiting_approval',
    parameters:{cell_size_mm:5.41,wall_thickness_mm:0.7}}]}), /5.41.*0.7.*approval/);
  assert.equal(ctx.liveQueueLabel({}), '');
  assert.match(ctx.liveQueueLabel({completed:0,limit:2,items:[],hold:'Review job'}),/Review job/);
});

test('suspended Live queue rechecks the matching workcell before Resume and never resumes upon confirmation',async()=>{
  const state={run_id:'A',specimen_pipeline:{items:[]}};
  const calls=[],reviews=[];
  let reply={status:'review_required',run_id:'A',revision:'ref'};
  const c=vm.createContext({liveLastSession:{state},firstPendingApproval:()=>null,
    recordLiveIntentEvent:async()=>{},setChatStatus(){},refreshPlanningState:async()=>{},
    fetchJsonOrThrow:async (url,options={})=>{calls.push([url,options.method||'GET']);return reply;}});
  vm.runInContext(script.slice(script.indexOf('async function runLiveQuickAction('),script.indexOf('async function runSelectedEventAction(')),c);
  c.openWorkcellRecovery=(data,error)=>reviews.push([data,error]);
  await c.runLiveQuickAction('resume_run');
  assert.deepEqual(calls,[['/api/experiments/workcell/recovery','GET']]);
  assert.equal(reviews[0][0].revision,'ref');
  reply={status:'ready',run_id:'other'};
  await c.runLiveQuickAction('resume_run');
  assert.equal(calls.length,2);
  reply={status:'ready',run_id:'A'};
  await c.runLiveQuickAction('resume_run');
  assert.deepEqual(calls.at(-1),['/api/runs/A/resume','POST']);
  state.specimen_pipeline=null;
  calls.length=0;
  await c.runLiveQuickAction('resume_run');
  assert.deepEqual(calls,[['/api/runs/A/resume','POST']]);
});

test('a single RS test without a removal approval warns about the manual clearance boundary',()=>{
  const ctx = {};
  const fragment=script.slice(script.indexOf('function workcellClearanceWarning('),script.indexOf('function mountWorkcellReview('));
  vm.runInNewContext(fragment,ctx);
  const view={task:{},stages:['equipment']};
  assert.match(ctx.workcellClearanceWarning(view,false),/manual clearance/i);
  assert.equal(ctx.workcellClearanceWarning(view,true),'');
  assert.equal(ctx.workcellClearanceWarning({task:{},stages:['vision']},false),'');
});
