const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const load = (name) => {
  const p = path.join(__dirname, "../../web/static", name);
  return fs.existsSync(p) ? require(p) : {};
};
const Fields = load("workspace_fields.js"),
  Design = load("design_workspace.js");
test("preview is an estimate and results show inspected triangle count", () => {
  const plan = {samples_per_axis:150, estimated_triangles:2130000, inspection:"batched", limit:4000000};
  assert.match(Design.meshPlanLabel(plan), /150³.*≈ 2,130,000.*[Bb]atch/);
  assert.match(Design.meshPlanLabel({...plan,inspection:'over_limit'}), /4,000,000/);
  const rows = Object.fromEntries(Design.receiptMetrics({checks:{triangle_count:2108520}}));
  assert.equal(rows.Triangles, "2,108,520");
  assert.equal(Design.meshPlanLabel(null), "");
});
test("VF rows distinguish post-join sampling from historical estimates", () => {
  const density = {mode:"volume_fraction", target:.3, sampled_achieved:.29};
  const data = {provider_metadata:{density}, checks:{watertight:true}, volume_fraction:.22};
  const rows = () => Object.fromEntries(Design.receiptMetrics(data));
  assert.equal(rows()["Core VF · pre-join"], "29.00%");
  assert.equal(rows()["Core VF · sampled"], undefined);
  density.sampled_final_core = .3003;
  assert.equal(rows()["Core VF · sampled"], "30.03%");
  assert.equal(rows()["Core VF · target"], "30.00%");
  assert.equal(rows()["Core VF · pre-join"], undefined);
});
test("sampled wall labels identify lower bounds and unavailable measurements", () => {
  assert.match(Design.wallLabel({status:'pass',minimum_sampled_mm:1.6,search_limit_mm:1.6,
    sample_count:128}),/≥ 1.600 mm.*128/);
  assert.match(Design.wallLabel({status:'unverified'}),/Unverified/);
  assert.match(Design.wallLabel({status:'fail',minimum_sampled_mm:.24,sample_count:128}),/0.240 mm.*128/);
});
class Element {
  set value(value) { this._value = String(value); }
  get value() { return this._value; }
  constructor(tag, doc) {
    this.tagName = tag;
    this.ownerDocument = doc;
    this.children = [];
    this.dataset = {};
    this.value = "";
    this.checked = false;
  }
  append(...children) {
    this.children.push(...children);
  }
  replaceChildren(...children) {
    this.children = children;
  }
  setAttribute(k, v) {
    this[k] = String(v);
  }
  removeAttribute(k) {
    delete this[k];
  }
  addEventListener(k, fn) {
    this["on" + k] = fn;
  }
  set innerHTML(_) {
    throw Error("Unsafe HTML");
  }
}
const root = () => {
  const doc = { createElement: (t) => new Element(t, doc) };
  return doc.createElement("div");
};
const all = (el) => [el, ...el.children.flatMap(all)];
test('changing boundary cleanup makes an old STL stale', () => {
  const old = {geometry_id:'gyroid', parameters:{cell_size_mm:12}};
  assert.equal(Design.sameDesign(old, {...old, boundary_cleanup:true}), false);
  assert.equal(Design.sameDesign(old, {...old, boundary_cleanup:false}), true);
});
test('hybrid preview identifies zones and joining band without claiming an STL', () => {
  assert.equal(Design.placementPreviewLabel({kind:'labelled_assembly'}),'Zone A / B & joining band · not an STL');
  assert.equal(Design.placementPreviewLabel({kind:'placement_only'}),'Envelope & cell placement · not an STL');
  assert.equal(Design.placementPreviewLabel({kind:'envelope_only'}),'Envelope & rings · not an STL');
});
test('annular editor partitions unit-cell and tire placement fields without dropping inputs', () => {
  const g={dimension_mode:'annular',fields:['wall','od','count','band','resolution'].map(key=>({key})),
    parameter_roles:{resolution:'fixed'},parameter_sections:[
      {id:'tire',label:'Tire parameters',fields:['od']},
      {id:'placement',label:'Placement',fields:['count']},
      {id:'unit_cell',label:'Unit-cell parameters',fields:['wall','band']}]};
  const columns=Design.parameterColumns(g,'sheet');
  assert.deepEqual(columns.unit.flatMap(s=>s.fields),['wall','band']);
  assert.deepEqual(columns.tire.flatMap(s=>s.fields),['od','count']);
  assert.deepEqual(Design.parameterGroups(g,'sheet').settings,['resolution']);
  assert.deepEqual(Design.parameterColumns({...g,dimension_mode:'box'},'sheet').tire,[]);
});
test('accepted result association compares request values rather than property order or display state', () => {
  const a={module_id:'airless',geometry_id:'honeycomb',provider_version:'1',representation:'planar',
    parameters:{wall:.4,od:142},specimen_size_mm:[142,142,15],orientation_deg:[0,0,0],seed:null,quality:'final',resolution:128};
  const b={...a,parameters:{od:142,wall:.4},receipt:{}};
  assert.equal(Design.sameDesign(a,b),true);
  assert.equal(Design.sameDesign(a,{...b,parameters:{od:142,wall:.5}}),false);
  assert.equal(Design.sameDesign(a,{...b,geometry_id:'primitive'}),false);
  assert.equal(Design.sameDesign(a,{...b,resolution:96}),false);
  assert.equal(Design.sameDesign(a,null),false);
});
test('hybrid assembly controls belong to the tire column, separate from wall dimensions', () => {
  const g={dimension_mode:'annular',fields:['wall','assembly_mode','split_fraction'].map(key=>({key})),
    parameter_sections:[{id:'assembly',label:'Assembly parameters',fields:['assembly_mode','split_fraction']},
      {id:'unit_cell',label:'Unit-cell parameters',fields:['wall']}]};
  const columns=Design.parameterColumns(g,'planar_extruded');
  assert.deepEqual(columns.tire.flatMap(s=>s.fields),['assembly_mode','split_fraction']);
  assert.deepEqual(columns.unit.flatMap(s=>s.fields),['wall']);
});
test('generation feedback follows accepted job states and freezes elapsed time on completion', () => {
  let time = 1000;
  const progress = Design.createGenerationTracker(() => time);
  progress.begin({geometry_id:'airless_honeycomb'});
  assert.equal(progress.view().state, 'submitting');
  assert.equal(progress.view().busy, true);
  progress.accept({id:'a',state:'queued',request:{geometry_id:'airless_honeycomb'}});
  time = 4000;
  progress.accept({id:'a',state:'running'});
  assert.equal(progress.view().elapsed, '0m 03s');
  assert.equal(progress.view().label, 'Generating STL…');
  progress.accept({id:'other',state:'failed',error:{message:'wrong job'}});
  assert.equal(progress.view().state, 'running');
  time = 8000;
  progress.accept({id:'a',state:'succeeded'});
  time = 20000;
  assert.equal(progress.view().elapsed, '0m 07s');
  assert.equal(progress.view().busy, false);
  progress.loading('a');
  assert.equal(progress.view().label, 'Loading STL…');
  progress.accept({id:'a',state:'succeeded'}); // Polls must not erase download status.
  assert.equal(progress.view().label, 'Loading STL…');
  progress.loaded('a');
  assert.equal(progress.view().label, 'STL ready');
});
test('generation feedback distinguishes loss of status from failure and shows terminal errors', () => {
  const progress = Design.createGenerationTracker(() => 1000);
  progress.accept({id:'restored',state:'running',request:{geometry_id:'airless_twisted'}});
  assert.equal(progress.view().elapsed, ''); // Unknown start time is not invented on reload.
  progress.disconnected();
  assert.match(progress.view().label, /Reconnecting/);
  progress.accept({id:'restored',state:'failed',error:{message:'Sampling budget exceeded'}});
  assert.equal(progress.view().busy, false);
  assert.equal(progress.view().error, 'Sampling budget exceeded');
  progress.begin({geometry_id:'airless_honeycomb'});
  progress.fail('Invalid wall thickness');
  assert.equal(progress.view().state, 'failed');
  assert.equal(progress.view().error, 'Invalid wall thickness');
  progress.begin({geometry_id:'airless_honeycomb'});
  progress.accept({id:'cancelled',state:'cancelled'});
  assert.equal(progress.view().busy, false);
  assert.equal(progress.view().label, 'Generation cancelled');
});
test('generate shows local busy feedback, blocks duplicates and surfaces server failure beside viewer', async () => {
  const h = await bootHarness();
  try {
    await h.choose('a');
    const submitting = h.node('generate-design').onclick();
    assert.equal(h.node('generation-feedback').hidden, false);
    assert.equal(h.node('generation-progress').hidden, false);
    await submitting;
    assert.match(h.node('generation-status').textContent, /Queued/);
    assert.equal(h.node('generate-design').disabled, true);
    await h.node('generate-design').onclick();
    assert.equal(h.sent.filter(r=>r.url.endsWith('/jobs')).length, 1);
    h.jobs([{id:'created-job',state:'failed',request:{geometry_id:'ga'},error:{message:'Mesh is disconnected'}}]);
    await h.poll();
    assert.match(h.node('generation-detail').textContent, /Mesh is disconnected/);
    assert.equal(h.node('generation-progress').hidden, true);
    assert.equal(h.node('generate-design').disabled, false);
  } finally {h.close();}
});
test('request validation failure is visible beside viewer without searching job history', async () => {
  const h = await bootHarness();
  try {
    await h.choose('a'); h.jobError('Resolution exceeds limit');
    await h.node('generate-design').onclick();
    assert.equal(h.node('generation-feedback').hidden, false);
    assert.match(h.node('generation-detail').textContent, /Resolution exceeds limit/);
    assert.equal(h.node('generation-progress').hidden, true);
    assert.equal(h.node('generate-design').disabled, false);
  } finally {h.close();}
});
function introHarness(reducedMotion=false) {
  let next=0,angle=0,fits=0;
  const frames=new Map();
  const motion=Design.createIntroMotion({
    requestFrame:cb=>{frames.set(++next,cb);return next;},
    cancelFrame:id=>frames.delete(id),
    fit:()=>fits++, rotate:degrees=>angle+=degrees, reducedMotion,
  });
  return {motion,frames,angle:()=>angle,fits:()=>fits,
    frame:time=>{const callbacks=[...frames.values()];frames.clear();callbacks.forEach(cb=>cb(time));}};
}
test('first displayed mesh fits without scheduling or applying automatic rotation', () => {
  const h=introHarness();h.motion.show();h.frame(0);h.frame(50);
  assert.equal(h.fits(),1);assert.equal(h.angle(),0);assert.equal(h.frames.size,0);
  h.motion.show();h.frame(100);
  assert.equal(h.fits(),1);assert.equal(h.angle(),0);assert.equal(h.frames.size,0);
});
test('reduced motion still frames the mesh but never starts animation', () => {
  const h=introHarness(true);h.motion.show();h.frame(0);
  assert.equal(h.fits(),1);assert.equal(h.angle(),0);assert.equal(h.frames.size,0);
});
test('restore a saved camera only for the matching view context', () => {
  let fits = 0;
  const motion = Design.createIntroMotion({fit:()=>fits++, savedContext:'cube-30'});
  motion.show('cube-30');
  assert.equal(fits,0);
  motion.show('cube-50');
  assert.equal(fits,1);
  assert.equal(motion.context(), 'cube-50');
});
test('switching geometry fits the new object once without starting rotation', () => {
  const h=introHarness();h.motion.show('cell');
  h.motion.show('tire');h.motion.show('tire');
  assert.equal(h.fits(),2);assert.equal(h.frames.size,0);
});
test('independent viewers each fit once and preserve their own view on mesh updates', () => {
  const cell=introHarness(), tire=introHarness(), final=introHarness();
  cell.motion.show('cell');tire.motion.show('tire');final.motion.show('result');
  cell.motion.show('cell');tire.motion.show('tire');final.motion.show('result');
  assert.deepEqual([cell.fits(),tire.fits(),final.fits()],[1,1,1]);
  assert.deepEqual([cell.frames.size,tire.frames.size,final.frames.size],[0,0,0]);
});
test('layout renderer receives only the newest mesh and no mesh on validation error', async () => {
  const pending=[],shown=[];
  const refresh=Design.createLayoutValidator(() => new Promise((resolve,reject)=>pending.push({resolve,reject})),
    (text,error,response)=>shown.push({error,response}));
  const one=refresh.update({}),two=refresh.update({});
  pending[1].resolve({layout_mesh:{points:[1,2,3],lines:[]}}); await two;
  pending[0].resolve({layout_mesh:{points:[9,9,9],lines:[]}}); await one;
  assert.deepEqual(shown,[{error:false,response:{layout_mesh:{points:[1,2,3],lines:[]}}}]);
  const three=refresh.update({});pending[2].reject(Error('invalid CH'));await three;
  assert.equal(shown[1].error,true);assert.equal(shown[1].response,undefined);
});
test('expanded parameter UI invalidates pre-expansion browser assets', () => {
  const html=fs.readFileSync(path.join(__dirname,'../../web/templates/design.html'),'utf8');
  for(const [asset,oldVersion] of [['workspace_fields.js',1],['design_workspace.js',6]]) {
    const match=html.match(new RegExp(asset.replace('.', '\\.')+'\\?v=(\\d+)'));
    assert.ok(match && Number(match[1])>oldVersion, asset+' must not reuse the old cached renderer');
  }
});
test('effective placement summary distinguishes fitted counts and pitch', () => {
  assert.equal(Design.layoutLabel(null),'');
  assert.match(Design.layoutLabel({circumferential_count:8,circumferential_pitch_mm:17.6715,
    radial_count:1,radial_pitch_mm:10.2,axial_count:1,axial_pitch_mm:20}),
    /Circumferential 8 × 17.67 mm.*Radial 1 × 10.20 mm.*Axial 1 × 20.00 mm/);
  assert.match(Design.layoutLabel({radial_count:10.2/14,radial_pitch_mm:14}), /Radial 0.729 × 14.00 mm/);
});
test('a pending generation only selects its result while the view revision is unchanged', async () => {
  let resolve,revision=0;const selected=[];
  const pending=Design.selectSubmittedJob(new Promise(r=>resolve=r),()=>revision===0,id=>selected.push(id));
  revision++;resolve({id:'old'});await pending;
  assert.deepEqual(selected,[]);
  await Design.selectSubmittedJob(Promise.resolve({id:'new'}),()=>true,id=>selected.push(id));
  assert.deepEqual(selected,['new']);
});
test('zero-valued shape parent hides but preserves its dependent input', () => {
  const container=root();
  const f=Fields.render(container,[
    {key:'bow',label:'Bow',type:'number',min:0,max:10},
    {key:'skew',label:'Skew',type:'number',min:-1,max:1,visible_when:{field:'bow',not_equals:0}},
  ],{bow:0,skew:.5});
  assert.equal(f.rows.skew.hidden,true);
  f.controls.bow[0].value='2';f.controls.bow[0].oninput();
  assert.equal(f.rows.skew.hidden,false);assert.equal(f.read().skew,.5);
});
test('validated layout ignores stale responses after input or context changes', async () => {
  const pending=[];const shown=[];
  const refresh=Design.createLayoutValidator(request=>new Promise(resolve=>pending.push({request,resolve})),v=>shown.push(v));
  const first=refresh.update({parameters:{phase_deg:0}});
  const second=refresh.update({parameters:{phase_deg:10}});
  pending[1].resolve({effective_layout:{circumferential_count:10,circumferential_pitch_mm:14}});
  await second;
  pending[0].resolve({effective_layout:{circumferential_count:16,circumferential_pitch_mm:9}});
  await first;
  assert.equal(shown.length,1); assert.match(shown[0],/Circumferential 10/);
  const third=refresh.update({});refresh.invalidate();pending[2].resolve({effective_layout:{circumferential_count:20,circumferential_pitch_mm:7}});await third;
  assert.equal(shown.length,1);
});
test('adaptive sampling displays the actual grid rather than the base resolution', () => {
  assert.equal(Design.samplingLabel({request:{resolution:128},
    receipt:{provider_metadata:{grid_shape:[201,201,35]}}}), ' · Grid 201×201×35');
  assert.equal(Design.samplingLabel({request:{resolution:128},
    receipt:{provider_metadata:{grid_shape:[128,128,128]}}}), '');
  assert.equal(Design.samplingLabel({request:{resolution:128}}), '');
});
test('print check labels distinguish unknown, failed, passed and stale evidence', () => {
  assert.equal(Design.printCheckLabel(null), 'Not checked');
  assert.match(Design.printCheckLabel({current:true,result:{printing_requirements:{printable:null,support_required:true,reasons:['support_removal_unassessed']}}}), /Unassessed.*Required.*support_removal/);
  assert.match(Design.printCheckLabel({current:false,result:{printing_requirements:{printable:true,support_required:false}}}), /Stale/);
  assert.match(Design.printCheckLabel({current:true,result:{printing_requirements:{printable:true,support_required:false}}}), /Passed.*Not required/);
});
const geometry = {
  id: "third_shape",
  version: "1.0.0",
  label: "Third Shape",
  representations: ["solid", "network"],
  default_representation: "solid",
  fields: [{ key: "amount", label: "Amount", type: "number", min: 1, max: 10 }],
  defaults: { amount: 3 },
  representation_parameters: {
    network: {
      fields: [
        { key: "level", label: "Level", type: "number", min: -2, max: 2 },
      ],
      defaults: { level: 0 },
    },
  },
};

test('descriptor sections partition active design fields without losing legacy or fixed inputs', () => {
  const g = {...geometry, fields:[
    {key:'diameter'}, {key:'thickness'}, {key:'seed'},
  ], parameter_roles:{diameter:'design', thickness:'design', seed:'fixed'},
  parameter_sections:[
    {id:'tire', label:'Tire parameters', fields:['diameter']},
    {id:'unit_cell', label:'Unit-cell parameters', fields:['thickness', 'seed']},
  ]};
  assert.deepEqual(Design.parameterSections(g, 'solid'), [
    {id:'tire', label:'Tire parameters', fields:['diameter']},
    {id:'unit_cell', label:'Unit-cell parameters', fields:['thickness']},
  ]);
  assert.deepEqual(Design.parameterSections(g, 'network'), [
    {id:'design', label:'Design variables', fields:['level']},
  ]);
  assert.deepEqual(Design.parameterSections(geometry, 'solid'), [
    {id:'design', label:'Design variables', fields:['amount']},
  ]);
});

test('annular type filtering and derived dimensions survive switching families and modules', async () => {
  const planar = {...geometry, id:'airless_straight', design_dimension:'2d', dimension_mode:'annular',
    defaults:{outer_diameter_mm:60, width_mm:20}, representations:['planar_extruded'], default_representation:'planar_extruded'};
  const spatial = {...planar, id:'airless_twisted', design_dimension:'3d', representations:['spatial'], default_representation:'spatial'};
  assert.deepEqual(Design.designTypes([planar, spatial]), ['2d','3d']);
  assert.deepEqual(Design.designTypes([geometry]), []);
  assert.deepEqual(Design.geometriesForType([planar, spatial], '2d').map(g=>g.id), ['airless_straight']);
  const model = Design.createModel();
  await model.selectModule('tire', async()=>({geometries:[planar, spatial]}));
  assert.deepEqual(model.draft.specimen_size_mm, [60,60,20]);
  model.draft.parameters.outer_diameter_mm = 70;
  model.draft.parameters.width_mm = 15;
  model.selectGeometry('airless_twisted');
  model.selectGeometry('airless_straight');
  assert.deepEqual(Design.derivedSize(model.geometry, model.draft.parameters), [70,70,15]);
  await model.selectModule('unit', async()=>({geometries:[geometry]}));
  await model.selectModule('tire', async()=>({geometries:[planar, spatial]}));
  assert.deepEqual(model.draft.specimen_size_mm, [70,70,15]);
  assert.equal(model.draft.geometry_id, 'airless_straight');
});

test("metadata renders every field kind and preserves hidden values in submission", () => {
  const el = root();
  const fields = [
    { key: "mode", label: "Mode", type: "enum", options: ["a", "b"] },
    {
      key: "size",
      label: "Size",
      type: "number",
      min: 0,
      max: 10,
      unit: "mm",
      visible_when: { field: "mode", equals: "b" },
    },
    { key: "count", label: "Count", type: "integer", min: 1, max: 4 },
    { key: "enabled", label: "Enabled", type: "boolean" },
    { key: "name", label: "Name", type: "text" },
    {
      key: "vector",
      label: "Vector",
      type: "vector",
      length: 3,
      min: 0,
      max: 9,
    },
  ];
  const view = Fields.render(el, fields, {
    mode: "a",
    size: 2,
    count: 1,
    enabled: true,
    name: "<script>",
    vector: [1, 2, 3],
  });
  assert.equal(view.rows.size.hidden, true);
  assert.equal(view.read().size, 2);
  const mode = all(el).find((n) => n.name === "mode");
  mode.value = "b";
  mode.onchange();
  assert.equal(view.rows.size.hidden, false);
  assert.deepEqual(view.read(), {
    mode: "b",
    size: 2,
    count: 1,
    enabled: true,
    name: "<script>",
    vector: [1, 2, 3],
  });
  assert.equal(all(el).find((n) => n.name === "count").step, "1");
  all(el).find((n) => n.name === "size").value = "";
  assert.equal(view.read().size, null);
});
test("representation schemas replace inactive fields without geometry-name branches", () => {
  assert.deepEqual(
    Design.parameters(geometry, "network"),
    geometry.representation_parameters.network,
  );
  assert.deepEqual(Design.parameters(geometry, "solid").defaults, {
    amount: 3,
  });
  assert.deepEqual(
    Design.orientationAxes(
      {
        ...geometry,
        orientation_axes: ["z"],
        representation_orientation_axes: { network: ["x", "y", "z"] },
      },
      "network",
    ),
    ["x", "y", "z"],
  );
});
test("stochastic geometry selection supplies a repeatable seed and refresh preserves user seed", async () => {
  const model = Design.createModel();
  const geometries = [geometry, ...["spinodoid", "voronoi"].map(id => ({...geometry, id, stochastic: true}))];
  await model.selectModule("third", async () => ({geometries}));
  assert.equal(model.draft.seed, null);
  for (const id of ["spinodoid", "voronoi"]) {
    model.selectGeometry(id);
    assert.ok(Number.isInteger(model.draft.seed), `${id} must submit an integer seed`);
    assert.ok(model.draft.seed >= 0 && model.draft.seed <= 4294967295);
    const seed = model.draft.seed;
    model.selectGeometry(id);
    assert.equal(model.draft.seed, seed);
    model.draft.seed = 0;
    await model.selectModule("third", async () => ({geometries}));
    assert.equal(model.draft.seed, 0);
  }
});
test("catalog-driven selection accepts a third provider and rejects stale geometry responses", async () => {
  const model = Design.createModel();
  let release;
  const first = model.selectModule(
    "first",
    () => new Promise((r) => (release = r)),
  );
  await model.selectModule("third", async () => ({ geometries: [geometry] }));
  release({ geometries: [{ ...geometry, id: "old" }] });
  await first;
  assert.equal(model.moduleId, "third");
  assert.equal(model.geometry.id, "third_shape");
  assert.equal(model.draft.parameters.amount, 3);
});
test("same selection refresh and arriving job results cannot replace dirty inputs or relabel old result", async () => {
  const model = Design.createModel();
  await model.selectModule("third", async () => ({ geometries: [geometry] }));
  model.draft.parameters.amount = 7;
  await model.selectModule("third", async () => ({ geometries: [geometry] }));
  assert.equal(model.draft.parameters.amount, 7);
  const job = {
    id: "old",
    state: "succeeded",
    request: {
      module_id: "third",
      geometry_id: "third_shape",
      quality: "preview",
    },
    receipt: {},
  };
  model.acceptJobs([job]);
  await model.selectModule("new", async () => ({
    geometries: [{ ...geometry, id: "next" }],
  }));
  assert.equal(model.jobs[0].request.geometry_id, "third_shape");
  assert.equal(job.request.geometry_id, "third_shape");
});
test("job history bounds rendering and ignores older poll responses", () => {
  const model = Design.createModel();
  const old = model.beginJobs(),
    fresh = model.beginJobs();
  model.acceptJobs(
    Array.from({ length: 30 }, (_, i) => ({
      id: String(i),
      state: "succeeded",
    })),
    fresh,
  );
  model.acceptJobs([{ id: "stale" }], old);
  assert.equal(model.jobs.length, 20);
  assert.equal(model.jobs[0].id, "0");
});
test("API error shapes stay visible and structured numeric validation is not flattened away", () => {
  assert.equal(
    Design.errorMessage({
      detail: {
        code: "invalid_request",
        message: "resolution must be an integer",
      },
    }),
    "resolution must be an integer",
  );
  assert.match(
    Design.errorMessage({
      detail: [{ loc: ["body", "resolution"], msg: "Invalid number" }],
    }),
    /resolution.*Invalid number/,
  );
});
test("concurrent poll and view share one artifact fetch without keeping old large buffers", async () => {
  let requests = 0,
    release;
  const loader = Design.createArtifactLoader(() => {
    requests++;
    return new Promise((r) => (release = r));
  });
  const first = loader("immutable-job-hash"),
    second = loader("immutable-job-hash");
  assert.equal(requests, 1);
  release("bytes");
  assert.equal(await first, "bytes");
  assert.equal(await second, "bytes");
});

test("representation drafts retain independent parameters and valid orientation by provider identity", async () => {
  const model = Design.createModel();
  const descriptor = {
    ...geometry,
    representation_orientation_axes: { solid: ["z"], network: ["x", "y", "z"] },
  };
  await model.selectModule("first", async () => ({ geometries: [descriptor] }));
  model.draft.parameters.amount = 7;
  model.draft.orientation_deg = [0, 0, 25];
  model.selectRepresentation("network");
  assert.deepEqual(model.draft.parameters, { level: 0 });
  assert.deepEqual(model.draft.orientation_deg, [0, 0, 0]);
  model.draft.parameters.level = 0.25;
  model.draft.orientation_deg = [15, 10, 30];
  model.selectRepresentation("solid");
  assert.deepEqual(model.draft.parameters, { amount: 7 });
  assert.deepEqual(model.draft.orientation_deg, [0, 0, 25]);
  model.selectRepresentation("network");
  assert.deepEqual(model.draft.parameters, { level: 0.25 });
  assert.deepEqual(model.draft.orientation_deg, [15, 10, 30]);
  await model.selectModule("second", async () => ({
    geometries: [descriptor],
  }));
  assert.equal(model.draft.parameters.amount, 3);
  await model.selectModule("first", async () => ({ geometries: [descriptor] }));
  assert.equal(model.draft.parameters.amount, 7);
  await model.selectModule("first", async () => ({
    geometries: [{ ...descriptor, version: "2.0.0" }],
  }));
  assert.equal(model.draft.parameters.amount, 3);
});

// Real boot handlers, delayed transport only. The request assertion catches
// invisible stale-model commits even when the visible field remains unchanged.
async function bootHarness(actions = ["preview", "generate"], descriptorOverrides = {}) {
  const nodes = new Map();
  const doc = { createElement: (t) => new Element(t, doc),
    getElementById: (id) => {
      if (!nodes.has(id)) nodes.set(id, new Element("div", doc));
      return nodes.get(id);
    }};
  const g = (id) => ({...geometry, id: "g" + id,
    agent_handoff: id === "a", fields: [{key: id + "_value", label: id, type: "number"}],
    defaults: {[id + "_value"]: 1}, ...descriptorOverrides[id]});
  const profiles = ["a", "b", "missing"].map((id) => ({id, name: id, revision: 1,
    available: id !== "missing", request: {module_id: id, geometry_id: "g" + id,
      provider_version: "1.0.0", representation: g(id).default_representation, parameters: g(id).defaults,
      specimen_size_mm: [10,10,10], orientation_deg: [0,0,0], seed: null, quality:"preview", resolution:48}}));
  let release, delayed, deletion, jobs = [], jobError = null;
  const timers = [];
  const sent = [];
  global.document = doc;
  global.window = {location:{search:""}, addEventListener() {}};
  global.WorkspaceFields = Fields;
  global.confirm = () => true;
  const timeout = global.setTimeout;
  global.setTimeout = (fn, ms) => { timers.push({fn, ms}); return timers.length; };
  global.fetch = async (url, options) => {
    if (options.method !== "GET") sent.push({url, method: options.method, body: JSON.parse(options.body)});
    if (url.endsWith("/geometries") && url.includes("/" + delayed + "/"))
      await new Promise((resolve) => {release = resolve;});
    if (options.method === "DELETE" && deletion)
      await new Promise((resolve) => {release = resolve;});
    let data;
    if (url.endsWith("/modules")) data = {modules: ["a","b"].map((id) => ({id, label:id,
      actions, state:{enabled:true}, icon_url:"/icon"})), errors:[]};
    else if (url.endsWith("/geometries")) data = {geometries:[g(url.split("/").at(-2))]};
    else if (url.endsWith("/jobs") && options.method === "POST") {
      if (jobError) return {ok:false, json:async () => ({detail:{message:jobError}})};
      const job = {id:"created-job", state:"queued", ...JSON.parse(options.body)};
      jobs = [job]; data = job;
    }
    else if (url.split('?')[0].endsWith("/jobs")) data = {jobs};
    else if (options.method === "POST" || options.method === "PUT") data = {id:"saved", ...JSON.parse(options.body)};
    else data = {profiles};
    return {ok:true, json:async () => data};
  };
  Design.boot();
  const flush = async () => {for (let i=0;i<20;i++) await Promise.resolve();};
  await flush();
  const node = (id) => doc.getElementById(id);
  node("preview-resolution").value = "48";
  node("final-resolution").value = "96";
  const choose = (id) => {node("profile-select").value=id; return node("profile-select").onchange();};
  return {node, sent, choose, flush, jobs: value => jobs=value, jobError: value => jobError=value,
    poll: async () => {await timers.filter(t=>t.ms===1500).at(-1).fn();},
    delay: (id) => delayed=id, deleteDelay: () => deletion=true,
    release: () => release(), close: () => {global.setTimeout=timeout;}};
}

test('returning to a module restores its unsaved edits without selecting a saved write target', async () => {
  const h = await bootHarness();
  const select = i => h.node('design-modules').children[i].children[0].onclick();
  try {
    assert.match(h.node('selection-state').textContent, /select.*module/i);
    assert.ok(h.node('generate-design').disabled);
    await select(0);
    const input=all(h.node('design-fields')).find(n=>n.name==='a_value');
    input.value='146'; input.oninput();
    h.node('profile-name').value='Edited';
    h.node('profile-name').oninput();
    await select(1);
    assert.notEqual(h.node('save-state').textContent,'Unsaved');
    await select(0);
    assert.equal(h.node('save-state').textContent,'Unsaved');
    assert.equal(h.node('profile-name').value,'Edited');
    assert.equal(Number(all(h.node('design-fields')).find(n=>n.name==='a_value').value),146);
    await h.node('save-profile').onclick();
    assert.equal(h.sent.at(-1).method,'POST');
    await select(1); await select(0);
    assert.notEqual(h.node('save-state').textContent,'Unsaved');
  } finally { h.close(); }
});

test('a failed profile switch cannot write the old draft to the new profile', async () => {
  const h = await bootHarness();
  try {
    await h.choose('a');
    const fetch = global.fetch;
    global.fetch = (url, options) => url.includes('/b/geometries')
      ? Promise.reject(Error('Connection lost')) : fetch(url,options);
    await h.choose('b');
    assert.equal(h.node('profile-select').value, 'a');
    assert.equal(h.node('profile-name').value, 'a');
    assert.equal(h.node('geometry-select').value, 'ga');
    await h.node('save-profile').onclick();
    assert.equal(h.sent.at(-1).url, '/api/design/profiles/a');
  } finally { h.close(); }
});

test('a pending profile switch blocks scripted writes and generation',async()=>{
  const h=await bootHarness();
  try {
    await h.choose('a'); h.delay('b');
    const load=h.choose('b'); await h.flush();
    assert.equal(h.node('save-profile').disabled,true);
    assert.equal(h.node('generate-design').disabled,true);
    await h.node('save-profile').onclick();
    await h.node('generate-design').onclick();
    assert.equal(h.sent.length,0);
    h.release();await load;
    assert.equal(h.node('save-profile').disabled,false);
  } finally { h.close(); }
});

test('geometry draft retains the crop, seed, resolution and explicit strict cleanup policy',async()=>{
  const m=Design.createModel();
  await m.selectModule('m', async()=>({geometries:[geometry,{...geometry,id:'second'}]}));
  Object.assign(m.draft,{specimen_size_mm:[50,40,30],seed:0,resolution:145});
  delete m.draft.boundary_cleanup;
  m.selectGeometry('second');
  m.selectGeometry(geometry.id);
  assert.deepEqual(m.draft.specimen_size_mm,[50,40,30]);
  assert.equal(m.draft.seed,0);
  assert.equal(m.draft.resolution,145);
  assert.ok(!m.draft.boundary_cleanup);
});

test('only present matching printer and STL evidence is shown',()=>{
  const check = {current:true,identity:{profile_id:'A',geometry_sha256:'mesh'}};
  assert.equal(Design.selectedPrintCheck([check],'B','mesh'),null);
  assert.equal(Design.selectedPrintCheck([check],'A','old'),null);
  assert.equal(Design.selectedPrintCheck([check],'A','mesh'),check);
  assert.equal(Design.selectedPrintCheck([{...check,current:undefined}],'A','mesh'),null);
});

test('cleanup checkbox persists to profile and legacy profiles stay strict', async () => {
  const h = await bootHarness();
  try {
    await h.choose('a');
    assert.equal(h.node('boundary-cleanup').checked, false);
    h.node('boundary-cleanup').checked = true;
    h.node('boundary-cleanup').oninput();
    await h.node('save-profile').onclick();
    assert.equal(h.sent.at(-1).body.request.boundary_cleanup, true);
    h.node('boundary-cleanup').checked = false;
    h.node('boundary-cleanup').oninput();
    await h.node('generate-design').onclick();
    assert.equal(h.sent.at(-1).url, '/api/design/jobs');
    assert.equal(h.sent.at(-1).body.request.boundary_cleanup, undefined);
  } finally { h.close(); }
});

test('annular structure selector submits the selected material mode and restores its own draft', async () => {
  const shared=[{key:'outer_diameter_mm',type:'number'},{key:'width_mm',type:'number'}];
  const h=await bootHarness(['generate'],{a:{dimension_mode:'annular',design_dimension:'3d',
    representations:['cylindrical_sheet','network_positive','network_negative'],
    default_representation:'cylindrical_sheet',
    representation_labels:{cylindrical_sheet:'Sheet / wall',network_positive:'Solid network (+)',network_negative:'Solid network (−)'},
    fields:[...shared,{key:'wall_thickness_mm',type:'number'}],
    defaults:{outer_diameter_mm:60,width_mm:12,wall_thickness_mm:1.2},
    representation_parameters:{network_positive:{fields:[...shared,{key:'target_volume_fraction',type:'number'}],
      defaults:{outer_diameter_mm:60,width_mm:12,target_volume_fraction:.3}}}}});
  try {
    await h.choose('a');
    assert.equal(h.node('representation-row').hidden,false,'Structure choice must remain visible for tires');
    assert.deepEqual(h.node('representation-select').children.map(n=>n.textContent),
      ['Sheet / wall','Solid network (+)','Solid network (−)']);
    h.node('representation-select').value='network_positive';
    h.node('representation-select').onchange();
    assert.equal(all(h.node('design-fields')).filter(n=>n.name==='wall_thickness_mm').length,0);
    const vf=all(h.node('design-fields')).find(n=>n.name==='target_volume_fraction');
    vf.value='.4';vf.oninput();
    h.node('representation-select').value='cylindrical_sheet';h.node('representation-select').onchange();
    assert.equal(all(h.node('design-fields')).find(n=>n.name==='wall_thickness_mm').value,'1.2');
    h.node('representation-select').value='network_positive';h.node('representation-select').onchange();
    assert.equal(all(h.node('design-fields')).find(n=>n.name==='target_volume_fraction').value,'0.4');
    await h.node('generate-design').onclick();
    const req=h.sent.find(r=>r.url.endsWith('/jobs')).body.request;
    assert.equal(req.representation,'network_positive');
    assert.equal(req.parameters.target_volume_fraction,.4);
    assert.equal('wall_thickness_mm' in req.parameters,false);
  } finally {h.close();}
});

for (const interruption of ["new", "empty", "unavailable"]) {
  test("profile load interrupted by " + interruption + " cannot commit invisible request", async () => {
    const h = await bootHarness();
    try {
      await h.choose("b"); h.delay("a"); const loading = h.choose("a"); await h.flush();
      if (interruption === "new") h.node("new-profile").onclick();
      else await h.choose(interruption === "empty" ? "" : "missing");
      h.release(); await loading;
      assert.equal(h.node("geometry-select").value, "gb");
      if (interruption === "unavailable") h.node("new-profile").onclick();
      h.node("profile-name").value="new draft";
      await h.node("save-profile").onclick();
      const outgoing = h.sent.at(-1).body.request;
      assert.equal(outgoing.module_id, "b");
      assert.equal(outgoing.geometry_id, "gb");
      assert.deepEqual(outgoing.parameters, {b_value:1});
    } finally {h.close();}
  });
}

test("delayed delete cannot clear another selected profile or change next update target", async () => {
  const h = await bootHarness();
  try {
    await h.choose("a"); h.deleteDelay();
    const deleting=h.node("delete-profile").onclick(); await h.flush();
    await h.choose("b"); h.release(); await deleting;
    assert.equal(h.node("profile-name").value, "b");
    await h.node("save-profile").onclick();
    assert.equal(h.sent.at(-1).url, "/api/design/profiles/b");
    assert.equal(h.sent.at(-1).method, "PUT");
    assert.equal(h.sent.at(-1).body.request.geometry_id, "gb");
  } finally {h.close();}
});

test("preview-only modules cannot create new workspace geometry", async () => {
  const h=await bootHarness(["preview"]);
  try {
    await h.choose("b");
    assert.equal(h.node("generate-design").disabled, true);
    assert.equal(h.node("save-profile").disabled, true);
    assert.match(h.node("selection-state").textContent, /Manual only/);
    await h.node("generate-design").onclick(); // scripted calls must also fail closed
    assert.equal(h.sent.filter((r) => r.url.endsWith("/jobs")).length, 0);
    await h.choose("a");
    assert.match(h.node("selection-state").textContent, /requires Generate/);
  } finally {h.close();}
});

for (const actions of [["generate"], ["preview", "generate"]]) {
  test("new profile POST uses supported quality for " + actions.join("+"), async () => {
    const h = await bootHarness(actions);
    try {
      await h.node("design-modules").children[0].children[0].onclick();
      h.node("final-resolution").value = "96";
      h.node("profile-name").value = "New supported draft";
      await h.node("save-profile").onclick();
      assert.equal(h.sent.at(-1).url, "/api/design/profiles");
      assert.equal(h.sent.at(-1).method, "POST");
      assert.equal(h.sent.at(-1).body.request.quality, "final");
      assert.equal(h.sent.at(-1).body.request.resolution, 96);
      assert.equal(h.node("generate-design").disabled, false);
      assert.match(h.node("selection-state").textContent, /Agent handoff supported/);
    } finally {h.close();}
  });
}

test("parameter roles group only active fields without dropping values", () => {
  const g = {...geometry, parameter_roles:{amount:"numerical",level:"design"}};
  assert.deepEqual(Design.parameterGroups(g,"solid"), {design:[],settings:["amount"]});
  assert.deepEqual(Design.parameterGroups(g,"network"), {design:["level"],settings:[]});
  assert.deepEqual(Design.parameterGroups(geometry,"solid"), {design:["amount"],settings:[]});
});
test("loading an old preview profile edits a final draft without rewriting history", async () => {
  const h=await bootHarness();
  try {
    await h.choose("a");
    assert.equal(h.node("final-resolution").value,"128");
    assert.equal(h.sent.length,0);
    await h.node("save-profile").onclick();
    assert.equal(h.sent.at(-1).body.request.quality,"final");
    assert.equal(h.sent.at(-1).body.request.resolution,128);
  } finally {h.close();}
});
test("color preferences produce bounded RGB and reject non-colors", () => {
  assert.deepEqual(Design.colorRGB("#ff8000"),[1,128/255,0]);
  assert.equal(Design.normalizeColor("#AAbb00"),"#aabb00");
  for (const bad of [null,"red","#fff","javascript:bad"]) {
    assert.equal(Design.normalizeColor(bad),"#3d94b8");
  }
});
