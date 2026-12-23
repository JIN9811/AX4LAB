const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Execute production send/session/chat-filter hooks. Only unrelated page widgets
// and the final DOM paint are seams; the API packet is the canonical chat contract.
function harness(response) {
  const noop = () => {};
  const context = vm.createContext({
    console, window: {}, URLSearchParams, location:{search:''}, renderResearchReview:noop,
    refreshPlanningState:async()=>assert.fail('successful Chat must not need transport recovery'),
    planningMessageSubmitInFlight: false, liveBackendPlanningBusy: false,
    planningThinkingCount: 0, liveQuickActionBusy: false, planningPendingSpecimenInput: null,
    planningMessageInput: {value: ''}, planningMessagesCache: [], planningDisplayedMessages: [],
    planningPendingRequestSeq: 0, planningPendingRequestIds: new Set(), PLANNING_RENDER_CACHE_LIMIT: 200,
    liveSetupTransportVersion: 0, liveSetupAppliedVersion: 0, liveSetupSessionId: 'canonical',
    liveLastSession: {}, liveLastSnapshot: {}, planningSessionId: 'canonical',
    liveRecentEvents: [], recoverAgentAttentionRequest: noop,
    planningHistorySessionId: 'canonical', planningHistoryHasMore: false, planningHistoryTotal: 0,
    planningChatLog: {}, planningStageLabel: null, planningCycleLabel: null, planningRunDetail: null,
    queryGoal: '', painted: [], requestCount: 0,
    updatePlanningControls: noop, setChatStatus: noop, pushPlanningThinking: noop, popPlanningThinking: noop,
    collectPlanningPayload: message => ({message, session_id: 'canonical'}),
    fetch: async () => { context.requestCount++; return {ok: true, json: async () => response}; },
    resetLiveRunScopedStateForAuthoritativeSession: () => false,
    persistPlanningSessionId: noop, syncLiveSetupSession: noop, openPendingOperatorTeleopHandoff: noop,
    ensureEquipmentRuntimeSnapshot: noop, syncLiveBoVisualizationFromState: noop, liveRunningFlag: () => false,
    setLiveBackendPlanningBusy: noop, setPlanningDot: noop, setCompactTextWithTitle: noop,
    scheduleLiveMissionMarquee: noop, formatPlanningCycleLabel: () => '0', liveRunTopbarLabel: () => 'idle',
    renderSpecSummary: noop, resetPlanningMessageDisplayState: noop,
    mergePlanningMessages: (_old, incoming) => incoming, renderLiveRuntime: noop, persistLivePlanningCache: noop,
    isPlanningChatNearBottom: () => true, planningMessageKey: (m, i) => m.message_id || String(i),
    updateLiveChatUnreadFromMessages: noop,
    updatePlanningDisplayedMessages: messages => messages,
    renderPlanningMessageDom: messages => { context.painted = messages.map(m => ({role: m.role, content: m.content})); },
  });
  const source = fs.readFileSync(path.join(__dirname, '../../web/static/planning.js'), 'utf8');
  for (const name of ['createPlanningPendingMessage', 'finishPlanningPendingMessage', 'limitPlanningMessageCache',
    'messageSurfaces', 'parsePlanningSystemEvent', 'isPlanningSystemMessage',
    'planningExperiment', 'syncLiveEndpointReady', 'isChatSurfaceMessage', 'renderPlanningMessages', 'liveContractStageLabel', 'applyPlanningSession', 'sendPlanningMessage']) {
    const start = source.search(new RegExp('(?:async )?function ' + name + '\\('));
    assert.ok(start >= 0);
    vm.runInContext(source.slice(start, source.indexOf('\n}', start) + 2), context);
  }
  return context;
}

for (const [message, guidance] of [
  ['yes', 'Please clarify the request and the pending action you intend to confirm.'],
  ['Tell me a joke', 'This chat supports the current research workflow.'],
]) {
  test(`canonical guidance reaches production Chat paint after ${message}`, async () => {
    const messages = [
      {role: 'operator', content: message, surface: ['chat'], visibility: 'user', message_id: 'operator'},
      {role: 'orchestrator', content: guidance, surface: ['chat'], visibility: 'user', message_id: 'guidance'},
    ];
    const ctx = harness({ok: true, session: {planning_session_id: 'canonical', message_total: 2,
      state: {run_id: 'unchanged', stage: 'idle', mode: 'test'}, messages}});
    await ctx.sendPlanningMessage(message);
    assert.equal(ctx.requestCount, 1);
    assert.deepEqual(JSON.parse(JSON.stringify(ctx.painted)), messages.map(({role, content}) => ({role, content})));
    assert.equal(ctx.planningMessageSubmitInFlight, false);
    assert.equal(ctx.planningHistoryTotal, 2);
  });
}

test('run admission retains the first authoritative page, but a state-only reset drops the previous page', () => {
  const ctx = harness({});
  ctx.liveLastSession = {planning_session_id:'canonical',state:{run_id:'draft'},messages:[{content:'old'}]};
  ctx.resetLiveRunScopedStateForAuthoritativeSession = () => true;
  const messages = [{role:'orchestrator',content:'admitted',surface:['chat'],visibility:'user',message_id:'first'}];
  ctx.applyPlanningSession({planning_session_id:'canonical',state:{run_id:'experiment',stage:'design'},messages,message_total:1});
  assert.equal(ctx.liveLastSession.messages[0].content,'admitted');
  assert.equal(ctx.planningHistoryTotal,1);
  ctx.applyPlanningSession({...ctx.liveLastSession,state:{run_id:'reset',stage:'idle'}});
  assert.equal(ctx.liveLastSession.messages.length,0);
  assert.equal(ctx.planningHistoryTotal,0);
});

test('closed review handover respects distinct planning and experiment IDs and rejects races', async () => {
  const ctx = harness({});
  const source = fs.readFileSync(path.join(__dirname, '../../web/static/planning.js'), 'utf8');
  const start = source.indexOf('async function readCurrentSessionAfterClose(');
  vm.runInContext(source.slice(start, source.indexOf('\n}', start) + 2), ctx);
  const state = {run_id:'experiment',active_session_id:'experiment'};
  const session = {planning_session_id:'canonical',state};
  const calls = [];
  let bound = {...session,messages:[{content:'scoped'}]};
  ctx.fetchJsonOrThrow = async url => {
    calls.push(url);
    if (url === '/api/state?view=display') return {state};
    if (url === '/api/planning/session?session_id=experiment') return session;
    if (url === '/api/planning/session?session_id=canonical') return bound;
    assert.fail('unexpected read: ' + url);
  };
  assert.equal(await ctx.readCurrentSessionAfterClose('closed', {}),bound);
  assert.equal(calls.length,3);
  bound = {...session,state:{...state,run_id:'another'}};
  await assert.rejects(ctx.readCurrentSessionAfterClose('closed', {}), /changed during sync/);
  await assert.rejects(ctx.readCurrentSessionAfterClose('canonical', {}), /changed during sync/);
});

test('SSE can leave a completed test only by reading the active session on a different run', () => {
  const ctx = harness({});
  const source = fs.readFileSync(path.join(__dirname, '../../web/static/planning.js'), 'utf8');
  const start = source.indexOf('function connectPlanningEventStream(');
  vm.runInContext(source.slice(start, source.indexOf('\n}', start) + 2), ctx);
  const reads = [];
  ctx.planningStream = null;
  ctx.window.EventSource = ctx.EventSource = class {addEventListener(type,fn) {this[type]=fn;}};
  ctx.markLiveStreamState = ctx.markLiveSyncError = () => {};
  ctx.shouldFreezeCompletedTestRun = () => true;
  ctx.liveCurrentRunId = () => 'prior';
  ctx.refreshPlanningState = async options => reads.push(options);
  ctx.connectPlanningEventStream();
  for (const run_id of ['', 'prior', 'experiment']) {
    ctx.planningStream.update({data:JSON.stringify({event_type:'agent_started',run_id})});
  }
  assert.equal(reads.length,1);
  assert.equal(reads[0].reconnect,true);
  assert.equal(ctx.requestCount,0);
});

test('the active agent report repaints on new evidence even after page lengths stop increasing', () => {
  const ctx = harness({});
  const source = fs.readFileSync(path.join(__dirname, '../../web/static/planning.js'), 'utf8');
  const start = source.indexOf('function liveCenterRenderKey(');
  vm.runInContext(source.slice(start, source.indexOf('\n}', start) + 2), ctx);
  Object.assign(ctx, {
    liveLastSession:{planning_session_id:'session',state:{run_id:'run',stage:'design'}, messages:[{message_id:'m1'}]},
    liveApprovals:{pending:[],resolved:[]},liveGuardianStatusPayload:()=>({}),liveCurrentView:'report',
    liveReportPage:'agent',liveSelectedAgent:'design',liveLastSyncAt:1,liveGraphPayload:{},
    liveSelectedEventKey:'',liveSelectedGraphNodeId:'',liveSelectedReportSectionTitle:'',
    liveRunEvents:[{event_id:'e1'}],liveRecentEvents:[{event_id:'e1'}],liveRunArtifacts:[],
    liveUtmVerificationSelection:{},
  });
  const keys = new Set([ctx.liveCenterRenderKey()]);
  ctx.liveRunEvents[0] = {event_id:'e2'};
  keys.add(ctx.liveCenterRenderKey());
  ctx.liveLastSession.messages[0] = {message_id:'m2'};
  keys.add(ctx.liveCenterRenderKey());
  ctx.liveLastSession.state.current_experiment_spec = {specimen_id:'s1'};
  keys.add(ctx.liveCenterRenderKey());
  assert.equal(keys.size,4);
});
