const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/static/planning.js', 'utf8');

test('startup replaces restored DSN selection with ORC report without changing subsequent selections', () => {
  const match = source.match(/function initializeLiveAgentLanding\(\) \{[\s\S]*?\n\}/);
  assert.ok(match, 'dedicated startup selection exists');
  const c = {window: {}, location: {hash:''}, liveSelectedAgent:'design', liveReportPage:'attention', liveSelectedEventKey:'old',
    liveSelectedReportSectionTitle:'Design', setLiveView:view=>{c.view=view;}};
  vm.runInNewContext(match[0], c);
  c.initializeLiveAgentLanding();
  assert.equal(c.liveSelectedAgent, 'orchestrator');
  assert.equal(c.liveReportPage, 'agent');
  assert.equal(c.view, 'report');
  c.liveSelectedAgent = 'specimen';
  assert.equal(c.liveSelectedAgent, 'specimen');
  c.location.hash='#virtual-lab';
  c.initializeLiveAgentLanding();
  assert.equal(c.view, 'virtual_lab');
  c.location.hash='#live-route-planning';
  c.initializeLiveAgentLanding();
  assert.equal(c.view, 'graph');
  c.window.AX4LABReplay=true;
  c.initializeLiveAgentLanding();
  assert.equal(c.view, 'report');
  assert.match(source, /restoreCachedPlanningState\(\);\s*initializeLiveAgentLanding\(\);/);
  const start=source.indexOf('async function initializeLiveGuiRuntime()');
  const replay=source.lastIndexOf('if (window.AX4LABReplay) {');
  assert.ok(start>0 && replay>start);
  assert.equal((source.slice(start,replay).match(/initializeLiveAgentLanding\(\);/g)||[]).length,1);
  assert.match(source.slice(replay),/AX4LABReplay\.start\(\{[\s\S]*?initialize: async \(\) => \{[^}]*?await refreshLiveAgentManifest[\s\S]*?initializeLiveAgentLanding\(\);\s*setupOrcChartHydrationMonitor\(\);/);
  assert.equal((source.match(/initializeLiveAgentLanding\(\);/g)||[]).length,2);
});
