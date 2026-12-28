"use strict";
const $ = id => document.getElementById(id);
const names = JSON.parse($("book-list").textContent);
const lessons = [...$("lessons").children], views = [...$("views").children];
const station = $("detail"), frame = $("lab"), divider = $("divider");
const titles = ["Build the agent harness", "Audit a delegation", "Who releases a design?",
  "From an ORC request to a Gyroid", "Trace a workcell transfer", "From instrument bytes to a score",
  "Close the optimization loop", "Remember a result and recover a run", "Review the campaign",
  "Set up a lab", "Run a virtual campaign", "Reproduce a report"];
const hints = [
  "Run Setup in the notebook. Inspect the two roles and their tools, then compare the mass and transfer questions.",
  "Rebuild two recorded routes. Change a receipt in a copy and look for the first broken link.",
  "Run the Design owner with controlled replies. Follow an acceptance, a return and an invalid candidate ID.",
  "Change the budget, sample the design space and render your first Gyroid. Start here for the experiment cycle.",
  "Choose a printer, compare two camera frames and follow the transfer graph. Then remove one binding in a copy.",
  "Read the balance and decode the compression CSV. Compare both peak loads and double the mass.",
  "Compile a SEA objective. Change the acquisition rule and compare equal trial budgets.",
  "Retrieve the best trial. Interrupt a review, alter a CSV copy and restore the checkpoint.",
  "Read your campaign over MCP and search the guide. Compare the two evidence sources.",
  "Inspect the lab profile and installed Design providers. Compare the two loading axes.",
  "Run LHS and BO. Follow each virtual transfer, measurement and score into a report.",
  "Check a reproduction ZIP. Hold the force curve fixed and change only specimen mass."
];
const sourceNames = JSON.parse($("source-list").textContent);
const entryPoints = ["project_request","observe","_harness_decision","virtual_test_schedule","route",
                     "weigh_fixture","evaluate_objective","recovery_plan","compile_profiles",
                     "read_profile","run_study","read_study"];
const states = names.map((_,i)=>({data:{}, view:1, selected:0, previous:null, source:entryPoints[i]}));
let current=0, state=states[0];
const scene = "http://127.0.0.1:8795";
function add(tag,text,cls,parent=station){
  const n=document.createElement(tag);
  if(text!=null)n.textContent=text;
  if(cls)n.className=cls;
  parent.append(n);
  return n;
}
function fields(pairs){
  const table=add("table");
  for(const [key,value] of pairs){
    const row=add("tr",null,"",table);
    add("td",key,"",row);
    add("td",value??"Unknown","",row);
  }
}
function select(view){state.view=view;paint();station.scrollTop=0;}
function source(name){
  const b=add("button","Source · "+name+" ↗","link");
  b.onclick=()=>{state.source=name;select(3);};
}
function classroom(data){
  // Keep the offline inspector tied to this notebook's receipts, even without a 3D service.
  const active=current>=9, metrics=$("metrics");
  $("readings").hidden=active;
  $("scene-note").hidden=active;
  $("fallback-title").textContent=active?titles[current]:"Virtual Lab";
  $("pose").textContent=active?"Notebook results":"Reference layout · pose unknown";
  metrics.hidden=!active;
  if(!active)return;
  metrics.replaceChildren();
  const steps=data.study||[];
  if(!steps.length){
    add("span","Run the notebook to see results here.","",metrics);
    return;
  }
  const values=Object.assign({},...steps.map(step=>step.values));
  const stat=(name,value)=>{
    if(value==null)return;
    add("b",value,"",add("div",name,"",metrics));
  };
  if(current===9){
    stat("CPU threads",values.cpu_threads);
    stat("GPUs",values.gpus?.length);
    stat("Graph bindings",values.Bindings);
    $("identity").textContent=values.Lab??"Lab settings";
  }else if(current===10){
    stat("Trials",values.Trials??data.cycle);
    stat("Last SEA (J/g)",values["SEA (J/g)"]?.toFixed(4));
    stat("Virtual minutes",values["Elapsed (min)"]);
  }else{
    stat("Trials",values.Included);
    stat("Outputs matched",values.Outputs==null?values.Matches:values.Matches+" / "+values.Outputs);
    if(values.Eligible>0)stat("SEA change",((1/values.Factor-1)*100).toFixed(2)+"%");
    $("identity").textContent=data.run;
  }
}
function equipment(){
  const data=state.data, notes={};
  for(const item of data.evidence||[]){
    if(data.mode!=="Manual read" && !data.calls?.some(c=>c.call_id===item.call_id &&
        c.tool===item.tool && c.owner===item.owner && c.status==="completed"))continue;
    const x=item.data;
    if(item.owner==="analysis"){
      if(x.mass_g!=null)notes.scale=[x.mass_g+" g"];
      if(x.peak_force_N!=null)notes.utm=[x.peak_force_N+" N"];
    }
    if(item.owner==="manipulation" && ["left","right"].includes(x.side))notes[x.side+"_arm"]=[x.clearance];
  }
  for(const {values:v} of data.study||[]){
    const mass=v["Net (g)"]??v.mass_g, load=v["Window peak (N)"]??v["Full peak (N)"]??v.peak_force_N;
    if(mass!=null)notes.scale=[mass+" g"];
    if(load!=null)notes.utm=[Number(load.toFixed(4))+" N"];
    if(["printer_left","printer_right"].includes(v.Source)){
      notes[v.Source]=["Selected · rehearsal"];
      notes[v.Source.slice(8)+"_arm"]=["Route · rehearsal"];
    }
  }
  $("scale").textContent=notes.scale?.[0]??"—";
  $("utm").textContent=notes.utm?.[0]??"—";
  $("arm").textContent=notes.left_arm?"Left":notes.right_arm?"Right":"Unknown";
  if(frame.src)frame.contentWindow.postMessage({type:"ax4lab.lab.hud",scope:"recorded",notes},scene);
}
function receipt(item){
  select(2);
  const match=[...station.querySelectorAll("h3")].find(n=>n.dataset.call===item.call_id);
  if(match)station.scrollTop=match.getBoundingClientRect().top-station.getBoundingClientRect().top-10;
}
function branch(b){
  add("h2",b.name+" · "+b.status);
  add("p",b.nodes.join(" → "));
  fields([["Scheduler",b.events.join(" → ")],["Task ID",b.task_id],["Input revision",b.scope.input_revision],
          ["Proposals",b.proposals.map(p=>p.proposal).join(" → ")],["Specimen handoff",b.handoff?"Yes":"No"]]);
  source("Checkpoint");
}
function row(title,subtitle,index){
  const b=add("button",null,"row");
  add("span",title,"",b);add("small",subtitle,"",b);
  b.setAttribute("aria-pressed",String(state.selected===index));
  b.onclick=()=>{state.selected=index;paint();};
}
function paint(){
  const d=state.data;
  const calls=d.calls||[], evidence=d.evidence||[], tasks=d.tasks||[], roles=Object.keys(d.profiles||{});
  const branches=d.branches||[];
  const i=state.selected;
  views.forEach((v,n)=>v.setAttribute("aria-pressed",String(state.view===n)));
  views[0].textContent=current>=3?"Question":"Chat";
  views[1].textContent=current>=3?"Steps":"Harness";
  $("origin").textContent=d.origin || (current===11?"Package review":current===9?"Room settings":current>=3?"Synthetic campaign":current===2?"Isolated design":"Teaching snapshot");
  $("mode").textContent=d.mode || "Ready";
  $("status").textContent=d.status==="running"?"In progress":d.status==="interrupted"?"Interrupted":d.turn_id?"Turn "+d.turn_id.slice(0,8):"";
  $("identity").textContent=d.cycle?"Cycle "+d.cycle+"  /  "+(d.sample??"Unknown specimen"):"Virtual Lab";
  classroom(d);
  equipment();
  station.replaceChildren();
  if(state.view===3){
    const menu=add("select");
    menu.setAttribute("aria-label","Installed source");
    for(const n of sourceNames)menu.add(new Option(n,n));
    menu.value=state.source;
    menu.onchange=()=>{state.source=menu.value;paint();};
    const line=add("p"), code=add("pre","Loading source…");
    fetch("/workshop/source?name="+encodeURIComponent(menu.value)).then(r=>r.json()).then(item=>{
      line.textContent=item.file+" · line "+item.line;code.textContent=item.code;
    }).catch(()=>{code.textContent="Source unavailable. Check this Jupyter session.";});
    return;
  }
  if(!d.revision){
    add("h2",titles[current]);
    add("p",hints[current]);
    add("small","Shift + Enter  ·  Run one cell and select the next");
    add("h3","Start with the installed code");
    source(state.source);return;
  }
  if(d.note)add("p",d.note,d.mode==="Edited copy"?"warn":"");
  if(d.study){
    if(state.view===0){
      add("h2",d.question);add("p",hints[current]);
      add("small","Follow each calculation in Steps. Evidence collects the outputs from this notebook.");
      return;
    }
    if(!d.study.length){add("p",hints[current]);return;}
    const show=step=>{
      add("h3",step.title);
      fields(Object.entries(step.values).map(([key,value])=>
        [key,typeof value==="object" && value!==null?JSON.stringify(value):value]));
      source(step.function);
    };
    if(state.view===2){d.study.forEach(show);return;}
    const step=d.study[i]||d.study.at(-1);
    const chooser=add("select");
    chooser.setAttribute("aria-label","Inspect a completed step");
    d.study.forEach((s,n)=>chooser.add(new Option((n+1)+" · "+s.title,n)));
    chooser.selectedIndex=d.study.indexOf(step);
    chooser.onchange=()=>{state.selected=chooser.selectedIndex;paint();};
    show(step);return;
  }
  if(state.view===0){
    if(d.question){add("small","Question");add("p",d.question);}
    if(d.answer){
      add("small","Answer");add("p",d.answer);
      for(const item of evidence){
        const link=add("button",item.card+" →","link");
        link.onclick=()=>receipt(item);
      }
    }
    if(d.status==="running")add("p","Waiting for the reviewer…");
    if(state.previous){
      const prev=add("details");prev.open=d.status==="running";
      add("summary","Previous answer","",prev);
      add("p",state.previous,"",prev);
    }
    if(!d.question)add("p",hints[current]);
    return;
  }
  if(branches.length){
    if(state.view===1)branches.forEach((b,n)=>row(b.name,b.status,n));
    branch(branches[i] || branches[0]);return;
  }
  if(state.view===2){
    if(!evidence.length){add("p","No tool receipts yet. Run a question in the notebook.");return;}
    for(const item of evidence){
      const linked=calls.find(c=>c.call_id===item.call_id && c.owner===item.owner && c.tool===item.tool && c.status==="completed");
      add("h3",item.card).dataset.call=item.call_id||"";
      add("code",item.call_id || "Manual request · "+item.tool);
      if(!linked && d.mode!=="Manual read")add("p","No matching completed call in this turn.","warn");
      fields(Object.entries(item.data));
    }
    source("evidence");return;
  }
  add("h2",current===2?"Design":"Orchestrator");
  if(!tasks.length && !roles.length){add("p",hints[current]);return;}
  const entries=tasks.length?tasks:roles.map(owner=>({owner}));
  entries.forEach((t,n)=>{
    const children=calls.filter(c=>c.task_id===t.task_id);
    row(t.owner,children.map(c=>c.status).join(", ") || (t.task_id?"Assigned":"Profile"),n);
  });
  const t=entries[i]||entries[0], profile=d.profiles?.[t.owner];
  if(t.task_id){add("small","Task · "+t.task_id);}
  for(const c of calls.filter(c=>c.task_id===t.task_id)){
    add("h3",c.tool);add("code",c.call_id);
    const result=evidence.find(e=>e.call_id===c.call_id && e.tool===c.tool && e.owner===c.owner);
    if(result){
      const b=add("button",result.card+" →","link");b.onclick=()=>receipt(result);
    }else if(d.status==="complete")add("p","No matching receipt.","warn");
  }
  if(profile){
    add("h3",t.owner+" · v"+profile.version);
    add("p",profile.prompt);
    add("code",profile.tool+"  ·  no arguments");
    if(profile.schema){
      const schema=add("details");
      add("summary","Input schema","",schema);
      add("pre",JSON.stringify(profile.schema,null,2),"",schema);
    }
  }
  source(tasks.length?(d.mode==="New inference"?"TurnTrace":"observe"):"project_request");
}
async function sync(){
  const index=current, target=states[index];
  try{
    const r=await fetch("/workshop/state?lesson="+(index+1),{cache:"no-store"});
    if(!r.ok)throw Error();
    const next=await r.json();
    if(next.revision!==target.data.revision){
      if(target.data.answer && next.turn_id!==target.data.turn_id)target.previous=target.data.answer;
      if(target.data.question!==next.question)target.selected=0;
      if(next.study?.length){
        target.selected=next.study.length-1;
        target.source=next.study.at(-1).function;
      }
      target.data=next;
      if(index===current)paint();
    }
  }catch{if(index===current)$("status").textContent="Reconnect Jupyter";}
  setTimeout(sync,document.hidden?3000:600);
}
// Keep the notebook and its running kernel visible while a learner follows a guide.
function openReference(event){
  const anchor=event.target.closest("a");
  if(!anchor || event.defaultPrevented || event.button!==0)return;
  const path=new URL(anchor.href,location.href).pathname;
  const guide=path.match(/\/docs\/tutorials\/harness_workshop\.(en|ko)\.md$/);
  const reference=path.endsWith("/docs/concepts/agent_harness.en.md");
  if(!guide && !reference)return;
  event.preventDefault();
  event.stopPropagation();
  window.open(guide?"/workshop/guide."+guide[1]+".html":"/doc/tree/docs/concepts/agent_harness.en.md",
              "_blank","noopener");
}
function activate(index){
  current=index;state=states[index];
  for(const [n,b] of lessons.entries())b.setAttribute("aria-pressed",String(n===index));
  lessons[index].scrollIntoView({block:"nearest",inline:"nearest"});
  for(const child of $("books").children)child.hidden=Number(child.dataset.lesson)!==index;
  if(!$("books").querySelector('[data-lesson="'+index+'"]')){
    const book=add("iframe",null,"",$("books"));book.dataset.lesson=index;book.title=titles[index];
    book.onload=()=>book.contentDocument?.addEventListener("click",openReference,true);
    book.src="/doc/workspaces/harness-"+(index+1)+"/tree/"+names[index];
  }
  paint();
}
lessons.forEach((b,n)=>b.onclick=()=>{location.hash=String(n+1);});
views.forEach((b,n)=>b.onclick=()=>select(n));
const change=()=>activate(names.some((_,i)=>location.hash==="#"+(i+1))?Number(location.hash.slice(1))-1:0);
window.addEventListener("hashchange",change);
window.addEventListener("message",ev=>{
  if(ev.origin===scene && ev.source===frame.contentWindow && ev.data?.type==="ax4lab.lab.ready"){
    $("fallback").hidden=true;equipment();
  }
});
if ($("book-list").dataset.scene === "true") {
fetch(scene+"/api/layout",{mode:"no-cors",signal:AbortSignal.timeout(3000)})
  .then(()=>{frame.src=scene+"/?hud=1";})
  .catch(()=>{$("scene-note").textContent="Offline view · values follow your notebook";});
setTimeout(()=>{$("scene-note").textContent="Notebook readings · 3D view unavailable";},18000);
} else $("scene-note").textContent="Offline view · values follow your notebook";
function resize(n){
  const split=Math.min(68,Math.max(28,n));
  document.documentElement.style.setProperty("--split",split+"%");
  divider.setAttribute("aria-valuenow",Math.round(split));
}
divider.onpointerdown=e=>{divider.setPointerCapture(e.pointerId);document.body.classList.add("drag");};
divider.onpointermove=e=>{if(divider.hasPointerCapture(e.pointerId))resize(e.clientX*100/innerWidth);};
divider.onlostpointercapture=()=>document.body.classList.remove("drag");
divider.ondblclick=()=>resize(45);
divider.onkeydown=e=>{
  if(["ArrowLeft","ArrowRight"].includes(e.key))resize(Number(divider.getAttribute("aria-valuenow"))+(e.key==="ArrowLeft"?-2:2));
};
$("swap").onclick=()=>{$("swap").textContent=document.querySelector("main").classList.toggle("book")?"Workcell":"Notebook";};
change();sync();

// The integrated page uses a named tab, so another lesson can reuse this editor.
if (window.parent !== window && document.referrer) {
  const parentOrigin = new URL(document.referrer).origin;
  window.addEventListener("message", event => {
    if(event.origin !== parentOrigin || event.source !== parent || event.data?.type !== "lesson")return;
    if(names.some((_,i)=>event.data.hash==="#"+(i+1)))location.hash=event.data.hash;
  });
  window.addEventListener("hashchange", () => {
    parent.postMessage({type:"lesson", hash:location.hash}, parentOrigin);
  });
  parent.postMessage({type:"ready"}, parentOrigin);
}
