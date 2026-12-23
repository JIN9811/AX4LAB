const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/static/planning.js','utf8');
const inject = (ctx, name) => {
  const start = source.indexOf(`function ${name}(`);
  vm.runInContext(source.slice(start, source.indexOf('\n}',start)+2), ctx);
};
const number = value => value == null || value === '' ? null : Number.isFinite(Number(value)) ? Number(value) : null;

function catalog(path, overrides={}) {
  return {path, name:path.split('/').pop(), run_id:'run', url:'/api/runs/run/artifact-file/'+path, ...overrides};
}

function designContext(files, extra={}) {
  const ctx = vm.createContext({window:{}, liveRunArtifacts:files, dashboardFiniteNumber:number,
    latestSpecimenAgentReport:()=>({}), latestSpecimenFabricationReport:()=>({}),
    latestSpecimenFabricatedPacket:()=>({}), designCandidateRows:()=>[], designSelectedCandidate:()=>({}),
    escapeHtml:String, compactText:String, ...extra});
  for (const name of ['designCatalogArtifactUrl','designSpecimenIdFromPath','designCandidateIdFromSpecimenId',
    'designLoopIndexFromIds','mergeDesignActualSpecimenRecord','designActualSpecimenRows',
    'designRunArtifactUrlFromPath','designReportRunId','selectSpecimenDesignPreviewRecord',
    'designSafeImageUrl','designCandidateCaptureUrl','designCandidateStatusText','designCandidateTone',
    'designCandidateCaptureMode','designCaptureImageUrl','renderDesignEmpty','renderDesignCaptureImage',
    'renderDesignSpecimenMetricStrip','renderDesignCandidateCards']) inject(ctx, name);
  return ctx;
}

test('one fixed set of fields before and after generation, without design proxy values', () => {
  const ctx = vm.createContext({dashboardFiniteNumber:number,escapeHtml:String});
  inject(ctx,'renderDesignSpecimenMetricStrip');
  const before = ctx.renderDesignSpecimenMetricStrip({cell_size_mm:7,wall_thickness_mm:0.8,
    expected_mass_g:999,expected_print_time_min:888,expected_objective_proxy_score:0.9});
  const after = ctx.renderDesignSpecimenMetricStrip({__actual_specimen:true,cell_size_mm:7,wall_thickness_mm:0.8,
    stl_path:'part.stl',gcode_path:'part.gcode.3mf',design_evaluation:{validity:{status:'pass'}},
    specimen_geometry:{mass_g:14.57,mass_source:'slicer'},duration_evidence:{source:'slicer',duration_min:126.6167},
    performance_evidence:{value:5.7227,unit:'J/g'}});
  const labels = html => [...html.matchAll(/<b>(.*?)<\/b>/g)].map(match=>match[1]);
  assert.deepEqual(labels(before),labels(after));
  assert.equal(labels(after).length,8);
  assert.ok(labels(after).includes('Print time'));
  assert.doesNotMatch(after, /Print time \(slicer\)/);
  assert.doesNotMatch(before,/999|888|0\.9|OBJ|RSK|INF/);
  assert.match(before,/Awaiting analysis/);
  for(const value of ['7 mm','0.8 mm','14.57 g','126.617 min','5.723 J/g','Ready']) assert.ok(after.includes(value),value);
});

test('archived generation, slicer and analysis are joined by specimen, cached, and run scoped', async () => {
  const payloads = {
    '/spec':{run_id:'run',specimen_id:'s1',experiment_spec:{candidate_id:'c1',cell_size_mm:7,wall_thickness_mm:0.8,geometry_type:'gyroid'}},
    '/spc':{data:{specimen_result:{run_id:'run',specimen_id:'s1',sliced_path:'part.gcode.3mf',
      expected_print_time_min:999,slicer_result:{ok:true,estimated_print_time_sec:4200,estimated_mass_g:14.57}}}},
    '/anl':{ok:true,specimen_id:'s1',objective_score:5.7227,bo_observation:{unit:'J/g'},
      specimen_geometry:{mass_g:14.57,mass_source:'slicer'},utm_curve:[1,2,3]},
    '/wrong':{data:{specimen_result:{run_id:'other',specimen_id:'s1',slicer_result:{estimated_print_time_sec:1}}}},
  };
  const files = [
    {path:'specimens/s1/handoff_package.json',url:'/spec'},
    {path:'runtime/loops/loop-000001/specimen_agent/attempt-000001/result.json',url:'/spc'},
    {path:'analysis/s1/analysis_report.json',url:'/anl'},
    {path:'runtime/loops/loop-000002/specimen_agent/attempt-000001/result.json',url:'/wrong'},
  ];
  const jsonByUrl = new Map(files.map(entry => [catalog(entry.path).url, payloads[entry.url]]));
  for (const entry of files) Object.assign(entry, catalog(entry.path));
  let calls = 0;
  const ctx=vm.createContext({window:{},liveRunArtifacts:files,liveSelectedAgent:'design',liveLastSession:{},
    liveDesignEvidenceCache:{runId:'',records:{},fetched:new Set(),pending:false},
    invalidateLiveCenterRender(){},renderLiveRuntime(){},fetch:async url=>{calls++;return {ok:true,json:async()=>jsonByUrl.get(url)};}});
  inject(ctx,'designCatalogArtifactUrl');
  inject(ctx,'designArchivedSpecimenEvidence');
  ctx.designArchivedSpecimenEvidence({state:{run_id:'run'}});
  await new Promise(setImmediate);
  const [row]=ctx.designArchivedSpecimenEvidence({state:{run_id:'run'}});
  assert.equal(row.cell_size_mm,7);
  assert.equal(row.wall_thickness_mm,0.8);
  assert.equal(row.duration_evidence.duration_min,70);
  assert.equal(row.performance_evidence.value,5.7227);
  assert.equal(row.specimen_geometry.mass_g,14.57);
  assert.equal(row.gcode_path,'part.gcode.3mf');
  assert.equal(row.utm_curve,undefined);
  assert.equal(calls,4);
});

test('older cards receive only their own evidence; gcode.3mf is recognized', () => {
  const ctx=designContext([catalog('specimens/s1/specimen.stl'),
    catalog('specimens/s1/specimen.gcode.3mf'),catalog('specimens/s2/specimen.stl')]);
  const rows=ctx.designActualSpecimenRows({}, {}, {state:{run_id:'run'},spec:{specimen_id:'s2',cell_size_mm:9,wall_thickness_mm:1.1},
    specimenEvidence:[{specimen_id:'s1',cell_size_mm:6,wall_thickness_mm:0.7,performance_evidence:{value:3,unit:'J/g'}}]});
  assert.equal(rows.find(row=>row.specimen_id==='s1').cell_size_mm,6);
  assert.equal(rows.find(row=>row.specimen_id==='s1').gcode_url,catalog('specimens/s1/specimen.gcode.3mf').url);
  assert.equal(rows.find(row=>row.specimen_id==='s2').cell_size_mm,9);
  assert.equal(rows.find(row=>row.specimen_id==='s2').performance_evidence,undefined);
});

test('Validity reflects SPC validation instead of stale design unassessed status', () => {
  const ctx=vm.createContext({dashboardFiniteNumber:number,escapeHtml:String});
  inject(ctx,'renderDesignSpecimenMetricStrip');
  const item={design_evaluation:{validity:{status:'unassessed'}}};
  assert.match(ctx.renderDesignSpecimenMetricStrip(item), /Awaiting validation/);
  item.validation_gates=[{gate:'manufacturability',status:'pass'}];
  assert.match(ctx.renderDesignSpecimenMetricStrip(item), /Pass · SPC/);
  item.validation_gates=[{gate:'manufacturability',status:'fail',
    evidence:{wall_thickness_verification:{status:'unverified'}}}];
  assert.match(ctx.renderDesignSpecimenMetricStrip(item), /Unverified · SPC/);
  item.validation_gates[0].evidence.wall_thickness_verification.status='fail';
  assert.match(ctx.renderDesignSpecimenMetricStrip(item), /Fail · SPC/);
});

test('generated STL rows are ordered by design cycle and use only exact, recorded previews', () => {
  const ids=['specimen-cand-series-1-gyroid-a','specimen-cand-2-01-gyroid-b','specimen-cand-10-01-gyroid-c'];
  const preview=catalog('design_candidates/cand-2-01/viewer_capture.png');
  const files=[
    ...ids.map(id => catalog('planning/'+id+'/specimen.stl')).reverse(),
    catalog('design_candidates/cand-2-010/viewer_capture.png'), preview,
    catalog('design_candidates/cand-10-010/viewer_capture.png'),
    catalog('design_candidates/cand-series-11/viewer_capture.png'),
    catalog('design_candidates/cand-3-01/specimen.stl'),
    catalog('planning/specimen-only-a-draft/experiment_spec.json'),
    catalog('planning/not-generated/geometry_original.stl'),
    catalog('planning/not-generated/specimen_preview.svg'),
    catalog('analysis/specimen-only-analysis/analysis_report.json'),
  ];
  const ctx=designContext(files);
  const report={state:{run_id:'run'},spec:{specimen_id:ids[2],candidate_id:'cand-10-01',cell_size_mm:11},
    specimenEvidence:[{specimen_id:ids[1],cell_size_mm:7,candidate_id:'cand-2-01',
      performance_evidence:{value:0.125, unit:'J/g', fidelity:'synthetic'}}]};
  const rows=ctx.designActualSpecimenRows({}, {}, report);
  assert.deepEqual(Array.from(rows,r=>r.specimen_id),ids);
  assert.deepEqual(Array.from(rows,r=>r.rank),[1,2,10]);
  assert.deepEqual(Array.from(rows,r=>r.candidate_id),['cand-series-1','cand-2-01','cand-10-01']);
  assert.deepEqual(Array.from(rows,r=>r.cell_size_mm),[undefined,7,11]);
  assert.deepEqual(Array.from(rows,r=>ctx.designCandidateCaptureUrl(r, {}, {}, report)),['',preview.url,'']);
  assert.ok(rows.every(item=>item.stl_url && !item.gcode_url && item.status==='generated'));
  const html=ctx.renderDesignCandidateCards({}, {}, report);
  assert.equal((html.match(/data-generated-specimen-id=/g)||[]).length,3);
  assert.equal((html.match(/<img /g)||[]).length,1);
  assert.match(html,/0\.125 J\/g · Synthetic/);
  assert.match(html,/No preview recorded/);
  assert.doesNotMatch(html,/CANVAS FALLBACK|No generated specimens|built|printed|measured/i);
});

test('the specimen folder wins independent of ordering, with no repeated or guessed captures', () => {
  const id='specimen-cand-4-01-a';
  const plan=catalog('planning/'+id+'/specimen.stl');
  const final=catalog('specimens/'+id+'/specimen.stl');
  const image=catalog('specimens/'+id+'/viewer_capture.png');
  const candidateImage=catalog('design_candidates/cand-4-01/viewer_capture.png');
  for (const list of [[plan,final,image,candidateImage],[candidateImage,image,final,plan]]) {
    const ctx=designContext(list);
    const report={state:{run_id:'run'}};
    const rows=ctx.designActualSpecimenRows({}, {}, report);
    assert.equal(rows.length,1);
    assert.equal(rows[0].stl_url,final.url);
    assert.equal(ctx.designCandidateCaptureUrl(rows[0],{},{},report),image.url);
  }
  const duplicate=designContext([plan,catalog('planning/specimen-cand-4-01-b/specimen.stl'),candidateImage]);
  const shared=duplicate.designActualSpecimenRows({}, {}, {state:{run_id:'run'}});
  assert.equal(shared.length,2);
  assert.ok(shared.every(row=>!row.viewer_capture_url));
});

test('unrelated, invalid or conflicting inventory records cannot create a planning row', () => {
  const path='planning/specimen-cand-3-01-gyroid-f/specimen.stl';
  const ctx=designContext([catalog('tmp/'+path),catalog('../'+path),catalog('/'+path),
    catalog('planning/../specimen.stl'),catalog('planning/%2e%2e/specimen.stl'),
    catalog(path,{run_id:'foreign'}),catalog(path,{specimen_id:'other'}),
    catalog(path,{url:'https://example.invalid/part.stl'}),catalog(path,{size_bytes:0}),
    catalog(path,{url:'/api/runs/foreign/artifact-file/'+path}),
    catalog(path,{url:'/api/runs/run/artifact-file/planning/other/specimen.stl'})]);
  const report={state:{run_id:'run'},specimenEvidence:[{specimen_id:'s1',cell_size_mm:9}]};
  assert.equal(ctx.designActualSpecimenRows({}, {}, report).length,0);
});

test('only current-run canonical archive files are read and nested identities must agree', async () => {
  const files=[
    catalog('planning/s1/experiment_spec.json'),
    catalog('analysis/s1/analysis_report.json'),
    catalog('specimens/s1/handoff_package.json'),
    catalog('analysis/s2/analysis_report.json'),
    catalog('planning/s1/analysis_report.json'),
    catalog('planning/s3/experiment_spec.json',{url:'https://example.invalid/spec.json'}),
    catalog('planning/s4/experiment_spec.json',{url:'/api/runs/run/artifact-file/planning/s1/experiment_spec.json'}),
    catalog('planning/s5/experiment_spec.json',{run_id:'another-run'}),
    catalog('planning/s6/experiment_spec.json',{specimen_id:'s1'}),
    catalog('snapshots/planning/s1/experiment_spec.json'),
    catalog('planning/../experiment_spec.json'),
  ];
  const payloads=[
    {specimen_id:'s1',candidate_id:'c1',cell_size_mm:7},
    {bo_observation:{run_id:'other',candidate_id:'s1',unit:'J/g'},objective_score:999},
    {experiment_spec:{specimen_id:'s2',cell_size_mm:999}},
    {bo_observation:{run_id:'run',candidate_id:'s1',unit:'J/g'},objective_score:999},
  ];
  const calls=[];
  const ctx=designContext(files,{liveSelectedAgent:'design',liveLastSession:null,liveDesignEvidenceCache:{},
    fetch:async url=>{
      calls.push(url);
      return {ok:true,json:()=>payloads[files.findIndex(file=>file.url===url)]};
    }});
  inject(ctx,'designArchivedSpecimenEvidence');
  const report={state:{run_id:'run'}};
  ctx.designArchivedSpecimenEvidence(report);
  await new Promise(setImmediate);
  const rows=ctx.designArchivedSpecimenEvidence(report);
  assert.deepEqual(calls,files.slice(0,4).map(file=>file.url));
  assert.equal(rows.length,1);
  assert.equal(rows[0].cell_size_mm,7);
  assert.equal(rows[0].performance_evidence,undefined);
});

test('in-flight reports, candidate predictions and mismatched images cannot override a generated design', () => {
  const id='specimen-cand-2-01-a';
  const plan=catalog('planning/'+id+'/specimen.stl');
  const ctx=designContext([plan,
    catalog('design_candidates/cand-2-01/viewer_capture.png',{specimen_id:'other'}),
    catalog('specimens/'+id+'/viewer_capture.png',{url:'https://example.invalid/bad.png'}),
  ],{designCandidateRows:()=>[{candidate_id:'cand-2-01',viewer_capture_url:'https://example.invalid/wrong.png',
     performance_evidence:{value:999,unit:'J/g'},cell_size_mm:999}],
    latestSpecimenAgentReport:()=>({specimen_id:id}),
    latestSpecimenFabricatedPacket:()=>({specimen_id:'other',status:'printed'}),
    latestSpecimenFabricationReport:()=>({digital_thread:{specimen_id:'other',candidate_id:'cand-2-02'}})});
  const report={state:{run_id:'run'},specimenEvidence:[
    {specimen_id:id,run_id:'foreign',cell_size_mm:999},
    {specimen_id:id,candidate_id:'cand-2-02',cell_size_mm:999},
  ]};
  const rows=ctx.designActualSpecimenRows({}, {}, report);
  assert.equal(rows.length,1);
  assert.equal(rows[0].cell_size_mm,undefined);
  assert.equal(rows[0].performance_evidence,undefined);
  assert.equal(rows[0].status,'generated');
  assert.equal(ctx.designCandidateCaptureUrl(rows[0], {}, {}, report),'');
  assert.equal(ctx.selectSpecimenDesignPreviewRecord(rows,{specimenId:'other',candidateId:'cand-2-01'}),null);
  assert.equal(ctx.selectSpecimenDesignPreviewRecord(rows,{candidateId:'cand-2-010'}),null);
  ctx.latestSpecimenFabricatedPacket=()=>({});
  ctx.latestSpecimenFabricationReport=()=>({digital_thread:{specimen_id:id,
    viewer_capture_path:'https://example.invalid/runs/run/specimens/'+id+'/viewer_capture.png'}});
  assert.equal(ctx.designActualSpecimenRows({}, {}, report)[0].viewer_capture_url,undefined);
  ctx.liveRunArtifacts=[];
  assert.equal(ctx.designActualSpecimenRows({}, {}, report).length,0);
});

test('Live Design joins the recorded planning PNG to its own mesh in either inventory order', () => {
  const mesh = catalog('planning/s1/specimen.stl', {size_bytes: 168356684});
  const png = catalog('planning/s1/specimen_preview.png');
  const report = {state:{run_id:'run'}, spec:{specimen_id:'s1', geometry_type:'Gyroid'}};
  for (const pair of [[mesh,png],[png,mesh]]) {
    const ctx = designContext([...pair, catalog('planning/orphan/specimen_preview.png')]);
    const html = ctx.renderDesignCandidateCards({}, {}, report);
    assert.ok(html.includes('src="' + png.url + '"'));
    assert.ok(html.includes('href="' + mesh.url + '"'));
    assert.match(html, />Open STL<\/a>/);
    assert.equal((html.match(/<img /g) || []).length, 1);
    assert.match(html, /has-capture/);
    assert.doesNotMatch(html, /<canvas|orphan/);
  }
  for (const bad of [catalog('planning/s2/specimen_preview.png'), {...png, specimen_id:'other'},
    {...png, size_bytes:0}, {...png, run_id:'wrong'}, {...png, url:'https://example.invalid/fake.png'}]) {
    const ctx = designContext([bad, mesh]);
    assert.doesNotMatch(ctx.renderDesignCandidateCards({}, {}, report), /<img |has-capture/);
  }
  const ctx = designContext([png, mesh, catalog('specimens/s1/specimen.stl')]);
  assert.doesNotMatch(ctx.renderDesignCandidateCards({}, {}, report), /<img |has-capture/);
});

test('the compact Design pair paints before inventory without auto-loading STL or carrying another run', () => {
  const base = '/api/planning/artifacts/run/s1/';
  const artifacts = {stl_url:base+'specimen.stl',preview_url:base+'specimen_preview.png'};
  const msg = {role:'design_ai',experiment_spec:{specimen_id:'s1'},artifacts};
  const ctx = designContext([]);
  for (const name of ['safeUrl','renderSingleArtifactCard','renderArtifactCard']) inject(ctx, name);
  const paint = entry => ctx.renderDesignCandidateCards({}, {}, {state:{run_id:'run'},messages:[entry]});
  for (const html of [ctx.renderArtifactCard(msg),paint(msg)]) {
    assert.ok(html.includes('src="' + artifacts.preview_url + '"'));
    assert.ok(html.includes('href="' + artifacts.stl_url + '"'));
    assert.doesNotMatch(html, /<canvas|data-stl-url/);
  }
  for (const invalid of [{run_id:'old'},{role:'operator'},{ok:false},{experiment_spec:{specimen_id:'s2'}},
    {artifacts:{...artifacts,preview_url:base.replace('/run/', '/old/')+'specimen_preview.png'}}]) {
    assert.match(paint({...msg,...invalid}), /No generated specimens/);
  }
});

test('Design Workspace dimensions are specific to the admitted run, specimen and candidate', () => {
  const id = 'specimen-cand-1-01-gyroid';
  const spec = {run_id:'run',specimen_id:id,candidate_id:'cand-1-01',
    geometry_request:{parameters:{cell_size_mm:10,wall_thickness_mm:0.8,mass_g:999,status:'printed'}}};
  const ctx = designContext([catalog('planning/'+id+'/specimen.stl'),catalog('planning/older/specimen.stl')]);
  const report = {state:{run_id:'run'},spec};
  const rows = ctx.designActualSpecimenRows({}, {}, report);
  const row = rows.find(r=>r.specimen_id===id);
  assert.equal(row.cell_size_mm,10);
  assert.equal(row.wall_thickness_mm,0.8);
  assert.equal(row.mass_g,undefined);
  assert.equal(row.status,'generated');
  assert.equal(rows.find(r=>r.specimen_id==='older').cell_size_mm,undefined);
  const html = ctx.renderDesignCandidateCards({}, {}, report);
  assert.match(html,/>10 mm</);
  assert.match(html,/>0\.8 mm</);
  assert.doesNotMatch(html,/999/);
  for (const mismatch of [{run_id:'other'},{specimen_id:'other'},{candidate_id:'cand-1-02'}]) {
    const invalid = ctx.designActualSpecimenRows({}, {}, {...report,spec:{...spec,...mismatch}});
    assert.ok(invalid.every(r=>r.cell_size_mm===undefined && r.wall_thickness_mm===undefined));
  }
  const flat = ctx.designActualSpecimenRows({}, {}, {...report,spec:{...spec,cell_size_mm:9,wall_thickness_mm:0.7}});
  assert.equal(flat.find(r=>r.specimen_id===id).cell_size_mm,9);
  assert.equal(flat.find(r=>r.specimen_id===id).wall_thickness_mm,0.7);
});

test('archived Design Workspace dimensions never cross run or specimen boundaries', async () => {
  const parameters = {cell_size_mm:10,wall_thickness_mm:0.8,expected_mass_g:999};
  const spec = {run_id:'run',specimen_id:'s1',geometry_request:{parameters}};
  const files = [catalog('planning/s1/experiment_spec.json'),catalog('planning/s2/experiment_spec.json'),
    catalog('specimens/s3/handoff_package.json')];
  const payloads = [spec,{...spec,specimen_id:'s2',run_id:'foreign'}, {experiment_spec:spec}];
  const ctx = designContext(files,{liveSelectedAgent:'design',liveLastSession:null,liveDesignEvidenceCache:{},
    fetch:async url=>({ok:true,json:()=>payloads[files.findIndex(file=>file.url===url)]})});
  inject(ctx,'designArchivedSpecimenEvidence');
  const report = {state:{run_id:'run'}};
  ctx.designArchivedSpecimenEvidence(report);
  await new Promise(setImmediate);
  const records = ctx.designArchivedSpecimenEvidence(report);
  assert.equal(records.length,1);
  assert.equal(records[0].specimen_id,'s1');
  assert.equal(records[0].cell_size_mm,10);
  assert.equal(records[0].wall_thickness_mm,0.8);
  assert.equal(records[0].expected_mass_g,undefined);
});
