"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../../web/static/bo.js"), "utf8");
const schema = "ax4lab.catalog_study.v1";

function workspace() {
  const controls = new Map();
  function get(id) {
    if (!controls.has(id)) controls.set(id, {
      value: "", hidden: false, textContent: "", events: {},
      addEventListener(name, callback) { this.events[name] = callback; },
    });
    return controls.get(id);
  }
  let response;
  const ctx = vm.createContext({
    document: {getElementById: get, querySelectorAll: () => []},
    window: {BOParameterSpaceEditor: {create: () => ({})}},
    fetch: async (url, options) => {
      assert.equal(url, "/api/bo/benchmark");
      const body = JSON.parse(options.body);
      assert.equal(body.mode, "test");
      assert.deepEqual(body.multi_fidelity_study, JSON.parse(get("mf-study-input").value));
      return {ok: true, json: async () => response};
    },
  });
  // Mount the real click handlers without starting config requests or an event stream.
  vm.runInContext(source.slice(0, source.lastIndexOf('setObjectiveAuthoringMode("ai");')), ctx);
  get("bo-strategy-input").value = "multi_fidelity_bo";
  return {get, async run(study) {
    response = {ok: true, benchmark: {strategies: {multi_fidelity_bo: study}}};
    get("mf-study-input").value = JSON.stringify({schema: study.schema});
    await get("btn-bo-benchmark").events.click();
  }};
}

const catalog = {
  schema, status: "proposal", metric_label: "Specific energy absorption", unit: "J/g",
  domain_package: {label: "Airless tire"}, direction: "maximize", parameter_label: "Offset",
  parameter_unit: "deg", target_means: [2, 3, 4.5], recommendation: 2, recommended_value: 5,
  next: {source: "fem", coordinate: 0, gain: 0.25, cost: 1},
};

test("synthetic catalog J/g and recorded SEA retain distinct proposal actions", async () => {
  const {run, get} = workspace();
  await run({status: "proposal", unit: "J/g", proposal_sha256: "recorded",
    next: {source: "utm", spoke_thickness_mm: 2.6, gain_j_per_g: 0.5, cost: 2}});
  assert.equal(get("btn-sea-draft").hidden, false);
  assert.match(get("bo-recommendation-label").textContent, /2.6 mm spoke/);
  await run(catalog);
  assert.equal(get("btn-sea-draft").hidden, true);
  assert.equal(get("bo-status-label").textContent, "Synthetic proposal ready");
  assert.match(get("bo-status-detail").textContent, /0.250 J\/g/);
  assert.equal(get("bo-best-score-label").textContent, "4.5 J/g predicted");
  assert.equal(get("bo-recommendation-label").textContent, "Offset 5 deg");
  assert.match(get("bo-recommendation-panel").textContent, /FEM · Offset 0 deg/);
});

test("stopped catalogs show the existing budget and retain the predicted optimum", async () => {
  const {run, get} = workspace();
  await run({...catalog, next: null, stop: "budget", status: "stopped", remaining_budget: 0.05});
  assert.equal(get("bo-status-label").textContent, "Budget exhausted");
  assert.equal(get("bo-status-detail").textContent, "Remaining synthetic budget 0.05");
  assert.equal(get("bo-recommendation-label").textContent, "Offset 5 deg");
  assert.equal(get("btn-sea-draft").hidden, true);
});
