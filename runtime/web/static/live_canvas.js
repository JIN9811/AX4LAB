/* The only writable resource here is the versioned display profile. */
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const {shell, headingIcon, arrange, escape: esc} = window.AX4LABLiveCards;
  const icons = {
    plus:"M12 5v14M5 12h14", close:"M6 6l12 12M6 18 18 6",
    history:"M3 11a9 9 0 1 1 2 7M3 4v7h6M12 7v5l3 2",
    undo:"M9 5 3 11l6 6M4 11h10a6 6 0 0 1 6 6v2",
    redo:"M15 5l6 6-6 6m5-6H10a6 6 0 0 0-6 6v2",
    check:"m4 12 5 5L20 6", save:"M5 3h12l4 4v14H3V3h2m2 18v-8h10v8M8 3v5h7V3",
    eye:"M2 12Q12-3 22 12 12 27 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
    hide:"M3 3l18 18M9 5q7-1 13 7l-3 4M6 7l-4 5q6 9 15 6M10 10a3 3 0 0 0 4 4",
    reset:"M4 10a8 8 0 1 1 1 7M4 4v6h6",
    desktop:"M3 4h18v13H3zM12 17v4M8 21h8",mobile:"M6 2h12v20H6zM11 18h2",
    up:"M12 20V4m-6 6 6-6 6 6",down:"M12 4v16m-6-6 6 6 6-6",
    external:"M9 4H4v16h16v-5M13 3h8v8M21 3 10 14",
    lock:"M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3",
    grip:"M9 5v1m6-1v1m-6 5v1m6-1v1m-6 5v1m6-1v1",
    chart:"M3 3v17h18M6 14l4-5 4 3 6-8", metric:"M4 20v-6h3v6zm7 0V5h3v15zm7 0V9h3v11z",
    evidence:"M5 3h10l4 4v14H5zM9 11h6m-6 5h6", table:"M3 4h18v16H3zM3 9h18M3 14h18M10 9v11",
    graph:"M9 3h6v5H9zM2 16h6v5H2zm14 0h6v5h-6zM5 16v-4h14v4M12 8v4",
    image:"M3 4h18v16H3zM4 17l5-5 3 3 4-5 5 6M8 8h1",
    timeline:"M5 4v16M9 6h11M9 12h9M9 18h6", stream:"M3 6h12v12H3zM15 10l6-4v12l-6-4",
    scene3d:"m12 2 9 5v10l-9 5-9-5V7zm-9 5 9 5 9-5M12 12v10",
    decision:"m12 2 8 4v6q0 6-8 10-8-4-8-10V6zM8 12l3 3 5-6",
    form:"M4 6h6m4 0h6M4 17h9m4 0h3M10 3v6m7 5v6"
  };
  const svg = key => `<svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="${key==='grip'?3:1.7}" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[key]||icons.evidence}"/></svg>`;
  document.querySelectorAll("[data-icon]").forEach(el=>el.insertAdjacentHTML("afterbegin",svg(el.dataset.icon)));
  const agents = {orchestrator:"Orchestrator", design:"Design", specimen:"Specimen Making",
    vision:"Vision", manipulation:"Manipulation", equipment:"Lab Equipment", analysis:"Analysis",
    knowledge:"Knowledge", bo:"Bayesian Optimization", guardian:"Guardian"};
  let data, profile, owner, selected, pages, original, preview = false, busy = false;
  const review = new URLSearchParams(location.hash.slice(1)).get("review");
  if (review !== null) {
    preview = true;
    document.body.classList.add("route-preview","preview");
    $("route-title").hidden=false;
    $("route-title").textContent="ORC review";
  }
  const back = [], forward = [];
  let conflict = "";
  const media = matchMedia("(max-width: 900px)");
  const rows = () => pages[owner] || [];
  const list = () => arrange(data.catalog[owner],rows()).map(card=>({
    ...card, label:"", density:"normal", hidden:false, ...rows().find(r=>r.id===card.id)
  }));
  const editable = () => list().filter(c=>!c.fixed);
  const current = () => list().find(c=>c.id===selected);
  const draft = () => ({revision:data.revision, name:profile, pages});
  const dirty = () => JSON.stringify(draft()) !== original;
  const option = (text,value=text) => new Option(text,value);
  const pressed = (id, on) => $(id).setAttribute("aria-pressed", String(on));
  function status(text, tone="") {
    if(conflict && !busy) {text=conflict; tone="error";}
    $("message").textContent=text;
    $("message").dataset.tone=tone;
  }
  function panel(name) {
    document.body.dataset.pane=name;
    document.querySelectorAll(".switcher button").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.pane===name)));
  }
  function toolbar() {
    $("undo").disabled=preview||!back.length;
    $("redo").disabled=preview||!forward.length;
    $("revision").textContent=data.review ? profile+" · Layout rev "+data.revision :
      "Rev "+data.revision+(dirty()?" · Unsaved":profile===data.active?" · Active":" · Inactive");
    for(const id of ["new","history","profile"]) $(id).disabled=preview;
    $("save").disabled=busy || preview || !!conflict || (!dirty() && profile===data.active);
    $("save").title="Save and use for the next run";
    $("validate").disabled=busy;
    $("reload").hidden=!conflict;
  }
  function start(name, initial) {
    profile=name;
    pages=structuredClone(initial);
    back.length=forward.length=0;
    original=JSON.stringify({...draft(),pages:data.profiles[name]});
    const names=Array.from(new Set([...Object.keys(data.profiles),name]));
    $("profile").replaceChildren(...names.map(n=>option(n)));
    $("profile").value=name;
    switchAgent(owner);
  }
  function switchAgent(id, index) {
    owner=id;
    if(data.review){
      const stages=data.review.stages;
      const stageIndex=index ?? stages.findIndex(s=>s.owner===id);
      const bar=$("route-stages");
      bar.hidden=false;
      bar.replaceChildren(...stages.map(({stage,owner},i)=>{
        const button=document.createElement("button");
        button.dataset.reviewIndex=String(i);
        button.textContent=(i+1)+" · "+(agents[owner]||owner);
        button.title=stage;
        button.setAttribute("aria-pressed",String(stageIndex===i));
        button.onclick=()=>switchAgent(owner,i);
        return button;
      }));
      bar.children[stageIndex]?.scrollIntoView({block:"nearest",inline:"nearest"});
      if(index != null)bar.children[index]?.focus({preventScroll:true});
    }
    $("agent").value=owner;
    const icon=owner==="orchestrator"?"orchestrator":owner+"_agent";
    $("agent-icon").src="/static/live_gui_icons/"+(agents[owner]?icon:"artifact")+".svg";
    $("search").value="";
    selected=(editable().find(c=>!c.hidden)||list()[0]).id;
    $("canvas-grid").parentElement.scrollTop=0;
    render();
  }
  function change(updated) {
    if(preview)return;
    back.push({pages,owner,selected});
    if(back.length>60)back.shift();
    forward.length=0;
    pages={...pages};
    if(updated) pages[owner]=updated.map(({id,label,span,hidden,density})=>({id,label,span,hidden,density}));
    else delete pages[owner];
    status("Unsaved changes");
    render();
  }
  function modify(delta) {
    if(!current()?.fixed)change(editable().map(card=>card.id===selected?{...card,...delta}:card));
  }
  function restore(from,to) {
    if(!from.length || preview)return;
    to.push({pages,owner,selected});
    const snapshot=from.pop();
    pages=snapshot.pages;
    switchAgent(snapshot.owner);
    selected=snapshot.selected;
    render();
    status(dirty()?"Unsaved changes":"No pending edits");
  }
  function move(target) {
    const items=editable();
    const index=items.findIndex(c=>c.id===selected);
    if(index<0 || target<0 || target>=items.length || target===index)return;
    items.splice(target,0,items.splice(index,1)[0]);
    change(items);
  }

  function library(){
    const query=$("search").value.toLowerCase().trim();
    const all=list(), matches=all.filter(c=>[c.title,c.label,c.kind,c.id].join(" ").toLowerCase().includes(query));
    $("count").textContent=all.filter(c=>!c.hidden).length+" / "+all.length;
    $("list").innerHTML=matches.map(c=>`
      <div class="entry" data-id="${esc(c.id)}" data-hidden="${c.hidden}">
        <button class="pick" aria-pressed="${selected===c.id}" draggable="${!c.fixed}">
          ${svg(c.kind)}<span>${esc(c.label||c.title)}</span>
        </button>
        ${c.fixed?`<span title="Fixed by the module">${svg("lock")}</span>`:
          `<button class="visibility" aria-label="${c.hidden?"Show":"Hide"} ${esc(c.title)}">${svg(c.hidden?"hide":"eye")}</button>`}
      </div>`).join("")||'<p class="empty">No matching cards</p>';
    $("reset").disabled=!pages[owner];
  }
  function inspector(){
    const card=current(), visible=editable(), index=visible.findIndex(c=>c.id===selected);
    $("selection").textContent=card.title;
    $("kind").textContent=card.kind;
    $("key").textContent=owner+"."+card.id;
    $("properties").disabled=card.fixed;
    $("locked").hidden=!card.fixed;
    $("label").placeholder=card.title;
    $("label").value=card.label;
    $("width").replaceChildren(...Array.from({length:card.max_span-card.min_span+1},(_,i)=>{
      const n=card.min_span+i;
      return option(n+" / 12",n);
    }));
    $("width").value=card.span;
    $("density").value=card.density;
    $("earlier").disabled=index<=0;
    $("later").disabled=index<0||index>=visible.length-1;
    $("hide").innerHTML=svg(card.hidden?"eye":"hide")+(card.hidden?"Show card":"Hide card");
    $("hide").disabled=card.fixed;
    const facts=[["Source",card.inputs.join(", ")||"Agent report"],["Refresh",card.subscriptions.join(", ")||"Report update"],
      ["Visibility",card.when?card.when.fact+" = "+String(card.when.equals):"When rendered"],
      ["Replay","Recorded only"]];
    if(card.actions.length)facts.push(["Shortcuts",card.actions.join(", ")]);
    $("contract").innerHTML=facts.map(([k,v])=>`<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join("");
  }
  // A schematic of each renderer family, not a chart of invented experiment data.
  function schematic(c){
    const forms={
      chart:'<path d="M4 5v53h148M10 46l28-18 22 8 32-26 23 13 32-17"/><path opacity=".35" d="M5 22h147M5 40h147"/>',
      table:'<path d="M5 8h144v48H5zM5 21h144M5 33h144M5 45h144M49 8v48M100 8v48"/>',
      graph:'<path d="M6 23h30v18H6zM62 6h33v18H62zM62 40h33v18H62zM122 23h28v18h-28zM36 32h13V15h13M49 32v17h13M95 15h14v34H95m14-17h13"/>',
      metric:'<path d="M5 10h43v44H5zM56 10h43v44H56zM107 10h43v44h-43zM15 22h16M66 22h16M117 22h16"/><path stroke-width="5" d="M16 39h21M67 39h21M118 39h21"/>',
      timeline:'<path d="M5 32h145M19 23v18M58 23v18M97 23v18M136 23v18"/>',
      evidence:'<path d="M4 9h48m12 0h82M4 24h30m30 0h65M4 39h42m18 0h83M4 54h34m26 0h60"/>',
      image:'<path d="M23 6h110v52H23zM23 51l29-23 24 19 25-30 32 32"/><circle cx="74" cy="21" r="6"/>'
    };
    return `<div class="sample" aria-hidden="true">${forms[c.kind]?
      `<svg viewBox="0 0 156 64" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" stroke-linecap="round">${forms[c.kind]}</svg>`:svg(c.kind)}</div>`;
  }
  function reviewEvidence(r) {
    const panel=$("review-info");
    panel.hidden=false;
    const reasons={installed_graph:"Installed graph differs",operation_unbound:"Operation not bound",science:"Measurement review required"};
    const stages=r.stages.filter(s=>s.owner===owner).map(s=>s.stage);
    const line=(label,items)=>'<div><b>'+esc(label)+'</b> '+esc(items.join(' · ')||'Unavailable')+'</div>';
    panel.innerHTML='<a href="/live#live-route-planning">Return to ORC</a>'+
      line('Proposal '+r.revision, r.holds?(r.hold_codes||[]).map(h=>reasons[h]||h):['No holds · Not approved'])+
      line('Requested', (r.metrics||[]).map(m=>m.metric+' ('+m.unit+')'))+
      line('Recorded · Cycle '+(r.cycle??'—'), (r.metrics||[]).map(m=>m.metric+': '+
        (Number.isFinite(r.recorded?.[m.metric])?r.recorded[m.metric]+' '+m.unit:'Unavailable')))+
      line('Proposed operation', (r.operations||[]).filter(op=>stages.includes(op.stage)).map(op=>op.operation))+
      line('Stage capabilities', (r.bindings||[]).filter(b=>stages.includes(b.stage))
        .map(b=>b.stage+' / '+b.operation+': '+b.status))+
      line('Setup · requested → observed', (r.setup||[]).map(s=>s.field+': '+JSON.stringify(s.requested)+
        ' → '+(s.observed==null?'Unavailable':JSON.stringify(s.observed))+' '+s.units+' · '+s.status));
  }
  function grid(){
    if(data.review) reviewEvidence(data.review);
    $("canvas-grid").innerHTML=list().filter(c=>!c.hidden).map(c=>{
      const attributes=preview?"":`tabindex="0" role="button" aria-pressed="${selected===c.id}" draggable="${!c.fixed}"`;
      return shell({id:c.id,span:c.span,density:c.density,title:c.label||c.title,attributes,
        headingHtml:headingIcon(c.id)+esc(c.label||c.title),
        eyebrowHtml:`<span class="ar-report-card-eyebrow">${esc(c.kind)}</span>`,
        actionHtml:preview?"":`<span class="grip">${c.span}/12 ${svg(c.fixed?"lock":"grip")}</span>`,
        body:data.review?'<div class="sample">Layout only</div>':schematic(c)+(preview||c.fixed?"":'<span class="resize" title="Drag to resize"></span>')});
    }).join("")||'<p class="empty">Show a card from the library.</p>';
  }
  function render(){
    toolbar();
    library();
    grid();
    inspector();
  }
  function select(id) {
    selected=id;
    for(const el of document.querySelectorAll("#canvas-grid [data-canvas-id]")){
      el.setAttribute("aria-pressed",String(el.dataset.canvasId===id));
    }
    library();
    inspector();
    if(media.matches)panel("inspector");
  }

  $("list").onclick=event=>{
    const target=event.target.closest("[data-id]");
    if(!target)return;
    selected=target.dataset.id;
    if(event.target.closest(".visibility"))modify({hidden:!current().hidden});
    else {
      select(selected);
      Array.from($("canvas-grid").children).find(c=>c.dataset.canvasId===selected)?.scrollIntoView({block:"nearest"});
    }
  };
  $("canvas-grid").onclick=event=>{
    const target=event.target.closest("[data-canvas-id]");
    if(target&&!preview)select(target.dataset.canvasId);
  };
  $("canvas-grid").onkeydown=event=>{
    if(preview)return;
    if(["Enter"," "].includes(event.key)){event.preventDefault();event.target.click();}
    const card=event.target.closest("[data-canvas-id]");
    if(!card || !["ArrowLeft","ArrowRight"].includes(event.key))return;
    const cards=[...$("canvas-grid").querySelectorAll("[data-canvas-id]")];
    const delta=event.key==="ArrowLeft"?-1:1;
    event.preventDefault();
    selected=card.dataset.canvasId;
    if(event.shiftKey) {
      const item=current();
      const span=Math.max(item.min_span,Math.min(item.max_span,item.span+delta));
      if(span!==item.span)modify({span});
    } else if(event.altKey) {
      move(editable().findIndex(c=>c.id===selected)+delta);
    } else {
      selected=cards[cards.indexOf(card)+delta]?.dataset.canvasId || selected;
    }
    select(selected);
    $("canvas-grid").querySelector('[aria-pressed="true"]')?.focus();
  };

  function dropCard(event){
    const el=event.target.closest("[data-canvas-id]");
    if(!el || preview)return;
    const target=editable().findIndex(c=>c.id===el.dataset.canvasId);
    if(target<0)return;
    event.preventDefault();
    if(event.type==="dragover"){
      el.classList.add("drop");
      return;
    }
    el.classList.remove("drop");
    const id=event.dataTransfer.getData("application/x-live-card");
    if(!editable().some(c=>c.id===id))return;
    selected=id;
    move(target);
    if(current().hidden)modify({hidden:false});
  }
  document.ondragstart=event=>{
    const card=event.target.closest("[data-canvas-id],[data-id]");
    if(!card||preview)return;
    const id=card.dataset.canvasId||card.dataset.id;
    event.dataTransfer.setData("application/x-live-card",id);
    event.dataTransfer.effectAllowed="move";
  };
  $("canvas-grid").ondragover=dropCard;
  $("canvas-grid").ondrop=dropCard;
  $("canvas-grid").ondragleave=e=>e.target.closest(".drop")?.classList.remove("drop");
  $("canvas-grid").onpointerdown=event=>{
    if(!event.target.matches(".resize")||event.button!==0)return;
    event.preventDefault();
    const handle=event.target, node=handle.closest("[data-canvas-id]");
    selected=node.dataset.canvasId;
    const card=current(), origin=event.clientX;
    const canvas=$("canvas-grid");
    const step=(canvas.clientWidth+parseFloat(getComputedStyle(canvas).columnGap))/12;
    node.draggable=false;
    inspector();
    handle.setPointerCapture(event.pointerId);
    let span=card.span;
    handle.onpointermove=e=>{
      span=Math.min(card.max_span, Math.max(card.min_span,card.span+Math.round((e.clientX-origin)/step)));
      node.style.setProperty("--canvas-width",span);
      $("width").value=span;
      node.querySelector(".grip").firstChild.textContent=span+"/12 ";
    };
    handle.onpointerup=()=>span!==card.span?modify({span}):render();
    handle.onpointercancel=render;
  };
  $("agent").onchange=e=>switchAgent(e.target.value);
  $("search").oninput=library;
  $("width").onchange=e=>modify({span:Number(e.target.value)});
  $("density").onchange=e=>modify({density:e.target.value});
  $("label").onchange=e=>modify({label:e.target.value.trim()});
  $("label").onkeydown=e=>{if(e.key==="Enter")e.target.blur();};
  $("hide").onclick=()=>modify({hidden:!current().hidden});
  $("earlier").onclick=()=>move(editable().findIndex(c=>c.id===selected)-1);
  $("later").onclick=()=>move(editable().findIndex(c=>c.id===selected)+1);
  $("reset").onclick=()=>change(null);
  $("undo").onclick=()=>restore(back,forward);
  $("redo").onclick=()=>restore(forward,back);
  document.querySelectorAll(".switcher button").forEach(b=>b.onclick=()=>panel(b.dataset.pane));
  for(const id of ["mobile","desktop"])$(id).onclick=()=>{
    $("canvas-grid").classList.toggle("narrow",id==="mobile");
    pressed("mobile",id==="mobile");
    pressed("desktop",id==="desktop");
  };
  new ResizeObserver(([entry])=>{
    const width=Math.round(entry.contentRect.width);
    const columns=$("canvas-grid").classList.contains("narrow")?1:getComputedStyle($("canvas-grid")).gridTemplateColumns.split(" ").length;
    $("dimensions").textContent=width+" px · "+(columns===1 || (preview && width<=460)?"1 column":columns+" columns");
  }).observe($("canvas-grid"));
  $("preview").onclick=()=>{
    if(review!==null)return;
    preview=!preview;
    document.body.classList.toggle("preview",preview);
    pressed("preview",preview);
    panel("canvas");
    render();
    status(preview?"Layout preview · No live data":dirty()?"Unsaved changes":"Layout editor");
  };
  function discard(){
    return !dirty()||confirm("Discard unsaved changes?");
  }
  $("profile").onchange=e=>{
    const next=e.target.value;
    if(!discard()){$("profile").value=profile;return;}
    start(next,data.profiles[next]);
    status(next===data.active?"Active profile":"Save to activate for the next run");
  };
  $("history").onclick=()=>{
    $("version-list").innerHTML=data.history.map((row,i)=>`
      <div class="version"><span>${esc(row.name)} · Rev ${row.revision}</span><button data-version="${i}">Restore draft</button></div>
    `).join("")||'<p class="empty">No previous revisions</p>';
    $("versions").showModal();
  };
  $("version-list").onclick=e=>{
    const row=data.history[e.target.dataset.version];
    if(!row||!discard())return;
    $("versions").close();
    start(row.name,row.pages);
    status("Restored draft · Save to apply");
  };
  $("new").onclick=()=>{$("name").value="";$("copy").showModal();};
  $("name").oninput=e=>e.target.setCustomValidity("");
  $("copy").querySelector("form").onsubmit=event=>{
    event.preventDefault();
    const name=$("name").value.trim();
    if(!name || Object.hasOwn(data.profiles,name)){
      $("name").setCustomValidity("Choose a new profile name.");
      $("name").reportValidity();
      return;
    }
    $("copy").close();
    start(name,pages);
    status("New draft · Save to activate");
  };
  document.querySelectorAll("[data-close]").forEach(b=>b.onclick=()=>b.closest("dialog").close());

  async function request(method){
    if(review!==null && method!=="GET")return;
    if(busy || ((preview || conflict) && method==="PUT"))return;
    busy=true;
    const saving=method==="PUT", loading=method==="GET";
    const frozen=document.querySelectorAll("main,.bar,.switcher");
    frozen.forEach(el=>el.inert=true);
    status(loading?"Loading cards…":saving?"Saving…":"Validating…");
    try {
      if(review!==null && !/^[a-f0-9]{64}$/.test(review))throw new Error("Recheck the plan in ORC.");
      const url=review!==null ? "/api/planning/route-design/live-canvas/"+review :
        "/api/live-canvas"+(method==="POST"?"/validate":"");
      const response=await fetch(url,{
        method,cache:"no-store",
        ...(loading?{}:{headers:{"Content-Type":"application/json"},body:JSON.stringify(draft())})
      });
      const payload=await response.json();
      if(!response.ok){
        const detail=typeof payload.detail==="string"?payload.detail:"Layout unavailable";
        if(response.status===409&&review===null)conflict=detail;
        throw new Error(detail);
      }
      if(loading || saving) {
        if(review!==null&&!payload.review?.stages?.length)throw new Error("Recheck the plan in ORC.");
        conflict="";
        data=payload;
        const ids=Object.keys(data.catalog);
        if(!ids.length)throw new Error("No installed cards");
        $("agent").replaceChildren(...ids.map(id=>option(agents[id]||id,id)));
        owner=ids.includes(owner)?owner:ids[0];
        const previous=selected;
        start(data.active,data.profiles[data.active]);
        if(saving&&list().some(c=>c.id===previous)){selected=previous;render();}
      }
      if(data.review) {
        const r=data.review;
        $("route-title").textContent="ORC · Rev "+r.revision;
        $("revision").textContent=profile+" · Layout rev "+data.revision;
        status("Review only · "+(r.installed_match?"Installed match":"Proposed route")+
          (r.holds?" · "+r.holds+(r.holds===1?" hold":" holds"):"")+" · No execution",r.holds?"":"ok");
      } else status(loading?"Layout editor":saving?"Saved for next run":"Layout valid","ok");
    }catch(error){
      status(error.message||"Layout unavailable","error");
      $("reload").hidden=false;
    }finally{
      busy=false;
      if(data){
        frozen.forEach(el=>el.inert=false);
        $("save").disabled=preview||!!conflict||(!dirty()&&profile===data.active);
        if(conflict)status(conflict,"error");
        $("validate").disabled=false;
      }
    }
  }
  $("reload").onclick=()=>{if(!data||discard())request("GET");};
  $("validate").onclick=()=>request("POST");
  $("save").onclick=()=>request("PUT");
  window.addEventListener("beforeunload",event=>{
    if(data&&dirty()){event.preventDefault();event.returnValue="";}
  });
  document.addEventListener("keydown",event=>{
    if((event.ctrlKey||event.metaKey)&&!busy&&data&&!document.querySelector("dialog[open]")&&
        !event.target.matches("input,textarea")&&event.key.toLowerCase()==="z"){
      event.preventDefault();
      $(event.shiftKey?"redo":"undo").click();
    }
  });
  panel("canvas");
  request("GET");
})();
