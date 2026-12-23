const test = require('node:test');
const assert = require('node:assert/strict');
const ui = require('../../web/static/virtual_lab_progress.js');
const event = (operation,status='completed',extra={})=>({operation,status,...extra});
const cycle = {
  mode:'live', source:'measured', mass_g:31, released:true, printer:{name:'P',station:'printer_right'},
  metrics:{peak_force_N:39,full_curve_peak_force_N:3650,peak_force_limit_mm:25},
  curve:[[0,2],[25,34],[35,3650]],
  events:[event('design'),event('specimen','waiting'),event('vision','waiting'),event('vision'),
    event('transfer','running'),event('transfer'),event('measure'),event('remove','waiting'),
    event('vision','completed',{released:true}),event('analysis')]
};

test('archived test disposal follows simulator receipts without a live release',()=>{
  const c={source:'virtual',mode:'test',events:[
    event('manipulation'), event('equipment'),event('manipulation','running'),
    event('manipulation','waiting',{simulated_clearance:'pending'}),event('vision','running'),
    event('vision','completed',{simulated_clearance:'confirmed'}),event('analysis')]};
  assert.equal(ui.frame(c,1).states.remove,undefined);
  assert.equal(ui.frame(c,3).station,'remove');
  assert.equal(ui.frame(c,3).states.transfer,'completed');
  assert.equal(ui.frame(c,4).simulatedClear,false);
  assert.equal(ui.frame(c,4).states.remove,'running');
  assert.equal(ui.frame(c).states.remove,'completed');
  assert.equal(ui.frame(c).released,false);
  assert.equal(ui.frame(c).simulatedClear,true);
  assert.equal(ui.frame({...c,mode:'live',source:'measured'}).simulatedClear,false);
  const broken=structuredClone(c);
  delete broken.events[5].simulated_clearance;
  assert.equal(ui.frame(broken).states.remove,'waiting');
  assert.equal(ui.frame(broken).simulatedClear,false);
});

test('replaying a placement does not reveal later results, position or clearance',()=>{
  const frame=ui.frame(cycle,2);
  assert.equal(frame.station,'printer');
  assert.equal(frame.mass,null); assert.equal(frame.curve.length,0);
  assert.equal(frame.released,false);assert.equal(frame.status,'waiting');
  assert.equal(frame.source,'live');
  assert.equal(ui.frame(cycle,4).mass,null);
  assert.equal(ui.frame(cycle,5).mass,31);
  assert.equal(ui.frame(cycle,6).curve.length,0);
  assert.equal(ui.frame(cycle,7).released,false);
  assert.equal(ui.frame(cycle,8).released,true);
  assert.equal(ui.frame(cycle).metrics.peak_force_N,39);
  assert.equal(ui.frame(cycle).station,'analysis');
});
test('preview is distinct from a physical cycle and cannot expose device data',()=>{
  const preview=ui.frame({...cycle,preview:true,events:[event('design')]});
  assert.equal(preview.station,'design');assert.equal(preview.mass,null);assert.equal(preview.source,'preview');
  assert.deepEqual(preview.curve,[]);
  assert.equal(ui.initialLoop({cycles:[{loop:0},{loop:1,preview:true}]}),0);
  assert.equal(ui.initialLoop({active:true,loop:2,cycles:[{loop:1},{loop:2}]}),2);
});
test('graph preserves ordered samples, independent window and shared comparison axes',()=>{
  const source=structuredClone(cycle);
  const g=ui.scales([cycle.curve,[[0,1],[16,50],[30,7200]]],null,368);
  assert.ok(g.ymax>=7200 && g.xmax>=35);
  const window=ui.scales([cycle.curve],25,340);
  assert.equal(window.xmax,25); assert.ok(window.ymax>=34&&window.ymax<200);
  assert.ok(!ui.line(cycle.curve,window).includes('NaN'));
  assert.equal((ui.line(cycle.curve,window).match(/L/g)||[]).length,1);
  assert.deepEqual(cycle,source);
  assert.equal(ui.line([],g),'');
});
test('stale reads do not repaint a different selected run',async()=>{
  const requests=[],painted=[],failed=[];
  const loader=ui.reader(id=>new Promise((resolve,reject)=>requests.push({id,resolve,reject})),v=>painted.push(v.run_id),()=>failed.push(true));
  const old=loader('run-1'),current=loader('run-2');
  requests[1].resolve({run_id:'run-2'});await current;
  requests[0].resolve({run_id:'run-1'});await old;
  assert.deepEqual(painted,['run-2']);
  const crossed=loader('run-2');requests[2].resolve({run_id:'other'});await crossed;
  assert.deepEqual(painted,['run-2']);assert.deepEqual(failed,[true]);
});
test('synthetic mass and force are visible only at their own verified checkpoints',()=>{
  const c={mode:'test',source:'synthetic',mass_g:12,metrics:{full_curve_peak_force_N:5},curve:[[0,0],[1,5]],events:[
    event('specimen'),event('transfer'),event('mass'),event('measure')
  ]};
  assert.equal(ui.frame(c,1).mass,null);
  assert.equal(ui.frame(c,2).mass,12);
  assert.equal(ui.frame(c,2).curve.length,0);
  assert.equal(ui.frame(c).curve.length,2);
  assert.equal(ui.frame(c).source,'synthetic');
  assert.equal(ui.frame(c).released,false);
});

test("design preview and optimization wait for their recorded event, even after a retry",()=>{
  const design={...cycle,events:[event("design","running"),event("design"),event("analysis"),event("bo"),event("analysis","running"),event("analysis"),event("bo")],
    parameters:{strut_diameter_mm:1.8},image_sha256:"d".repeat(64),search:{score:42},evidence_at:{design:1,analysis:5,bo:6}};
  assert.equal(ui.frame(design,0).designReady,false);
  assert.equal(ui.frame(design,1).designReady,true);
  assert.deepEqual(ui.frame(design,3).curve,[]);
  assert.equal(ui.frame(design,3).search,null);
  assert.equal(ui.frame(design,6).search.score,42);
  assert.equal(ui.frame(design,6).metrics.peak_force_N,39);
  assert.equal(ui.imagePath("run-1", {...design,specimen_id:"S"}),"/api/planning/artifacts/run-1/S/specimen_preview.png?v="+"d".repeat(64));
  assert.equal(ui.imagePath("run-1", {...design,specimen_id:"../wrong"}),"");
  assert.equal(ui.imagePath("run-1", {...design,image_sha256:"",specimen_id:"S"}),"");
});

test("an issued proposal is not labeled a measured result",()=>{
  const s={origin:"initial_design",phase:"propose_design",parameter:"strut_diameter_mm",value:1.65,unit:"mm",
    score:.42,score_unit:"MJ/m³",fidelity:"measured",next_value:1.57228,next_ordinal:3};
  const measured=ui.searchNote(s);
  assert.match(measured,/초기 LHS.*스트럿 지름 1.65 mm.*실측 평가값 0.42 MJ\/m³/);
  assert.match(measured,/3회차 제안 스트럿 지름 1.57228 mm/);
  assert.doesNotMatch(ui.searchNote({...s,fidelity:"synthetic"}),/실측/);
  assert.equal(ui.searchNote({...s,score:null}),"");
  assert.equal(ui.coordinate("site_count",108),"보로노이 점 개수 108");
});

test("separate raw work and corrected 50% metrics, with no zero rounding or preview leakage",()=>{
  const metrics={...cycle.metrics,energy_absorption_limit_reached:true,energy_absorption_limit_mm:25,
    energy_absorption_limit_strain:.5,energy_absorption_mJ:4841.425425,energy_absorption_50pct_mJ:10.473502,
    specific_energy_absorption_J_per_g:.00033451,energy_density_50pct_MJ_per_m3:.000083788};
  const c={...cycle,metrics};
  const text=frame=>ui.energyRows(frame.metrics).flat().join(" ");
  const result=text(ui.frame(c));
  assert.match(result,/25 mm.*보정.*10\.47\d* mJ/);
  assert.match(result,/0\.00033451 J\/g/);
  assert.match(result,/0\.000083788 MJ\/m³/);
  assert.match(result,/전체.*원본.*4,841\.43 mJ/);
  assert.equal(text(ui.frame(c,7)),"");
  assert.equal(text(ui.frame({...c,preview:true})),"");
  const missed=text({metrics:{...metrics,energy_absorption_limit_reached:false}});
  assert.match(missed,/미도달/);
  assert.doesNotMatch(missed,/J\/g|MJ\/m³|10\.47/);
  assert.doesNotMatch(text({metrics:{energy_absorption_mJ:45}}),/50%|보정/);
});

test("archived design uses its exact loop, attempt and image hash", () => {
  const item = {loop:16, design_attempt:2, specimen_id:"S", image_sha256:"4".repeat(64)};
  assert.equal(ui.imagePath("run-1", item), "/api/runs/run-1/artifact-file/runtime/loops/" +
    "loop-000017/design_agent/attempt-000002/files/" + item.image_sha256 + "_viewer_capture.png");
  for (const change of [{loop:-1}, {loop:"1"}, {design_attempt:"../x"}, {design_attempt:0}, {loop:1.5}]) {
    assert.equal(ui.imagePath("run-1", {...item,...change}),"");
  }
});

test("wall and cell search shows only the accepted virtual score at BO", () => {
  const search={coordinates:{wall_thickness_mm:0.85,cell_size_mm:7.2},score:0.00471,
    phase:"acquisition",score_unit:"J/g",fidelity:"synthetic"};
  const c={...cycle,source:"virtual",mode:"test",search,evidence_at:{bo:2},
    events:[event("design"), event("analysis"), event("bo")]};
  assert.equal(ui.frame(c,1).search,null);
  const repeated={...c,virtual_curve_reused:true};
  assert.equal(ui.frame(repeated,0).curveReused,false);
  assert.equal(ui.frame(repeated,2).curveReused,true);
  assert.equal(ui.frame({...repeated,source:"measured"},2).curveReused,false);
  assert.match(ui.searchNote(search,true),/같은 가상 곡선/);
  assert.doesNotMatch(ui.searchNote(search),/같은 가상 곡선/);
  const note=ui.searchNote(ui.frame(c,2).search);
  for(const term of ["셀 크기 7.2 mm","벽 두께 0.85 mm","가상","0.00471 J/g","BO"]) assert.ok(note.includes(term),note);
  assert.doesNotMatch(note,/실측|undefined|NaN/);
  assert.equal(ui.searchNote({...search,fidelity:"measured"}),"");
  assert.equal(ui.searchNote({...search,coordinates:{cell_size_mm:7.2}}),"");
});
