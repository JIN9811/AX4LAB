"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {currentDesign} = require("../../web/static/live_conversation.js");
const read = name => fs.readFileSync(path.join(__dirname,"../../web/static",name), "utf8");
const runtime = read("planning.js"), chat = read("live_conversation.js");

function load(context, source, name, indent="") {
  const start = source.indexOf(indent + "function " + name + "(");
  assert.notEqual(start, -1);
  const end = source.indexOf("\n" + indent + "}", start);
  vm.runInContext(source.slice(start,end + indent.length + 2), context);
}
const run = "run-A", sid = "specimen-9", cid = "geometry-9";
const base = "/api/planning/artifacts/" + run + "/" + sid + "/";
const image = "/api/runs/" + run + "/artifact-file/design_geometry/" + sid + "/final-" + "e".repeat(32) + "/preview.png";
const spec = {specimen_id:sid,candidate_id:cid,existing_specimen:true,material:"PETG",
  geometry_request:{geometry_id:"diamond",representation:"sheet",specimen_size_mm:[30,35,40],
    parameters:{cell_size_mm:12,wall_thickness_mm:1.2}},
  qm100t_trial:{parameters:{speed_mm_min:20,end_displacement_mm:18,load_range_kgf:1000}},
  preview_image_url:image};
const state = {run_id:run,current_experiment_spec:spec};
const msg = {role:"design_ai",ok:true,experiment_spec:{specimen_id:sid,candidate_id:cid,material:"old"},
  artifacts:{preview_url:base+"specimen_preview.png",stl_url:base+"specimen.stl"}};

test("The compact active design can stand alone. Only the published STL link comes from chat", () => {
  const card = currentDesign(state);
  assert.equal(card.image,image);
  assert.equal(card.stl,"");
  assert.equal(card.reference,true);
  assert.equal(card.title,"Diamond · Sheet");
  assert.equal(card.dimensions,"30 × 35 × 40 mm");
  assert.equal(card.cell,"12 mm");
  assert.equal(card.wall,"1.2 mm");
  assert.deepEqual(card.trial,[["Speed","20 mm/min"],["End displacement","18 mm"],["Load range","1000 kgf"]]);
  assert.deepEqual(currentDesign(state,[msg]),{...card,stl:msg.artifacts.stl_url});
  const single = currentDesign({...state,current_experiment_spec:{...spec,existing_specimen:false,
    qm100t_trial:{parameters:{load_range_kgf:null,speed_mm_min:0,end_displacement_mm:false}}}});
  assert.equal(single.reference,false);
  assert.deepEqual(single.trial,[["Speed","0 mm/min"]]);
});

test("A restored conversation needs one complete, same-run, same-specimen and same-candidate image/mesh pair", () => {
  const old = {...state,current_experiment_spec:{...spec,preview_image_url:undefined}};
  assert.equal(currentDesign(old,[msg]).image,msg.artifacts.preview_url);
  for (const change of [{role:"specimen_ai"},{run_id:"other"},{ok:false},
    {experiment_spec:{...msg.experiment_spec,candidate_id:"other"}},
    {experiment_spec:{...msg.experiment_spec,specimen_id:"other"}},
    {artifacts:{...msg.artifacts,stl_url:base+"other.stl"}},
    {artifacts:{...msg.artifacts,preview_url:base+"../old/specimen_preview.png"}}]) {
    assert.equal(currentDesign(old,[{...msg,...change}]),null);
    assert.equal(currentDesign(state,[{...msg,...change}]).stl,"");
  }
  assert.equal(currentDesign({...state,run_id:"other"},[msg]),null);
  assert.equal(currentDesign({...state,mode:"replay"},[msg]),null);
  for (const change of [{run_id:"other"},{specimen_id:"other"},{design_evaluation:{candidate_id:"other"}},
    {preview_image_url:"https://example.invalid/image.png"},{preview_image_url:image+"?other"},
    {preview_image_url:image.replace(sid,"another")}])
    assert.equal(currentDesign({...state,current_experiment_spec:{...spec,...change}}),null);
});

test("Specimen updates leave the Chat landing, draft and history alone", () => {
  const scope={session_id:"session",run_id:run};
  const thread = {empty:{},history:[],draft:"keep"};
  const ctx = vm.createContext({window:{},scope,threads:{chat:thread},currentCard:null,currentDesign,
    showDesign:(node,value)=>{node.current=value;}});
  load(ctx,chat,"sync","  ");
  const session={planning_session_id:"session",state};
  ctx.sync(session);
  const changed = {...spec,material:"ABS"};
  ctx.sync({...session,state:{...state,current_experiment_spec:changed}});
  assert.deepEqual(thread.empty,{});
  ctx.sync({...session,state:{...state,current_experiment_spec:null}});
  assert.deepEqual(thread.empty,{});
  ctx.window.AX4LABReplay={};
  ctx.sync(session);
  assert.deepEqual(thread.empty,{});
  assert.doesNotMatch(chat,/conversation-design|showDesign\(/);
  assert.deepEqual(thread.history,[]);
  assert.equal(thread.draft,"keep");
});

test("SPC rejects other records, labels a reference by its ID, and does not mark printing complete", () => {
  const ctx = vm.createContext({window:{LiveConversation:{currentDesign}},
    specimenDesignPreviewRecord:()=>null,latestDesignAgentReport:()=>null,latestDesignReport:()=>null,
    specimenCurrentPrintProgressStatus:()=>"done",specimenCurrentAutoejectionProgressStatus:()=>"done",
    escapeHtml:String,renderRuntimeValue:String,compactText:String,designCaptureImageUrl:String});
  for (const name of ["specimenActiveDesign","renderSpecimenNowPrintingBody","specimenAgenticProgressSteps",
    "specimenProgressActionLabel"]) load(ctx,runtime,name);
  const activeDesign = ctx.specimenActiveDesign(state,[msg],spec);
  assert.ok(activeDesign);
  for (const record of [{run_id:"old"},{specimen_id:"old"},{candidate_id:"other"}])
    assert.equal(ctx.specimenActiveDesign(state,[msg],spec,record),null);
  const input={spec,activeDesign,thread:{},gcodeValidation:{},spcReadiness:{},printReadiness:{},
    progressPanel:{job_name:"old_job"},printerStatus:{}};
  const body = ctx.renderSpecimenNowPrintingBody(input,{});
  assert.ok(body.includes(image) && body.includes(sid));
  assert.doesNotMatch(body,/old_job/);
  const steps = ctx.specimenAgenticProgressSteps(input);
  assert.equal(steps[0].label,"Reference STL");
  assert.equal(steps[0].status,"done");
  for (const step of steps.slice(1)) assert.equal(ctx.specimenProgressActionLabel(step.status),"N/A");
  const staged = {...spec, geometry_role:"reference_only", specimen_size_mm:[50,50,50], preview_image_url:undefined};
  const reference = ctx.specimenActiveDesign({...state,current_experiment_spec:staged}, [], staged);
  assert.equal(reference.image, "");
  assert.equal(reference.stl, "");
  const supplied = {...input, activeDesign:reference, spec:staged};
  const summary = ctx.renderSpecimenNowPrintingBody(supplied,{});
  assert.match(summary,/50 × 50 × 50 mm/);
  assert.doesNotMatch(summary,/old_job|<img|STL/);
  assert.equal(ctx.specimenAgenticProgressSteps(supplied)[0].label,"Reviewed dimensions");
  ctx.window.AX4LABReplay = {};
  assert.equal(ctx.specimenActiveDesign(state,[msg],spec),null);
});
