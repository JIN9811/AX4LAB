const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(require.resolve('../../web/static/planning.js'), 'utf8');
const functions = source.slice(source.indexOf('function workcellClearanceWarning('), source.indexOf('function renderResearchReview('));

async function render(data, values) {
  const posted = [];
  const body = {replaceChildren(){}, append(child){ this.form = child; }};
  const section = {children:[{}, {}, body]};
  const coverage = {};
  const form = {isConnected:true, elements:{specimens:{valueAsNumber:1}, removal:{}, parallel:{length:1,value:"1"},
    station:{options:data.routes.map(r => ({value:r.station}))}, support_free_pickup:{checked:false}},
    querySelector(selector){return selector === "[data-pickup-coverage]" ? coverage : {};}};
  const sandbox = {
    document:{createElement:tag => tag === 'section' ? section : form},
    escapeHtml:s=>String(s).replaceAll('<','&lt;'),
    FormData:class extends Map {constructor(){ super(Object.entries(values)); }},
    fetch:async function(path, options) {
      if (options.method === 'POST') posted.push([path, JSON.parse(options.body)]);
      return {ok:true, json:async () => options.method ? {reviewed:true} : data};
    }
  };
  vm.runInNewContext(functions, sandbox);
  sandbox.mountWorkcellReview({prepend(){}}, 'request');
  await section.children[0].onclick();
  assert.equal(body.form,form,section.children[1].textContent);
  await form.onsubmit({preventDefault(){}});
  assert.equal(posted.length,1);
  assert.equal(posted[0][0],'/api/experiments/workcell');
  return {html:form.innerHTML,summary:body.textContent,fields:form.elements,command:posted[0][1],coverage};
}
const task = {task_id:'printer-scale-utm-right',revision:13};
const view = {revision:'r',issues:[],task,stages:['equipment'],utm:'QM100T',size:[50,50,50],
  routes:[{printer:'450',station:'printer_right',camera:'wrist',task}],cas_scale:{profile_id:'CAS'},
  removal:{task_id:'utm-pick-auto',revision:2}};
const inputs = {specimens:'1',parallel:'1',station:'printer_right',fit:'on',tare:'on',removal:'on',
  speed_mm_min:'50',end_displacement_mm:'35',load_range_kgf:'2000'};

test('retained print has a per-run budget and collection review, with no manual placement order', async () => {
  const result = await render({...view,support_free_pickup:{station:'printer_right',max_print_time_min:300}},
    {...inputs,support_free_pickup:'on'});
  assert.match(result.html,/300 min per print/);
  assert.match(result.html,/name="support_free_pickup" type="checkbox" required/);
  assert.doesNotMatch(result.html,/wait for placement|name="next_design"/);
  assert.equal(result.fields.removal.required,true);
  assert.equal(result.command.support_free_pickup_confirmed,true);
  assert.equal(result.command.empty_bed_confirmed,undefined);
  assert.equal(result.command.parameters.end_displacement_mm,35);
  assert.match(result.summary,/Support-free/);
});

test('supplied and standard prints do not silently opt in to a support-free trial',async () => {
  for (const existing_specimen of [true,false]) {
    const result = await render({...view,existing_specimen},{...inputs,bed_clear:'on'});
    assert.doesNotMatch(result.html,/name="support_free_pickup"/);
    assert.equal(result.command.support_free_pickup_confirmed,undefined);
    assert.equal(result.command.empty_bed_confirmed,undefined);
    assert.equal(result.html.includes('Stage before start'),existing_specimen);
    assert.doesNotMatch(result.html,/wait for placement/);
  }
});

test("reviewed catalog order locks the count and displays each design", async () => {
  const series = {sha256:"7".repeat(64), items:[
    {ordinal:1,geometry_id:"simple_cubic",representation:"strut",parameters:{strut_diameter_mm:1.6}},
    {ordinal:2,geometry_id:"schwarz_p",representation:"sheet",parameters:{wall_thickness_mm:1.4}},
    {ordinal:3,geometry_id:"simple_cubic",representation:"strut",parameters:{strut_diameter_mm:1.6}}
  ]};
  const result = await render({...view, specimen_series:series},{...inputs,specimens:"3"});
  assert.match(result.html, /name="specimens"[^>]+value="3"[^>]+readonly/);
  assert.match(result.html, /simple_cubic[\s\S]*schwarz_p[\s\S]*simple_cubic/);
  assert.match(result.html, /1\.4/);
  assert.equal(result.command.specimens,3);
  assert.equal(result.fields.removal.required,true);
  assert.equal(result.command.specimen_series,undefined);
});

test("a reviewed printer pair carries the second printer and both retained finishes", async () => {
  const pair = {...view, support_free_pickup:{station:"printer_right",printer:"450",
    paired_selection:{policy:"auto",allowed_profile_ids:["425","450"]}},
    routes:[...view.routes,{printer:"425",station:"printer_left",camera:"wrist",
      task:{task_id:"printer-scale-utm-left",revision:13}}]};
  const selected = await render(pair,{...inputs,parallel:"2",specimens:"3",
    support_free_pickup:"on",station:"printer_left"});
  assert.match(selected.html,/425/);
  assert.match(selected.html,/both printers/i);
  assert.equal(selected.command.paired_pickup_confirmed,true);
  assert.equal(selected.command.first_station,"printer_left");
  assert.match(selected.summary,/450/);
  assert.match(selected.summary,/425/);
  const solo = await render(pair,{...inputs,parallel:"1",specimens:"2",support_free_pickup:"on"});
  assert.ok(!solo.command.paired_pickup_confirmed);
  assert.doesNotMatch(solo.summary,/425/);
  const {parallel,station,support_free_pickup} = solo.fields;
  assert.equal(station.options[1].disabled,true);
  assert.equal(station.value,"printer_right");
  support_free_pickup.checked = true;
  parallel.value = "2"; parallel.onchange();
  assert.equal(support_free_pickup.checked,false);
  assert.equal(station.options[1].disabled,false);
  assert.match(solo.coverage.textContent,/450.*425/);
  station.value = "printer_left";
  parallel.value = "1"; parallel.onchange();
  assert.equal(station.value,"printer_right");
  assert.equal(station.options[1].disabled,true);
  assert.doesNotMatch(solo.coverage.textContent,/425/);
});

test("catalog search review names the varied and fixed geometry and never writes the domain from the form",async()=>{
  const domain={geometry_id:"simple_cubic",parameter:"strut_diameter_mm",unit:"mm",bounds:[1.6,2.2],
    design_profile_id:"<untrusted>",design_profile_revision:3,fixed_parameters:{cell_size_mm:10}};
  const result=await render({...view,catalog_search:{domain,initial_design_size:2}},{...inputs,specimens:"4"});
  assert.match(result.html,/strut_diameter_mm/);
  assert.match(result.html,/1\.6.*2\.2.*mm/);
  assert.match(result.html,/cell_size_mm.*10/);
  assert.match(result.html,/LHS.*2/);
  assert.doesNotMatch(result.html,/<untrusted>/);
  assert.equal(result.command.specimens,4);
  assert.equal(result.command.catalog_search,undefined);
});

test("the reviewed Chat schedule selects both printers without a hidden fallback to one", async ()=>{
  const pair={...view,routes:[...view.routes,{printer:"425",station:"printer_left",camera:"wrist",task}],
    requested_schedule:{specimens:7,parallel_printers:2}};
  const r=await render(pair,{...inputs,specimens:"7",parallel:"2"});
  assert.match(r.html,/name="specimens"[^>]+value="7"[^>]*readonly/);
  assert.match(r.html,/name="parallel"[^>]*>\s*<option[^>]*>2<\/option>/);
  assert.equal(r.fields.parallel.value,"2");
  assert.equal(r.command.specimens,7);
  assert.equal(r.command.parallel_printers,2);
});

test("only Chat-requested QM100T fields are pinned and no confirmation is inferred", async ()=>{
  const result=await render({...view,requested_trial:{speed_mm_min:50,load_range_kgf:2000}},{...inputs});
  assert.match(result.html,/name="speed_mm_min"[^>]*value="50"[^>]*readonly/);
  assert.doesNotMatch(result.html,/name="end_displacement_mm"[^>]*readonly/);
  assert.match(result.html,/name="load_range_kgf"[^>]*>\s*<option[^>]*>2000<\/option>\s*<\/select>/);
  assert.equal(result.command.parameters.speed_mm_min,50);
  assert.equal(result.command.parameters.load_range_kgf,2000);
  assert.equal(result.command.parameters.end_displacement_mm,35);
  const checked = [...result.html.matchAll(/<input\b[^>]*\btype="checkbox"[^>]*>/g)]
    .filter(([tag])=>/\bchecked\b/.test(tag)).map(([tag])=>tag.match(/name="([^"]+)"/)?.[1]);
  assert.deepEqual(checked, ['prepare_rs']);
  assert.equal(result.command.prepare_rs,false);
  assert.equal(result.command.camera_restart_confirmed,undefined);
  assert.equal(result.command.empty_bed_confirmed,undefined);
});

test("the reviewed printer name and station stay together without changing the submitted station", async () => {
  const right = {label:"3DP-20P-450 <east>",profile_id:"opaque",station:"printer_right",revision:7};
  const route = {...view.routes[0],printer:right.profile_id};
  const selected = await render({...view,existing_specimen:true,requested_printer:right,routes:[route]},
    {...inputs,bed_clear:"on"});
  assert.match(selected.html,/value="printer_right"[^>]*>[^<]*3DP-20P-450 &lt;east>/);
  assert.doesNotMatch(selected.html,/opaque|<east>/);
  assert.match(selected.summary,/3DP-20P-450 <east>/);
  assert.equal(selected.command.first_station,"printer_right");
  assert.equal(selected.command.requested_printer,undefined);
  const other = await render({...view,requested_printer:{...right,station:"printer_left"},routes:[route]},inputs);
  assert.doesNotMatch(other.html,/3DP-20P-450/);
  assert.match(other.html,/opaque/);
});

test("research inputs show printer labels, pickup stations and only requested UTM fields", () => {
  const box = {};
  vm.runInNewContext(functions, box);
  const right = {label:"3DP-20P-450",profile_id:"opaque",station:"printer_right",revision:7};
  const left = {label:"3DP-20P-425",profile_id:"secret",station:"printer_left",revision:6};
  const names = box.reviewInputText("requested_printer",{policy:"auto",profiles:[left,right]});
  assert.match(names,/3DP-20P-425.*printer_left.*3DP-20P-450.*printer_right/);
  assert.doesNotMatch(names,/secret|opaque/);
  assert.match(box.reviewInputText("requested_printer",{policy:"auto"}),/automatic/i);
  assert.match(box.reviewInputText("requested_trial",{load_range_kgf:2000,end_displacement_mm:35}),/2000 kgf.*35 mm/);
  assert.equal(box.reviewInputText("requested_trial",{speed_mm_min:50}),"50 mm/min");
  assert.equal(box.reviewInputText("specimen_size_mm",[50,50,50]),"50 × 50 × 50");
});

test('a supplied specimen review has no vacancy field and does not assert an empty bed', async () => {
  const result = await render({...view, existing_specimen:true, printer_motion:{message:'G28 · <path>'}}, inputs);
  assert.doesNotMatch(result.html, /name="bed_clear"|bed empty|empty bed/i);
  assert.equal(result.command.empty_bed_confirmed, undefined);
  assert.match(result.html, /G28 · &lt;path>/);
  assert.equal(result.command.empty_pan_confirmed, true);
  assert.equal(result.command.transfer_fit_confirmed, true);
});

test('supplied workcell review shows the preloaded route and never manufactures a placement response', async () => {
  const result=await render({...view,existing_specimen:true},
    {...inputs,prepare_rs:'on',bed_clear:'on',placement_mode:'after_lower'});
  assert.match(result.html,/Stage before start · No access during cycle · Lower bed → wrist observation/);
  assert.doesNotMatch(result.html,/name="placement_mode"|name="bed_clear"|wait for placement|after_lower/);
  assert.equal(result.command.prepare_rs,true);
  assert.equal(result.command.empty_pan_confirmed,true);
  assert.equal(result.command.transfer_fit_confirmed,true);
  for(const field of ['empty_bed_confirmed','placement_mode','placement_id','hands_clear','specimen_placed']){
    assert.equal(result.command[field],undefined);
  }
  assert.match(result.summary,/Preloaded · Lower bed → wrist observation/);
});

test("the schedule summary follows phase size, count and eligible printers", () => {
  const box = {};
  vm.runInNewContext(functions,box);
  const options = {max_parallel:2, max_specimens:100, initial_design_size:4};
  assert.equal(box.workcellScheduleSummary(options,10,2),"4 LHS · 6 BO · Up to 2 printers");
  assert.equal(box.workcellScheduleSummary(options,2,1),"2 LHS · 1 printer · 2 available");
  assert.doesNotMatch(box.workcellScheduleSummary(options,1,1),/available|BO/);
  assert.match(box.workcellScheduleSummary({...options,missing_stages:["analysis"]},1,1),/analysis/);
});

test("workcell review respects server limits and does not offer a second lane for a shared printer", async () => {
  const same = {...view, routes:[...view.routes,{...view.routes[0],station:"printer_left"}],
    schedule_options:{max_parallel:1,max_specimens:20}};
  const result = await render(same,inputs);
  assert.match(result.html,/name="specimens"[^>]+max="20"/);
  result.fields.specimens.valueAsNumber = 4;
  result.fields.specimens.oninput();
  assert.equal(result.fields.parallel.length,1);
});

test("queue cards put current jobs first without changing reservation order and give holds precedence", () => {
  const {workcell,queueMessage} = require("../../web/static/live_cards.js");
  const queue = {limit:4,completed:2,width:2,waiting_for:"available_lane",items:[
    {ordinal:1,status:"accepted",accepted_order:1,printer:"A"},
    {ordinal:2,status:"accepted",accepted_order:2,printer:"B"},
    {ordinal:3,status:"printing",printer:"A"}
  ]};
  const card = workcell({specimen_pipeline:queue},"orchestrator",(_,content)=>content);
  assert.match(card,/Waiting for an available printer/);
  assert.ok(card.indexOf("#3") < card.indexOf("#2") && card.indexOf("#2") < card.indexOf("#1"));
  assert.deepEqual(queue.items.map(r=>r.ordinal),[1,2,3]);
  assert.equal(queueMessage({...queue,hold:"Restore status"}),"Restore status");
  assert.match(queueMessage({items:[{status:"waiting_input"}]}),/printer input/);
});
