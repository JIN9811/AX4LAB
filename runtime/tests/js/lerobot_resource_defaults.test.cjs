const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/static/lerobot.js', 'utf8');

test('Isaac workcell and OMX resources stay with their respective profiles', () => {
  const field = value => ({value, defaultValue:value, dataset:{}});
  const context = vm.createContext({
    isaacResourceDrafts: new Map(), isaacSyntheticIsaacLabPathInput:field(''),
    isaacSyntheticIsaacSimPythonInput:field(''), isaacSyntheticStagePathInput:field('omx.usda'),
  });
  const start = source.indexOf('function renderIsaacResources(');
  vm.runInContext(source.slice(start, source.indexOf('\n}', start) + 2),context);
  const data = {isaac_resources:{stage_path:'omx.usda'}, rebot_isaac_resources:{stage_path:'b601.usda'}};
  const stage = context.isaacSyntheticStagePathInput;
  context.renderIsaacResources(data,'rebot_b601_rs');
  assert.equal(stage.value, 'b601.usda');
  stage.value = 'workcell-r69-b313.usda';
  context.renderIsaacResources(data,'robotis_omx_ai');
  assert.equal(stage.value, 'omx.usda');
  context.renderIsaacResources(data,'rebot_b601_rs_quest');
  assert.equal(stage.value, 'b601.usda');
  context.renderIsaacResources(data,'rebot_b601_rs');
  assert.equal(stage.value, 'workcell-r69-b313.usda');
});

test('standard defaults use backend resources and preserve user paths', () => {
  const context = {
    setInputValue(el, value) { if (el) el.value = value; },
    setCheckboxValue() {}, syncIsaacLabMimicRgbdInputs() {}, syncExcludeFlaggedEpisodesCheckboxes() {},
  };
  for (const name of source.match(/\b\w+(?:Input|Select)\b/g)) context[name] = { value: '', dataset: {} };
  context.isaacSyntheticIsaacLabPathInput.dataset.resourceDefault = '/new checkout/lab';
  context.isaacSyntheticIsaacSimPythonInput.dataset.resourceDefault = '/configured/python.sh';
  context.isaacSyntheticStagePathInput.dataset.resourceDefault = '/new checkout/runtime/scene.usda';
  context.isaacSyntheticIsaacSimPythonInput.value = '/operator/python.sh';
  vm.createContext(context);
  const start = source.indexOf('function applyIsaacLabStandardDefaults(');
  vm.runInContext(source.slice(start, source.indexOf('\n}', start) + 2), context);
  context.applyIsaacLabStandardDefaults();
  assert.equal(context.isaacSyntheticIsaacLabPathInput.value, '/new checkout/lab');
  assert.equal(context.isaacSyntheticIsaacSimPythonInput.value, '/operator/python.sh');
  assert.equal(context.isaacSyntheticStagePathInput.value, '/new checkout/runtime/scene.usda');
  context.isaacSyntheticStagePathInput.value = '/operator/scene.usda';
  context.applyIsaacLabStandardDefaults();
  assert.equal(context.isaacSyntheticStagePathInput.value, '/operator/scene.usda');
});
