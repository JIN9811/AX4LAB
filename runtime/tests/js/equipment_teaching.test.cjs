const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

test('failed session switch cannot send coaching to the previously selected session', async () => {
  const nodes = new Map();
  const node = id => {
    if (!nodes.has(id)) nodes.set(id, {
      id, disabled: false, value: '', files: [], dataset: {}, selectedOptions: [{}],
      textContent: '', innerHTML: '',
      replaceChildren() { this.innerHTML = ''; this.textContent = ''; }
    });
    return nodes.get(id);
  };
  const calls = [];
  const session = id => ({ id, title: id, revision: 1, attempts: [] });
  const source = id => ({ title: id, coaching: [], evidence: [], images: [] });
  const context = {
    document: { getElementById: node }, location: { search: '' },
    crypto: { randomUUID: () => 'fixture' }, console, URLSearchParams, setTimeout,
    fetch: async (url, options) => {
      calls.push({ url, method: options?.method || 'GET' });
      const endpoint = url.replace('/api/equipment/teaching', '');
      let result;
      if (endpoint === '/targets') result = { targets: [] };
      else if (endpoint === '/sessions') result = { sessions: [session('A'), session('B')] };
      else if (endpoint === '/sessions/B/source') return {
        ok: false, status: 503, json: async () => ({ detail: 'source temporarily unavailable' })
      };
      else if (endpoint.endsWith('/source')) result = source(endpoint.split('/')[2]);
      else result = session(endpoint.split('/')[2]);
      return { ok: true, json: async () => result };
    }
  };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../../web/static/equipment_teaching.js'), 'utf8'), context);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(node('title').textContent, 'A');
  assert.equal(node('add-coaching').disabled, false);
  node('session').value = 'B';
  await node('session').onchange();
  assert.equal(node('session').value, 'B');
  assert.equal(node('add-coaching').disabled, true);
  assert.equal(node('generate').disabled, true);
  assert.equal(node('download').disabled, true);
  assert.notEqual(node('title').textContent, 'A');
  assert.equal(node('evidence').innerHTML, '');
  assert.equal(node('history').innerHTML, '');
  assert.equal(node('status').textContent, 'source temporarily unavailable');
  assert.equal(calls.filter(call => call.method === 'POST').length, 0);
});
