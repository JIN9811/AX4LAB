const test = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const ui = require("../../web/static/virtual_lab_progress.js");
const { summary } = require("../../web/static/tool_evidence.js");
const locale = "en-US";

test("Virtual Lab has English status, comparison and plot controls", () => {
  const page = readFileSync(join(__dirname, "../../web/static/virtual-lab-progress.html"), "utf8");
  assert.match(page, /<html lang="en">/);
  assert.match(page, /Follow latest run/);
  assert.match(page, /Compare with/);
  assert.match(page, /Force–displacement/);
  assert.match(page, /Job history/);
  assert.doesNotMatch(page, /[가-힣]/);
});

test("English tool history keeps run, owner and cycle counts distinct", () => {
  const row = (native, calls, queries) => ({
    executions: 5, native_responses: native, runtime_calls: calls, status_queries: queries
  });
  const data = {
    ...row(6,304,277), functions: 4, provider_finishes: 2,
    owners: { equipment: row(2,13,0), design: {...row(4,2,0), actions: { inspect_candidate: 2 }} },
    cycles: { 0: row(4,303,277), 1: row(2,1,0) }
  };
  const all = summary(data, {locale});
  assert.doesNotMatch(all, /[가-힣]/);
  for (const [label,value] of [["Native responses",6],["Tool requests",304],["Status queries",277]]) {
    assert.ok(all.includes(label + "</span><strong>" + value + "</strong>"));
  }
  assert.match(all, /Confirmed function calls · 4/);
  assert.match(all, /tool_calls · 2/);
  assert.match(all, /inspect_candidate × 2/);
  assert.match(summary(data, {locale,owner:"equipment"}), />13</);
  assert.doesNotMatch(summary(data, {locale,owner:"equipment"}), />304<|inspect_candidate/);
  assert.match(summary(data, {locale,loop:0}), />303</);
  assert.doesNotMatch(summary(data, {locale,loop:1}), />303<|>304</);
  assert.match(summary(data, {locale,loop:8}), /No executions recorded/);
  assert.match(summary({...data,partial:true}, {locale}), /Some records were unavailable/);
  assert.match(summary(row(0,0,0), {locale}), /Unverified/);
  assert.equal(summary(data), summary(data, {locale:"ko"}));
});

test("English measurements stay distinct from proposals and simulated results", () => {
  const s = {origin:"initial_design", phase:"propose_design", parameter:"strut_diameter_mm",
    value:1.65, unit:"mm", score:.42, score_unit:"MJ/m³", fidelity:"measured",
    next_value:1.57228, next_ordinal:3};
  const text = ui.searchNote(s,false,locale);
  assert.match(text,/Initial LHS.*Strut diameter 1.65 mm.*Measured score 0.42 MJ\/m³/);
  assert.match(text,/Cycle 3 proposal · Strut diameter 1.57228 mm/);
  assert.doesNotMatch(text, /[가-힣]/);
  assert.equal(ui.coordinate("site_count",108,undefined,locale),"Voronoi site count 108");
  const virtual = {coordinates:{wall_thickness_mm:0.85,cell_size_mm:7.2},score:0.00471,
    phase:"acquisition",score_unit:"J/g",fidelity:"synthetic"};
  const repeated = ui.searchNote(virtual,true,locale);
  assert.match(repeated,/Cell size 7.2 mm.*Wall thickness 0.85 mm.*Simulated score 0.00471 J\/g.*BO/);
  assert.match(repeated,/reused an earlier curve/);
  assert.doesNotMatch(repeated, /[가-힣]|Measured|undefined|NaN/);
  assert.equal(ui.searchNote({...virtual,fidelity:"measured"},false,locale),"");
  assert.equal(ui.searchNote(s), ui.searchNote(s,false,"ko-KR"));
});

test("English energy labels distinguish raw work and absorption at 50% strain", () => {
  const m = {energy_absorption_limit_reached:true,energy_absorption_limit_mm:25,
    energy_absorption_limit_strain:.5,energy_absorption_mJ:4841.425425,energy_absorption_50pct_mJ:10.473502,
    specific_energy_absorption_J_per_g:.00033451,energy_density_50pct_MJ_per_m3:.000083788};
  const text = m => ui.energyRows(m,locale).flat().join(" ");
  const result = text(m);
  assert.match(result,/25 mm.*corrected.*10\.47\d* mJ/);
  assert.match(result,/0\.00033451 J\/g/);
  assert.match(result,/0\.000083788 MJ\/m³/);
  assert.match(result,/Full-curve work · Raw force 4,841\.43 mJ/);
  assert.doesNotMatch(result, /[가-힣]/);
  const missed = text({...m,energy_absorption_limit_reached:false});
  assert.match(missed,/Target displacement not reached/);
  assert.doesNotMatch(missed,/J\/g|MJ\/m³|10\.47/);
  assert.deepEqual(ui.energyRows(m), ui.energyRows(m,"ko-KR"));
});
