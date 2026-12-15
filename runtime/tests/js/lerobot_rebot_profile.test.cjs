const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../../web/static/lerobot.js'), 'utf8');
function load(name, context) {
  const start = source.indexOf(`function ${name}(`);
  vm.runInContext(source.slice(start, source.indexOf('\n}', start) + 2), context);
}

test('native controls choose the selected profile session, not the latest other robot', () => {
  const context = vm.createContext({profileSelect: {value: 'rebot_b601_rs'},
    basePayload: x => x, isActiveSession: x => x.status === 'RUNNING',
    lastSessionByWorkflow: {record: 'quest'}, lastSessions: [
      {session_id: 'dual', profile_id: 'rebot_b601_rs', workflow: 'record', status: 'RUNNING', native_rebot: true},
      {session_id: 'quest', profile_id: 'rebot_b601_rs_quest', workflow: 'record', status: 'RUNNING', native_rebot: true},
    ]});
  load('sessionPayload', context);
  assert.equal(context.sessionPayload('record').session_id, 'dual');
  context.profileSelect.value = 'robotis_omx_ai';
  assert.equal(context.sessionPayload('record').session_id, '');
});

test('native editor survives refresh and OMX returns to its original controls', () => {
  const elements = {};
  const $ = id => elements[id] ||= {value: '', dataset: {}, disabled: false,
    classList: {toggle(name, value) { this[name] = value; }}, closest() { return null; }};
  const context = vm.createContext({$, document: {querySelectorAll: () => []}, fpsInput: $('fps')});
  load('renderRebotSettings', context);
  const data = {rebot_native_settings: {rebot_b601_rs: {python: '/native/python', config: {fps: 30}}}};
  context.renderRebotSettings(data, {profile_id: 'rebot_b601_rs'});
  assert.equal($('lerobot-rebot-python').value, '/native/python');
  assert.equal($('fps').value, '30');
  assert.equal($('training-card').classList['rebot-hidden'], true);
  assert.notEqual($('manipulation-agent-card').classList['rebot-hidden'], true);
  $('lerobot-rebot-config').value = 'operator edit';
  context.renderRebotSettings(data, {profile_id: 'rebot_b601_rs'});
  assert.equal($('lerobot-rebot-config').value, 'operator edit');
  context.renderRebotSettings(data, {profile_id: 'robotis_omx_ai'});
  assert.equal($('device-port-setup').classList.hidden, false);
  assert.equal($('training-card').classList['rebot-hidden'], false);
  assert.equal($('btn-train-start').disabled, false);
});

test('episode controls require a matching active recording and a known session list', () => {
  const session = {session_id:'r1',workflow:'record',profile_id:'b601',mode:'live',status:'RECORDING'};
  const c = vm.createContext({sessionListKnown:true, lastSessions:[session],
    profileSelect:{value:'b601'},modeSelect:{value:'live'}});
  load('recordForProfile', c);
  for (const status of ['RUNNING','RECORDING','READY','EPISODE_COMPLETE']) {
    session.status = status;
    assert.equal(c.recordForProfile(),session);
  }
  for (const status of ['STARTING','FINISHING','STOPPED','FAILED','UNKNOWN',undefined]) {
    session.status = status;
    assert.equal(c.recordForProfile(),undefined);
  }
  session.status = 'RUNNING';
  for (const [key,value] of Object.entries({profile_id:'omx',workflow:'teleop',mode:'test',session_id:''})) {
    c.lastSessions = [{...session,[key]:value}];
    assert.equal(c.recordForProfile(),undefined);
  }
  c.lastSessions = [session];
  c.sessionListKnown = false;
  assert.equal(c.recordForProfile(),undefined);
});

test('dataset split suggestions use the current count and preserve manual edits', () => {
  const field = {dataset:{}};
  const info = {total_episodes:26};
  const c = vm.createContext({datasetManageSplitSpecInput:field,
    datasetManageSplitSourceInput:{value:'one'},managedSources:new Map([['one',info]])});
  load('suggestSplit', c);
  c.suggestSplit();
  assert.equal(field.value,'train=0-19\nval=20-25');
  field.dataset.edited = 'true';
  field.value = 'custom=0';
  info.total_episodes = 1;
  c.suggestSplit();
  assert.equal(field.value,'custom=0');
  c.suggestSplit(true);
  assert.equal(field.value,'train=0');
  info.total_episodes = 0;
  c.suggestSplit();
  assert.equal(field.value,'');
});

test('episode range preview distinguishes inclusive ranges, slices, overlaps and bounds', () => {
  const c = vm.createContext({});
  load('episodeSelection', c);
  const result = c.episodeSelection('0-2,2:5,7-9',8);
  assert.deepEqual([...result.ids],[0,1,2,3,4,7]);
  assert.equal(result.duplicate,1);
  assert.equal(result.outside,2);
  assert.ok(c.episodeSelection('5-2',8).error);
  assert.equal(c.episodeSelection('all',8).ids.size,8);
});

test('a blocked Isaac job cannot replace the last successful output', () => {
  const elements = {};
  const c = vm.createContext({$:id => elements[id] ||= {}, updateWorkspaceSummary:()=>{}});
  load('reportIsaacJob', c);
  c.reportIsaacJob({job_id:'a',status:'COMPLETED',summary:{dataset_path:'ds1',output_root:'/first'}});
  c.reportIsaacJob({job_id:'b',status:'BLOCKED',dataset_path:'ds2',output_root:'/other'});
  assert.match(elements['isaac-last-output'].textContent,/a · ds1 · \/first/);
  assert.match(elements['isaac-job-evidence'].textContent,/b · BLOCKED · ds2 · \/other/);
});
