const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');

test('Knowledge shows only qualified performance examples and preserves older report views', () => {
  const browser = {AX4LABKnowledgePanels:{patterns:()=>''}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../../agents/core/knowledge/frontend/live_report.js'),'utf8'), {window:browser});
  const view = browser.AX4LABKnowledgeUI.createFrontend({
    latestKnowledgePayload:()=>({}), latestKnowledgeReport:report=>report, latestKnowledgeContext:()=>({}),
    runtimeRows:JSON.stringify, renderReportList:()=>'', renderKnowledgeActivityCard:()=>'',
    renderLiveKnowledgeSummary:()=>'', renderDashboardCard:(title,body)=>body, renderDashboardRows:JSON.stringify
  });
  const report = {experiment_history:{total:2, by_source:{synthetic:2}, distinct_raw_data:1,
    repeated_raw_data:1, usable_measurements:0, examples:[], unit:'N'}};
  for (const render of [view.renderReport, view.renderDashboard]) {
    assert.doesNotMatch(render({}), /Matching records/);
    assert.match(render(report), /Repeated files/);
    assert.doesNotMatch(render(report), /Best mean/);
    assert.match(render({experiment_history:{...report.experiment_history, usable_measurements:1,
      examples:[{value:4.2,replicates:1,record_id:'abc'}]}}), /4\.2 N/);
  }
});
