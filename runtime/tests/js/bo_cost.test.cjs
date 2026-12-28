"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const sandbox = {window: {}};
vm.runInNewContext(fs.readFileSync("agents/bo/frontend/live_report.js", "utf8"), sandbox);
const ui = sandbox.window.AX4LABBOUI.createFrontend({
  latestReportBoResult: report => report,
  runtimeRows: rows => rows.map(row => row.join(" ")).join("\n"),
  boOptimizationPhase: report => report.optimization_phase,
  renderReportList: () => "",
  renderRuntimeValue: value => String(value ?? "-"),
});

test("numeric and catalog recommendations show cost estimates without fabricating missing fields", () => {
  const recommendation = {cost_aware: {
    applied: true, estimates: {print_s: 1800, material_g: 11.5, failure_probability: .075},
  }};
  const numeric = {ok: true, optimization_phase: "acquisition", recommendation};
  const catalog = {
    ...numeric, optimization_phase: "propose_design", catalog_search: {parameter: "count"},
    decision: {assessment: "catalog_measurements"}, next_design_request: {index: 4, value: 12},
  };
  for (const report of [numeric, catalog]) {
    const view = ui.renderReport(report);
    assert.match(view, /Selection Cost-aware BO/);
    assert.match(view, /Estimated print time 1800 s/);
    assert.match(view, /Estimated material 11.5 g/);
    assert.match(view, /Estimated failure risk 7.5%/);
    const noEvidence = ui.renderReport({...report, recommendation: {cost_aware: {applied: false, estimates: {}}}});
    assert.match(noEvidence, /Performance only/);
    assert.doesNotMatch(noEvidence, /Estimated|NaN|undefined/);
  }
});
