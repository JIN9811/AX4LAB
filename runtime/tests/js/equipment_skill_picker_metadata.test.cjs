const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

test('the existing picker renders the registered model and preserves exact option bindings', async () => {
  const fields = new Map();
  const document = { getElementById(id) {
    if (!fields.has(id)) fields.set(id, { value: '', innerHTML: '', dataset: {}, addEventListener() {} });
    return fields.get(id);
  } };
  const profile = 'fixture-profile';
  const skill = { name: 'Measure', skill_id: 'test-skill', version: '1.2.3', lifecycle: 'deployed', target_profile: profile,
    equipment: { label: 'Bench', manufacturer: 'Example', model: 'Test <A>' } };
  const block = { id: 'read', label: 'Measure', skill: { skill_id: skill.skill_id, skill_version: skill.version }, agentic: {}, vision: {} };
  const seen = [];
  async function fetch(url, options) {
    assert.equal(options.method || 'GET', 'GET');
    seen.push(url);
    const payload = url === '/api/equipment/profiles' ? { profiles: [{ profile_id: profile, label: 'Bench' }] }
      : { flow: { blocks: [block] }, skills: [skill, { ...skill, skill_id: 'retired', enabled: false }] };
    return { ok: true, json: async () => payload };
  }
  document.getElementById('equipment-manager-profile').value = profile;
  const script = fs.readFileSync(path.join(__dirname, '../../web/static/equipment_agent_manager.js'), 'utf8');
  vm.runInNewContext(script, { document, window: {
    ATREquipmentBranchModules: require('../../web/static/equipment_branch_modules.js'),
    addEventListener() {}
  }, fetch, URLSearchParams,
    location: { search: '?profile_id=' + profile } });
  await new Promise(setImmediate);
  assert.deepEqual(seen, ['/api/equipment/profiles', `/api/equipment/profiles/${profile}/skill-flow`]);
  const html = document.getElementById('equipment-manager-blocks').innerHTML;
  assert.match(html, /value="test-skill@@1.2.3" selected>Measure · 1.2.3 · Bench · Example · Test &lt;A&gt;<\/option>/);
  assert.doesNotMatch(html, /retired|Test <A>/);
});
