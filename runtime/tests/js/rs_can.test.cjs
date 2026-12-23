const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const can = '/api/manipulation/can';
const isWrite = request => request.method !== 'GET';
const settle = () => new Promise(resolve => setImmediate(resolve));
const pair = {left: 'LEFT1', right: 'RIGHT1'};
const adapters = [
  {serial:'RIGHT1', interface:'can0', up:true, bitrate:1000000},
  {serial:'LEFT1', interface:'can1', up:false, bitrate:500000},
  {serial:'LEFT2', interface:'can2', up:false, bitrate:null},
];

class Element {
  constructor(textContent = '', value = '') {
    Object.assign(this, {textContent, value, options:[], children:[], dataset:{}, parentElement:{}});
  }
  addEventListener(event, callback) { this[event] = callback; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.options = items; this.value = items[0]?.value || ''; }
  add(option) { this.options.push(option); }
  setAttribute() {}
  removeAttribute() {}
  closest() { return {firstChild: this.children[0] || {}}; }
}

async function workspace(overrides = {}) {
  const elements = new Map();
  const find = selector => {
    if (!elements.has(selector)) elements.set(selector, new Element());
    return elements.get(selector);
  };
  find('[data-task-target]').options = [new Element(), new Element()];
  const panel = find('manipulation-operations-tab');
  panel.dataset.capabilitiesEndpoint = '/capabilities';
  panel.querySelector = find;
  panel.classList = {contains: () => true};
  const state = {pair, adapters, provisioned:true, ready:false, error:'', ...overrides};
  const requests = [];
  const routes = {
    '/capabilities': {workspaces:[], services:[{id:'planning', label:'MoveIt', actions:['start']}],
      endpoints:{can, can_on:can+'/on', services:'/services', service_action:'/services/{id}/{action}'}},
    '/services': {services:{tasks:{connected:false}}, deployment:{source:'external', runtime_root:'/rs'}},
    '/services/planning/start': {success:false, not_dispatched:true, message:'Install CAN for <login>'},
    [can]: state,
    [can+'/on']: {...state, ready:true, adapters:adapters.map(a => ({...a, up:true, bitrate:1000000}))},
  };
  let poll;
  vm.runInNewContext(fs.readFileSync('web/static/manipulation_bridge.js', 'utf8'), {
    document:{getElementById:find, createElement:() => new Element()},
    location:{hash:''}, Option:Element, MutationObserver:class { observe() {} },
    setInterval:f => { poll = f; },
    fetch:async (url, {method = 'GET', body}) => {
      requests.push({url, method, body:body && JSON.parse(body)});
      const data = await routes[url];
      return {ok:!!data && !data.detail, json:async () => structuredClone(data)};
    },
  });
  await settle();
  return {state, requests, routes, poll:async () => { poll(); await settle(); },
    left:find('[data-can-left]'), right:find('[data-can-right]'), save:find('[data-can-save]'),
    on:find('[data-can-on]'), status:find('[data-can-status]'), setup:find('[data-can-setup]'), find};
}

test('opening Operations reads CAN without writes and binds live ports by serial', async () => {
  const {requests:requestsOnLoad, left, right, on, save, find} = await workspace();
  assert.equal(requestsOnLoad.filter(isWrite).length, 0);
  assert.ok(requestsOnLoad.some(r => r.url === can));
  assert.equal(left.value, 'LEFT1');
  assert.equal(right.value, 'RIGHT1');
  assert.match(find('[data-can-left-link]').textContent, /can1.*DOWN.*500 kbit\/s/);
  assert.match(find('[data-can-right-link]').textContent, /can0.*UP.*1 Mbit\/s/);
  assert.equal(on.disabled, false);
  assert.equal(save.disabled, true);
});

test('dirty choices survive polling, save only serials and require separate activation', async () => {
  const {left, save, on, state, routes, poll, requests, status} = await workspace();
  left.value = 'RIGHT1';
  left.change();
  assert.equal(save.disabled, true);
  assert.equal(on.disabled, true);
  left.value = 'LEFT2';
  left.change();
  await poll();
  assert.equal(left.value, 'LEFT2');
  assert.equal(save.disabled, false);
  assert.equal(on.disabled, true);
  state.pair = {left:'LEFT2', right:'RIGHT1'};
  routes[can+'/on'].pair = state.pair;
  await save.click();
  assert.deepEqual(requests.filter(isWrite), [{method:'PUT', url:can, body:{left:'LEFT2', right:'RIGHT1'}}]);
  assert.equal(on.disabled, false);
  await on.click();
  assert.deepEqual(requests.filter(isWrite)[1], {method:'POST', url:can+'/on', body:{}});
  assert.match(status.textContent, /Ready/);
  assert.equal(on.disabled, true);
});

test('missing or ambiguous serial cannot be activated, provisioning never prevents registration', async () => {
  const {left, on, save, setup, poll, state, requests} = await workspace({provisioned:false});
  assert.equal(setup.hidden, false);
  assert.equal(on.disabled, true);
  left.value = 'LEFT2';
  left.change();
  assert.equal(save.disabled, false);
  state.adapters = adapters.slice(0,2);
  await poll();
  assert.equal(left.value, 'LEFT2');
  assert.equal(save.disabled, true);
  state.adapters = [...adapters, {...adapters[2], interface:'can3'}];
  await poll();
  assert.equal(save.disabled, true);
  assert.equal(requests.filter(isWrite).length, 0);
});

test('CAN errors reach the operator without automatic retries', async () => {
  const {routes, status, on, poll, requests} = await workspace();
  routes[can+'/on'] = {detail:'Adapter busy'};
  await on.click();
  await poll();
  assert.match(status.textContent, /Adapter busy/);
  assert.equal(requests.filter(isWrite).length, 1);
});

test('a failed CAN On cannot mask a newer fault or a verified recovery', async () => {
  const {routes, state, status, on, poll, requests} = await workspace();
  routes[can+'/on'] = {detail:'Adapter busy'};
  await on.click();
  state.error = 'Controller bus off';
  await poll();
  assert.match(status.textContent, /Controller bus off/);
  assert.equal(on.disabled, true);
  Object.assign(state, {ready:true, error:'', adapters:adapters.map(a => ({...a, up:true, bitrate:1000000}))});
  await poll();
  assert.match(status.textContent, /Ready/);
  assert.doesNotMatch(status.textContent, /Adapter busy|Controller bus off/);
  assert.equal(status.dataset.connected, true);
  assert.equal(requests.filter(isWrite).length, 1);
});

test('a failed preflight blocks CAN On but a healthy existing pair needs no setup', async () => {
  const {status, on, setup, state, poll} = await workspace({error:'Wrong bitrate'});
  assert.match(status.textContent, /Wrong bitrate/);
  assert.equal(on.disabled, true);
  Object.assign(state, {error:'', ready:true, provisioned:false});
  await poll();
  assert.match(status.textContent, /Ready/);
  assert.doesNotMatch(status.textContent, /required/);
  assert.equal(setup.hidden, false);
});

test('unavailable CAN status fails closed without breaking other service controls', async () => {
  const {routes, status, on, save, left, poll, find} = await workspace();
  routes[can] = {detail:'Local access only'};
  await poll();
  assert.match(status.textContent, /Local access only/);
  assert.equal(on.disabled, true);
  assert.equal(save.disabled, true);
  assert.equal(left.disabled, true);
  assert.equal(find('[data-manipulation-status]').textContent, '');
});

test('planning preflight error reaches the operator', async () => {
  const {find} = await workspace();
  const [, , actions] = find('[data-manipulation-services]').children[0].children;
  await actions.children[0].click();
  assert.match(find('[data-manipulation-status]').textContent, /Install CAN for <login>/);
});

test('a stale status response never supersedes an explicit CAN On', async () => {
  const {routes, status, on, poll} = await workspace();
  let finish;
  routes[can] = new Promise(resolve => { finish = resolve; });
  await poll();
  await on.click();
  finish({...routes[can+'/on'], ready:false});
  await settle();
  assert.match(status.textContent, /Ready/);
  assert.equal(on.disabled, true);
});
