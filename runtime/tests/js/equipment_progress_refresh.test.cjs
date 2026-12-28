const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const model = require('../../web/static/equipment_agentic_task_model.js');
const source = fs.readFileSync('web/static/planning.js', 'utf8');

function load(context, names) {
  for (const name of names) {
    const start = source.search(new RegExp(`(?:async )?function ${name}\\(`));
    assert.ok(start >= 0, name);
    vm.runInContext(source.slice(start, source.indexOf('\n}', start) + 2), context);
  }
}

function harness() {
  let execution = { run_id: 'r1', flow_execution_id: 'f1', updated_at: 't1', active_block: 'start_test' };
  const requests = [], renders = [];
  const c = vm.createContext({
    window: { ATREquipmentAgenticTaskModel: model, setTimeout, clearTimeout }, Date, AbortController,
    liveEquipmentRuntimeSnapshot: null, liveEquipmentSkillFlowSnapshot: null,
    liveEquipmentRuntimeRefreshInFlight: null, liveEquipmentRuntimeRefreshSeq: 0,
    liveEquipmentRuntimeRefreshPending: false,
    liveEquipmentRuntimeRefreshedAt: 0, liveEquipmentRuntimeError: '',
    liveLastSession: { state: { run_id: 'r1', current_experiment_spec: { specimen_id: 's1' } } },
    liveCurrentRunId: () => c.liveLastSession.state.run_id,
    activeEquipmentProfileId: () => 'utm_windows_v1',
    fetchJsonOrThrow: async url => {
      requests.push(url);
      if (url.includes('/skill-flow')) return { flow: { version: 3 }, execution: structuredClone(execution) };
      if (url.includes('/runtime/current')) return { execution: { status: 'running' } };
      return { connection: { status: 'ready' } };
    },
    invalidateLiveCenterRender: () => {},
    renderLiveRuntime: () => renders.push(c.liveEquipmentRuntimeSnapshot?.canonicalSkillFlowExecution?.updated_at),
  });
  load(c, ['fetchJsonOrThrowWithTimeout', 'refreshEquipmentRuntimeSnapshot', 'ensureEquipmentRuntimeSnapshot', 'equipmentCycleContext']);
  return { c, requests, renders, setExecution: value => { execution = value; } };
}

test('process refresh advances the cached checkpoint without a tab click and skips unchanged repaint', async () => {
  const h = harness();
  h.c.ensureEquipmentRuntimeSnapshot();
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  h.setExecution({ run_id: 'r1', flow_execution_id: 'f1', updated_at: 't2', active_block: 'save_raw_data' });
  h.c.ensureEquipmentRuntimeSnapshot();
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  assert.equal(h.c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution.active_block, 'save_raw_data');
  h.c.ensureEquipmentRuntimeSnapshot();
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  assert.deepEqual(h.renders, ['t1', 't2']);
  assert.equal(h.requests.filter(url => url.includes('/windows/config')).length, 1);
});

test('in-flight reads coalesce and an old run response cannot overwrite the new run', async () => {
  const h = harness();
  let release;
  const read = h.c.fetchJsonOrThrow;
  h.c.fetchJsonOrThrow = url => url.includes('/skill-flow')
    ? new Promise(resolve => { release = () => resolve({ execution: { run_id: 'r1' } }); }) : read(url);
  h.c.ensureEquipmentRuntimeSnapshot();
  const pending = h.c.liveEquipmentRuntimeRefreshInFlight;
  h.c.ensureEquipmentRuntimeSnapshot();
  assert.equal(h.c.liveEquipmentRuntimeRefreshInFlight, pending);
  h.c.liveLastSession.state.run_id = 'r2';
  release();
  await pending;
  assert.equal(h.c.liveEquipmentRuntimeSnapshot, null);
  if (h.c.liveEquipmentRuntimeRefreshInFlight) {
    release();
    await h.c.liveEquipmentRuntimeRefreshInFlight;
  }
});

test('a terminal update during an in-flight read gets a trailing refresh', async () => {
  const h = harness();
  h.c.ensureEquipmentRuntimeSnapshot();
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  let release;
  const read = h.c.fetchJsonOrThrow;
  h.c.fetchJsonOrThrow = url => url.includes('/skill-flow')
    ? new Promise(resolve => { release = () => resolve({ execution: { run_id: 'r1', updated_at: 't2', status: 'running' } }); })
    : read(url);
  h.c.ensureEquipmentRuntimeSnapshot();
  const pending = h.c.liveEquipmentRuntimeRefreshInFlight;
  h.setExecution({ run_id: 'r1', updated_at: 't3', status: 'completed', terminal: '__complete__' });
  h.c.ensureEquipmentRuntimeSnapshot();
  h.c.fetchJsonOrThrow = read;
  release();
  await pending;
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  assert.equal(h.c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution.terminal, '__complete__');
});

test('a failed refresh retains evidence and retries on the next process update', async () => {
  const h = harness();
  h.c.ensureEquipmentRuntimeSnapshot();
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  const read = h.c.fetchJsonOrThrow;
  h.c.fetchJsonOrThrow = async () => { throw new Error('temporarily unavailable'); };
  h.c.ensureEquipmentRuntimeSnapshot();
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  assert.match(h.c.liveEquipmentRuntimeError, /temporarily unavailable/);
  assert.equal(h.c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution.updated_at, 't1');
  h.c.fetchJsonOrThrow = read;
  h.c.ensureEquipmentRuntimeSnapshot();
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  assert.equal(h.c.liveEquipmentRuntimeError, '');
});

for (const [terminal, outcome, expected] of [['__complete__', 'completed', 'complete'], ['__blocked__', 'failed', 'blocked']]) {
  test(`same-run ${terminal} preserves step evidence even when the compact report has no blocks`, () => {
    const { c } = harness();
    const flow = { run_id: 'r1', terminal, workflow_agentic_task: { task_id: 'run_utm_compression_cycle', specimen_id: 's1', block_order: ['start_test'] }, transitions: [{ block_id: 'start_test', phase: 'skill', outcome }] };
    const cycle = c.equipmentCycleContext({ equipment: { status: 'completed' }, skillFlowExecution: flow });
    assert.equal(model.progressSteps(cycle)[0]?.status, expected);
    flow.run_id = 'old-run';
    assert.equal(c.equipmentCycleContext({ skillFlowExecution: flow }).available, false);
  });
}

test('authoritative session updates refresh equipment while another agent page is selected', () => {
  const h = harness();
  const c = h.c;
  Object.assign(c, {
    liveSelectedAgent: 'analysis', liveLastSnapshot: {}, planningSessionId: '', syncLiveEndpointReady: () => {},
    liveRecentEvents: [], recoverAgentAttentionRequest: () => {},
    planningStageLabel: null, planningCycleLabel: null, planningRunDetail: null,
    planningHistorySessionId: '', planningMessagesCache: [], queryGoal: '',
    resetLiveRunScopedStateForAuthoritativeSession: () => false,
    liveRunningFlag: () => true, formatPlanningCycleLabel: () => '1', liveRunTopbarLabel: () => '',
    mergePlanningMessages: () => [], renderResearchReview: () => {},
  });
  for (const name of ['persistPlanningSessionId', 'syncLiveSetupSession', 'openPendingOperatorTeleopHandoff', 'syncLiveBoVisualizationFromState', 'setLiveBackendPlanningBusy', 'setPlanningDot', 'setCompactTextWithTitle', 'scheduleLiveMissionMarquee', 'renderSpecSummary', 'resetPlanningMessageDisplayState', 'renderPlanningMessages', 'persistLivePlanningCache']) c[name] = () => {};
  load(c, ['liveGraphBinding', 'liveScopeKey', 'liveContractStageLabel', 'applyPlanningSession']);
  c.applyPlanningSession(c.liveLastSession);
  assert.ok(c.liveEquipmentRuntimeRefreshInFlight, 'state receipt must initiate progress synchronization');
  Object.assign(c, {
    liveDetailVersion: 3, liveGuardianStatus: { status: 'allow' },
    liveApprovals: { pending: [{ approval_id: 'prior' }], resolved: [{ approval_id: 'done' }] },
  });
  c.applyPlanningSession({ ...c.liveLastSession, state: { ...c.liveLastSession.state, loop_count: 2 } });
  assert.equal(c.liveDetailVersion, 4);
  assert.equal(c.liveGuardianStatus, null);
  assert.equal(c.liveApprovals.pending.length, 0);
  assert.equal(c.liveApprovals.resolved.length, 1);
});

test('running equipment checkpoints refresh independently of slow planning synchronization', async () => {
  const h = harness();
  load(h.c, ['refreshActiveEquipmentProcess']);
  h.c.liveLastSession.state.agent_status = { equipment_agent: { state: 'running' } };
  h.c.liveSelectedAgent = 'analysis';
  h.c.refreshActiveEquipmentProcess();
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  assert.equal(h.c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution.updated_at, 't1');
  h.c.liveEquipmentRuntimeRefreshedAt = Date.now() - 3000;
  h.setExecution({ run_id: 'r1', updated_at: 't2', active_block: 'save_raw_data' });
  h.c.refreshActiveEquipmentProcess();
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  assert.equal(h.c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution.active_block, 'save_raw_data');
  const requests = h.requests.length;
  h.c.refreshActiveEquipmentProcess();
  assert.equal(h.requests.length, requests, 'do not poll before the cadence expires');
  h.c.liveLastSession.state.agent_status.equipment_agent.state = 'done';
  h.c.liveEquipmentRuntimeRefreshedAt = 0;
  h.c.refreshActiveEquipmentProcess();
  assert.equal(h.requests.length, requests, 'no active polling after completion');
});

test('the final failed read retries on the timer even after the completed session freezes', async () => {
  const h = harness();
  load(h.c, ['refreshActiveEquipmentProcess']);
  h.c.ensureEquipmentRuntimeSnapshot();
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  const read = h.c.fetchJsonOrThrow;
  h.c.liveLastSession.state.agent_status = { equipment_agent: { state: 'done' } };
  h.c.fetchJsonOrThrow = async () => { throw new Error('temporary 503'); };
  h.c.ensureEquipmentRuntimeSnapshot();
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  h.setExecution({ run_id: 'r1', terminal: '__complete__', updated_at: 't3' });
  h.c.fetchJsonOrThrow = read;
  h.c.liveEquipmentRuntimeRefreshedAt = Date.now() - 3000;
  h.c.refreshActiveEquipmentProcess();
  await h.c.liveEquipmentRuntimeRefreshInFlight;
  assert.equal(h.c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution.terminal, '__complete__');
  assert.equal(h.c.liveEquipmentRuntimeError, '');
});

test('an unresponsive progress read is aborted and releases the synchronization lock', async () => {
  const h = harness(), timers = [];
  h.c.window.setTimeout = fn => { timers.push(fn); return timers.length; };
  h.c.window.clearTimeout = () => {};
  h.c.fetchJsonOrThrow = (_url, options = {}) => new Promise((_resolve, reject) => {
    options.signal?.addEventListener('abort', () => reject(new Error('request timed out')));
  });
  h.c.ensureEquipmentRuntimeSnapshot();
  const pending = h.c.liveEquipmentRuntimeRefreshInFlight;
  assert.equal(timers.length, 3, 'all initial reads need a deadline');
  timers.forEach(expire => expire());
  await pending;
  assert.equal(h.c.liveEquipmentRuntimeRefreshInFlight, null);
  assert.match(h.c.liveEquipmentRuntimeError, /timed out/);
});

test('a configured trial takes precedence over old report and default profile', () => {
  const h = harness(), c = h.c;
  c.latestEquipmentReport = () => ({workflow_agentic_task: {profile_id:"previous"}});
  c.liveLastSession.state.current_experiment_spec.equipment_profile_id = "utm_lab";
  load(c, ['activeEquipmentProfileId']);
  assert.equal(c.activeEquipmentProfileId(), 'utm_lab');
});

test('open before Design: when the device binds, leave the default profile and track the new trial', async () => {
  const h=harness(), c=h.c;
  const observed = [];
  c.latestEquipmentReport = () => ({});
  load(c, ['activeEquipmentProfileId']);
  let tick=0;
  c.fetchJsonOrThrow = async url => {
    observed.push(url);
    if(url.includes('/windows/config'))return {connection:{status:"ready"}};
    if(url.includes('/runtime/current'))return {execution:tick?{identity:{run_id:"r1"},profile_id:"utm_lab",status:"running"}:null};
    return url.includes('/profiles/utm_lab/')
      ? {profile_id:"utm_lab",flow:{profile_id:"utm_lab"},execution:{profile_id:"utm_lab",run_id:"r1",updated_at:tick,active_block:tick===1?"measure":"raw"}}
      : {profile_id:"utm_windows_v1",flow:{},execution:null};
  };
  await c.refreshEquipmentRuntimeSnapshot({progressOnly:true,render:true});
  assert.equal(c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution,null);
  c.liveLastSession.state.agent_status={equipment_agent:{state:"running"}};
  tick=1;
  await c.refreshEquipmentRuntimeSnapshot({progressOnly:true,render:true});
  assert.equal(c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution?.active_block,"measure");
  tick=2;
  await c.refreshEquipmentRuntimeSnapshot({progressOnly:true,render:true});
  assert.equal(c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution?.active_block,"raw");
  assert.equal(observed.filter(url=>url.includes('/windows/config')).length,1);
  assert.equal(observed.at(-1),"/api/equipment/profiles/utm_lab/skill-flow?run_id=r1");
});

test('mismatched runtime identity never redirects skill flow observation',async()=>{
  const h=harness(), c=h.c;
  c.latestEquipmentReport=()=>({});
  load(c,['activeEquipmentProfileId']);
  const read=c.fetchJsonOrThrow;
  c.fetchJsonOrThrow=async url=>url.includes('/runtime/current')
    ? {execution:{identity:{run_id:'old'},profile_id:'old_device'}}:read(url);
  await c.refreshEquipmentRuntimeSnapshot({progressOnly:true});
  assert.equal(c.liveEquipmentRuntimeSnapshot.canonicalExecution,null);
  assert.equal(c.activeEquipmentProfileId(),'utm_windows_v1');
  assert.ok(!h.requests.some(url=>url.includes('old_device')));
});

test('a cached empty pre-Design snapshot cannot hide a bound execution after the equipment stage', async () => {
  const {c} = harness();
  c.latestEquipmentReport = () => ({});
  load(c, ['activeEquipmentProfileId']);
  let ready = false;
  c.fetchJsonOrThrow = async url => {
    if (url.includes('runtime/current')) return {execution: ready ? {profile_id:'utm_line', identity:{run_id:'r1',specimen_id:'s1'},status:'completed'} : null};
    if (url.includes('skill-flow')) return {execution: url.includes('/utm_line/') ? {run_id:'r1',profile_id:'utm_line',terminal:'__complete__'} : null};
    return {};
  };
  await c.refreshEquipmentRuntimeSnapshot();
  ready = true;
  c.liveLastSession.state.stage = 'analysis';
  await c.refreshEquipmentRuntimeSnapshot({progressOnly:true});
  assert.equal(c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution?.terminal, '__complete__');
});

test('a late read for an earlier specimen in the same run must not repaint', async () => {
  const {c,renders} = harness();
  const pending = c.refreshEquipmentRuntimeSnapshot({render:true});
  c.liveLastSession.state.current_experiment_spec.specimen_id = 's2';
  await pending;
  assert.deepEqual(renders, []);
  assert.equal(c.liveEquipmentRuntimeSnapshot, null);
});

test('a mismatch with current equipment specimen cannot reuse a same-run terminal flow', async () => {
  const {c} = harness();
  const read=c.fetchJsonOrThrow;
  c.fetchJsonOrThrow=async url=>url.includes('runtime/current')
    ? {execution:{identity:{run_id:'r1',specimen_id:'old'},profile_id:'utm_windows_v1'}}
    : read(url);
  await c.refreshEquipmentRuntimeSnapshot();
  assert.equal(c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution, null);
  assert.equal(c.liveEquipmentRuntimeSnapshot.canonicalExecution, null);
});

test('idle Equipment follows the selected UTM, including removal, then uses the bound specimen profile', async () => {
  const {c, requests} = harness();
  c.liveLastSession.state = {run_id:'r1', stage:'idle', loop_count:0};
  c.latestEquipmentReport = () => ({workflow_agentic_task:{profile_id:'old'}});
  load(c,['activeEquipmentProfileId']);
  let selected = 'lab-qm';
  c.fetchJsonOrThrow = async url => {
    requests.push(url);
    if (url === '/api/experiment/devices') return {roles:{utm:{selected,options:[{profile_id:'lab-qm',label:'QM100T'}]}}};
    if (url.includes('/skill-flow')) {
      const profile_id = url.split('/')[4];
      return {profile_id, flow:{profile_id, blocks:[{id:profile_id}]}, execution:{profile_id,run_id:'r1'}};
    }
    return {};
  };
  await c.refreshEquipmentRuntimeSnapshot();
  assert.equal(c.liveEquipmentRuntimeSnapshot.previewDevice.label,'QM100T');
  assert.equal(c.liveEquipmentRuntimeSnapshot.canonicalSkillFlow.blocks[0].id,'lab-qm');
  assert.equal(c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution,null);
  selected = 'other';
  await c.refreshEquipmentRuntimeSnapshot({force:true});
  assert.equal(c.liveEquipmentRuntimeSnapshot.canonicalSkillFlow.profile_id,'other');
  selected = null;
  await c.refreshEquipmentRuntimeSnapshot({force:true});
  assert.equal(c.liveEquipmentRuntimeSnapshot.canonicalSkillFlow,null);
  assert.equal(requests.filter(url=>url.includes('/skill-flow')).length,2);
  c.liveLastSession.state.current_experiment_spec = {specimen_id:'s1',experiment_devices:{utm:'bound'}};
  await c.refreshEquipmentRuntimeSnapshot({progressOnly:true});
  assert.equal(c.liveEquipmentRuntimeSnapshot.canonicalSkillFlowExecution.profile_id,'bound');
  assert.equal(c.liveEquipmentRuntimeSnapshot.previewDevice,null);
  assert.ok(!requests.some(url=>url.includes('utm_windows_v1') || url.includes('/old/')));
});
