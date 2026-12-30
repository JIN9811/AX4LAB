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

test('Physical Skills selects the same dataset and robot for training, status and cancellation only', () => {
  const data = {repo_id:'skills-train/demo-r2', path:'/tmp/demo/r2/lerobot', profile_id:'rebot_b601_rs',
    instruction:'Pick a specimen', physical_skill:true};
  const context = vm.createContext({skillTrainingSource:data, profileSelect:{value:'robotis_omx_ai'},
    basePayload: overrides=>({profile_id:'robotis_omx_ai',...overrides}), trainResumeInput:{},
    boolValue:()=>false,trainDatasetRepoValue:()=>'original/set',
    managedSources:new Map([[data.repo_id,data]]), lastSessionByWorkflow:{train:'omx_train'},
    isActiveSession:()=>true, lastSessions:[
      {session_id:'b601_train',workflow:'train',profile_id:'rebot_b601_rs'},
      {session_id:'omx_train',workflow:'train',profile_id:'robotis_omx_ai'},
    ]});
  for(const fn of ['trainPayload','sessionPayload','datasetManageSelectedRepo','datasetManageSource'])load(fn,context);
  assert.equal(context.datasetManageSource({value:data.repo_id}).dataset_path,data.path);
  assert.equal(context.trainPayload().dataset_path,data.path);
  assert.equal(context.trainPayload().profile_id,data.profile_id);
  assert.equal(context.sessionPayload('train').session_id,'b601_train');
  assert.equal(context.sessionPayload('record').profile_id,'robotis_omx_ai');
  context.skillTrainingSource=null;
  assert.equal(context.trainPayload().dataset_repo_id,'original/set');
  assert.equal(context.sessionPayload('train').session_id,'omx_train');
});

test('native editor survives refresh and OMX returns to its original controls', () => {
  const elements = {};
  const $ = id => elements[id] ||= {value: '', dataset: {}, disabled: false,
    classList: {toggle(name, value) { this[name] = value; }}, closest() { return null; }};
  const variants = ['rebot', 'omx', 'quest'].map(kind => {
    const node = $(kind);
    node.dataset.profileUi = kind;
    return node;
  });
  const context = vm.createContext({$, document: {querySelectorAll: selector =>
    selector === '[data-profile-ui]' ? variants : []}, fpsInput: $('fps')});
  load('renderRebotSettings', context);
  const data = {rebot_native_settings: {rebot_b601_rs: {python: '/native/python', config: {fps: 30}}}};
  context.renderRebotSettings(data, {profile_id: 'rebot_b601_rs'});
  assert.equal($('lerobot-rebot-python').value, '/native/python');
  assert.equal($('fps').value, '30');
  const template = fs.readFileSync(require('node:path').join(__dirname, '../../web/templates/lerobot.html'), 'utf8');
  const nav = template.match(/<nav class="panel lerobot-quick-nav"[\s\S]*?<\/nav>/)[0];
  const sections = [...nav.matchAll(/href="#([^"]+)"/g)].map(m => m[1]);
  assert.equal(sections.length, 12);
  function checkSections() {
    for (const id of [...sections, 'isaac-lab-tab-button']) {
      assert.notEqual($(id).classList['rebot-hidden'], true, id);
      assert.notEqual($(id).classList.hidden, true, id);
      assert.notEqual($(id).hidden, true, id);
    }
    assert.equal($('btn-train-start').disabled, false);
  }
  checkSections();
  assert.deepEqual(variants.map(n => n.classList['rebot-hidden']), [false,true,true]);
  $('lerobot-rebot-config').value = 'operator edit';
  context.renderRebotSettings(data, {profile_id: 'rebot_b601_rs'});
  assert.equal($('lerobot-rebot-config').value, 'operator edit');
  context.renderRebotSettings(data, {profile_id: 'rebot_b601_rs_quest'});
  checkSections();
  assert.deepEqual(variants.map(n => n.classList['rebot-hidden']), [false,true,false]);
  context.renderRebotSettings(data, {profile_id: 'robotis_omx_ai'});
  checkSections();
  assert.deepEqual(variants.map(n => n.classList['rebot-hidden']), [true,false,true]);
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

const b601 = vm.runInNewContext(fs.readFileSync(require('node:path').join(__dirname,
  '../../web/static/lerobot_b601.js'), 'utf8') + '\nB601Panel');

test('B601 telemetry uses the last completed SENT frame and preserves signed gripper values', () => {
  const frame = b601.readFrame('NAME | SENT °\nleft_gripper.pos | -269.60\nright_gripper.pos | 0.00\n' +
    '\x1b[17ATeleop loop time: 33.44ms (30 Hz)\nNAME | SENT °\nleft_gripper.pos | -250.00\n');
  assert.equal(frame.values.get('left_gripper'), -269.6);
  assert.equal(frame.values.get('right_gripper'), 0);
  assert.equal(frame.rate, '30');
  assert.equal(b601.readFrame('Teleop loop time: 34.05ms (29 Hz)').values.size, 0);
  assert.equal(b601.readFrame('').rate, null);
});

test('B601 evidence includes wrist cameras without swapping physical ports', () => {
  const config = { robot: {left_arm_config:{port:'can1',cameras:{wrist:{}}},
    right_arm_config:{port:'can0',cameras:{wrist:{}}}, cameras:{front:{}}},
    teleop:{swap_arms:true}, fps:30 };
  assert.equal(b601.summary(config), 'Crossed · can1 / can0 · Front + Left wrist + Right wrist · 30 FPS');
  config.teleop.swap_arms = false;
  assert.match(b601.summary(config), /^Direct · can1 \/ can0/);
});
