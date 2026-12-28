const test = require('node:test');
const assert = require('node:assert/strict');
const {address, outcome, tokens} = require('../../web/static/agent_evaluation.js');

test('run and cycle stay in the read endpoint', () => {
  assert.equal(address('run:one', '2'), '/api/runs/run%3Aone/agent-evaluation?cycle=2');
  assert.equal(address('run-1', ''), '/api/runs/run-1/agent-evaluation');
});

test('outcomes distinguish accepted results from deferrals and missing receipts', () => {
  assert.equal(outcome({completed: 6}), '—');
  assert.equal(outcome({owner_results: {accepted: 3, unsuccessful: 2, deferred: 1}}), '3 / 6');
  assert.equal(tokens({usage_calls: 0}), '—');
  assert.equal(tokens({usage_calls: 1, prompt_tokens: 0, completion_tokens: 0}), '0');
  assert.equal(tokens({usage_calls: 2, prompt_tokens: 1800, completion_tokens: 15}), '1,815');
});
