const test=require("node:test");
const fs=require("node:fs");
const vm=require("node:vm");
const assert=require("node:assert/strict");

function mount(){
  class Block {
    constructor(tag) { this.tag=tag; this.children=[]; this.textContent=""; this.events={}; }
    append(...items){this.children.push(...items);}
    replaceChildren(...items){this.children=items;}
    addEventListener(name,listener){this.events[name]=listener;}
    showModal(){this.open=true;}
    close(){this.open=false;this.events.close();}
    text(){return this.textContent+" "+this.children.map(x=>x.text?.()||"").join(" ");}
  }
  const nodes={};
  const document={getElementById:id=>nodes[id]??=new Block(),createElement:tag=>new Block(tag)};
  const context={document,window:{AX4LABReplayFiles:{safeUrl:()=>null}},Option:class {constructor(label,value){this.label=label;this.value=value;}}};
  vm.runInNewContext(fs.readFileSync("web/static/run_outcomes.js","utf8"),context);
  const record={read_only:true,cycle:1,preview_cycle:2,cycles:[1],run_id:"trial",stages:{analysis:{status:"completed"}},
    specimen_id:"s1",design:{geometry:"gyroid"},clearance:"terminal_disposal",measurement:{
      test_no:"T-1",mode:"live",metric:"energy_density_50pct_MJ_per_m3",unit:"MJ/m3",score:.000083788,
      peak_force_limit_mm:25,peak_force_N:39.2266,full_curve_peak_force_N:3685.33907,
      energy_absorption_limit_mm:25,energy_absorption_limit_reached:true,energy_absorption_mJ:4841.425425,
      energy_absorption_50pct_mJ:10.473502,specific_energy_absorption_J_per_g:.00033451
    }};
  const ui=context.window.AX4LABOutcomes.attach(async url=>url.endsWith("?cycle=2")?
    {...record,cycle:2,measurement:null,specimen_id:"s2",design:{geometry:"gyroid",cell_size_mm:8.25}}:record);
  ui.selectRun("trial");
  return {ui,record,picker:nodes["replay-cycle"],page:nodes["replay-results-content"]};
}

test("saved outcomes separate a trial from the unscheduled design and preserve tiny units",async()=>{
  const {ui,picker,page}=mount();
  await ui.open();
  assert.deepEqual(picker.children.map(o=>o.label),["Cycle 1","Next design"]);
  assert.equal(picker.disabled,false);
  const text=page.text();
  for(const value of ["T-1","Peak through 25 mm","Full curve peak","0.000083788 MJ/m³","0.00033451 J/g","10.474 mJ","4,841.425 mJ"]) assert.ok(text.includes(value),value);
  picker.value="2";
  await picker.events.change();
  assert.match(page.text(),/s2/);
  assert.match(page.text(),/8\.25 mm/);
  assert.match(page.text(),/not scheduled/i);
  assert.doesNotMatch(page.text(),/T-1|Measurement unavailable|Disposal recorded|0\.00033451/);
});

test("a separate accepted design remains visible after the BO final report", async () => {
  const {ui,record,page}=mount();
  record.bo = {phase:"final_report",proposal:false};
  await ui.open();
  assert.match(page.text(),/Next design ready · print not scheduled/);
  assert.doesNotMatch(page.text(),/No next design/);
  record.preview_cycle = null;
  await ui.open();
  assert.match(page.text(),/No next design/);
});
