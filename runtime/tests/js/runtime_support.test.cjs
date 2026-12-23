const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/static/planning.js', 'utf8');
function setup(agent = 'design', pending = []) {
  const context = vm.createContext({
    liveSelectedAgent: agent, liveRunArtifacts: [{name: 'plot.png'}], liveApprovals: {pending},
    liveAgentNeedsChatPanel: id => ['orchestrator', 'objective', 'guardian', 'knowledge'].includes(id),
    renderDashboardMetric: (label, value, meta, tone) => `[${label}:${value}:${tone}]`,
    renderDashboardCard: (title, body) => `<section><h4>${title}</h4>${body}</section>`,
    renderAgentSpecializedDashboardSections: () => '<section>Original agent cards</section>',
  });
  for (const name of ['renderStageProgressCard', 'renderBackendConnectionCard', 'renderDashboardRows',
    'renderEvidenceWarningsCard', 'renderArtifactDashboardCard', 'renderDecisionRegisterCard',
    'renderRuntimeSignalGraph', 'renderRouteGraphDashboard', 'renderReportList']) context[name] = () => name;
  for (const name of ['renderRuntimeSupportCard', 'renderLiveDashboardReportSections', 'syncLiveReportAttributes']) {
    const start = source.indexOf(`function ${name}(`);
    vm.runInContext(source.slice(start, source.indexOf('\n}', start) + 2), context);
  }
  return context;
}
const report = {state: {stage: 'equipment'}, warnings: [], artifactItems: [], messages: [], events: []};
test('orchestrator keeps its report without rendering runtime support', () => {
  const context = setup('orchestrator', [{}]);
  context.renderRuntimeSupportCard = () => { throw new Error('Orchestrator must not render support'); };
  const html = context.renderLiveDashboardReportSections({}, {...report, warnings:['attention']}, 'running', 'Orchestrator');
  assert.match(html, /Original agent cards/);
  assert.doesNotMatch(html, /Runtime Support|runtime-support-detail/);
});
test('other agents keep specialized cards and one collapsed runtime support', () => {
  for (const agent of ['objective', 'design', 'specimen', 'vision', 'manipulation', 'equipment', 'analysis', 'knowledge', 'bo', 'guardian']) {
    const html = setup(agent).renderLiveDashboardReportSections({}, report, 'running', agent);
    assert.equal((html.match(/<h4>Runtime Support<\/h4>/g) || []).length, 1, agent);
    assert.match(html, /Original agent cards/);
    assert.match(html, /<details class="runtime-support-detail">/);
    assert.doesNotMatch(html, /<details[^>]* open/);
    for (const label of ['Stage', 'Warnings', 'Artifacts', 'Approvals']) assert.match(html, new RegExp(`\\[${label}:`));
    for (const title of ['Backend Trace', 'Warnings', 'Artifacts', 'Approvals / Decisions']) assert.ok(html.includes(`<h4>${title}</h4>`));
  }
});
test('warnings and pending approvals remain highlighted while collapsed', () => {
  const html = setup('design', [{}]).renderRuntimeSupportCard({...report, warnings: ['attention']}, 'waiting');
  const summary = html.slice(0, html.indexOf('</summary>'));
  assert.match(summary, /Warnings:1:warning/);
  assert.match(summary, /Approvals:1:warning/);
});
test('control-agent route and signals remain available under details', () => {
  const html = setup('guardian').renderRuntimeSupportCard(report, 'waiting');
  assert.match(html, /renderRouteGraphDashboard/);
  assert.match(html, /renderRuntimeSignalGraph/);
});
test('report refresh preserves opened support details', () => {
  const removed = [];
  const current = {attributes: [{name: 'open'}], matches: selector => selector.includes('.runtime-support-detail'),
    removeAttribute: name => removed.push(name)};
  setup().syncLiveReportAttributes(current, {attributes: [], hasAttribute: () => false});
  assert.deepEqual(removed, []);
});

test('a Live report repaint leaves the mounted tool history intact and still rebinds run attributes',()=>{
  const ctx=setup('design');
  ctx.AX4LABToolEvidence=require('../../web/static/tool_evidence.js');
  for(const name of ['liveReportPreserveKey','patchLiveReportNode']){
    const start=source.indexOf('function '+name+'(');
    vm.runInContext(source.slice(start,source.indexOf('\n}',start)+2),ctx);
  }
  const container=run_id=>{
    const html=ctx.renderRuntimeSupportCard({...report,state:{run_id,stage:'design'}},'running');
    const tag=html.match(/<ax-tool-evidence\b[^>]*>/)[0];
    const attrs=new Map([...tag.matchAll(/(data-[\w-]+)="([^"]*)"/g)].map(m=>[m[1],m[2]]));
    return {nodeType:1,tagName:'AX-TOOL-EVIDENCE',childNodes:[],
      get attributes(){return Array.from(attrs,([name,value])=>({name,value}));},
      getAttribute:k=>attrs.get(k),hasAttribute:k=>attrs.has(k),setAttribute:(k,v)=>attrs.set(k,v),
      removeAttribute:k=>attrs.delete(k)};
  };
  const mounted=container('run-1');
  mounted.childNodes.push({remove:()=>assert.fail('report patch discarded the tool-history component output')});
  const result={structureChanged:false};
  ctx.patchLiveReportNode(mounted,container('run-1'),result);
  assert.equal(result.structureChanged,false);
  ctx.patchLiveReportNode(mounted,container('run-2'),result);
  assert.equal(mounted.getAttribute('data-run'),'run-2');
});

test('ending polling preserves the same tool history, while a changed run clears stale numbers',()=>{
  let Evidence;
  const sandbox={HTMLElement:class {},customElements:{get:()=>undefined,define:(_,type)=>{Evidence=type;}}};
  vm.runInNewContext(fs.readFileSync('web/static/tool_evidence.js','utf8'),sandbox);
  const node=new Evidence();
  let clears=0,refreshes=0;
  Object.assign(node,{isConnected:true,replaceChildren:()=>clears++,refresh:()=>refreshes++});
  node.attributeChangedCallback('data-active','1',null);
  assert.equal(clears,0);
  assert.equal(refreshes,1);
  for(const key of ['data-run','data-owner','data-loop']) node.attributeChangedCallback(key,'previous','next');
  assert.equal(clears,3);
  assert.equal(refreshes,4);
});
