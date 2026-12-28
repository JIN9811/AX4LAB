// Start Jupyter only when a lesson opens. The two campaign studies run in this page.
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const intro = [$("question").textContent, $("instruction").textContent];
  const number = n => String(n).padStart(2, "0");
  const metric = (label, value) => '<div><small>'+label+'</small><b>'+value+'</b></div>';
  const color = r => r.warnings.length ? "#f4bb65" : "#78ddf4";
  const title = key => key==="bo" ? "BO" : key[0].toUpperCase()+key.slice(1);
  let rows, attempts;
  function lesson() {
    const audit=location.hash==="#audit";
    const main=!audit && location.hash!=="#selection";
    $("harness").hidden=$("kit-help").hidden=!main;
    $("studies").hidden=$("study-help").hidden=main;
    $("file-label").textContent=main?"Offline kit":"Notebook";
    for(const link of document.querySelectorAll("nav a")){
      if(link.hash===(main?"#harness":location.hash))link.setAttribute("aria-current","page");
      else link.removeAttribute("aria-current");
    }
    window.scrollTo(0,0);
    if(main){
      $("download").href="/static/tutorials/AX4LAB-Harness.zip";
      return;
    }
    $("selection").hidden=audit || !rows;
    $("audit").hidden=!audit || !rows;
    $("question").textContent=audit ? "Did every step succeed?" : intro[0];
    $("instruction").textContent=audit ? "Choose an agent to inspect its attempts. Compare the number of failures with the fraction of attempts that failed." : intro[1];
    $("download").href="/static/tutorials/"+(audit?"02_Harness_audit":"01_Gyroid_selection")+".ipynb";
    $("switch").href=audit ? "#selection" : "#audit";
    $("switch").textContent=audit ? "← Specimen selection" : "Next   Harness audit →";
    if (!audit && rows) draw();
  }
  function choose(n) {
    $("cycle").value = n;
    draw();
  }
  function draw() {
    const cycle=Number($("cycle").value);
    const budget=Number($("mass").value);
    const picked=rows[cycle-1];
    const eligible=rows.filter(r=>r.mass_g<=budget && (!$("hold").checked || !r.warnings.length));
    eligible.sort((a,b)=>b.sea_J_per_g-a.sea_J_per_g || a.mass_g-b.mass_g || a.iteration-b.iteration);
    $("limit").textContent=budget.toFixed(1)+" g";
    $("position").textContent="Cycle "+number(cycle)+" / "+rows.length;
    $("prev").disabled=cycle===1;
    $("next").disabled=cycle===rows.length;
    $("matches").textContent=eligible.length+" of "+rows.length+" eligible";
    $("reading").innerHTML=metric("SEA",picked.sea_J_per_g.toFixed(3)+" J/g")+metric("Slicer mass",picked.mass_g.toFixed(2)+" g")+
      metric("Cell size",picked.cell_size_mm.toFixed(2)+" mm")+metric("Wall",picked.wall_thickness_mm.toFixed(3)+" mm")+
      metric("Curve",picked.warnings.length ? '<span class="amber">Review</span>' : "Clear");
    const target=document.activeElement;
    const inRanking=$("ranking").contains(target);
    $("ranking").innerHTML=eligible.slice(0,3).map(r=>
      '<button data-cycle="'+r.iteration+'" aria-pressed="'+(r===picked)+'"><b>Cycle '+number(r.iteration)+'</b><small>'+
      r.mass_g.toFixed(2)+' g</small>'+r.sea_J_per_g.toFixed(3)+' J/g</button>').join("")||
      '<p class="note">No specimen fits this budget. Increase the mass limit to include a design.</p>';
    const w=Math.max(300,$("plot").clientWidth);
    const h=Math.max(220,Math.min(330,Math.round(w*.42)));
    const x=r=>32+(r.iteration-1)*(w-50)/(rows.length-1);
    const y=r=>h-28-r.sea_J_per_g*(h-61)/7;
    let svg='<svg viewBox="0 0 '+w+' '+h+'" aria-hidden="true"><text x="4" y="15">J/g</text>';
    for(let i=0;i<=7;i++){
      const top=y({sea_J_per_g:i});
      svg+='<path stroke="#26394f" d="M25 '+top+'H'+w+'"/><text x="7" y="'+(top+4)+'">'+i+'</text>';
    }
    svg+='<polyline stroke="#618bac" stroke-width="2" fill="none" points="'+rows.map(r=>x(r)+','+y(r)).join(' ')+'"/>';
    svg+='<path stroke="#aac9de" stroke-dasharray="3 4" d="M'+x(picked)+' 24V'+(h-28)+'"/>';
    for(const r of rows) {
      svg+='<g transform="translate('+x(r)+' '+y(r)+')" fill="'+color(r)+'" text-anchor="middle">';
      if(r===picked) svg+='<circle r="10" fill="none" stroke="currentColor"/>';
      svg+='<g opacity="'+(eligible.includes(r)?1:.25)+'">'+(r.warnings.length ?
        '<path d="M0 -6L6 0 0 6 -6 0Z"/>' : '<circle r="4.8"/>')+'</g>';
      if (w>=680 || r===picked) svg+='<text y="-16">'+r.sea_J_per_g.toFixed(2)+'</text>';
      svg+='</g><text x="'+x(r)+'" text-anchor="middle" y="'+(h-6)+'">'+r.iteration+'</text>';
    }
    $("plot").innerHTML=svg+'</svg>'+rows.map(r=>'<button data-cycle="'+r.iteration+'" aria-pressed="'+(r===picked)+
      '" aria-label="Cycle '+r.iteration+', '+r.sea_J_per_g.toFixed(3)+' J/g" style="left:'+x(r)/w*100+'%"></button>').join('');
    if (target?.dataset.cycle) {
      const id=inRanking ? "ranking":"plot";
      $(id).querySelector('[data-cycle="'+cycle+'"]')?.focus({preventScroll:true});
    }
  }
  function setupAudit() {
    const total=row=>row.reduce((a,b)=>a+b,0);
    const list=Object.entries(attempts).sort((a,b)=>total(b[1])-total(a[1]));
    const peak=total(list[0][1]);
    const counts=[0,1,2].map(i=>total(list.map(item=>item[1][i])));
    $("totals").innerHTML=metric("Attempts",total(counts))+metric("Completed",counts[0])+metric("Failed",counts[1])+metric("Cancelled",counts[2]);
    $("agents").innerHTML='<div class="table-head"><span>Agent</span><span></span><span>Done</span><span>Failed</span><span>Cancelled</span></div>'+
      list.map(([key,values])=>'<button data-agent="'+key+'"><span>'+title(key)+'</span><i style="width:'+total(values)*100/peak+'%"></i>'+
        values.map(value=>'<span>'+value+'</span>').join("")+'</button>').join("");
    function inspect(key) {
      const values=attempts[key];
      $("role").textContent=title(key);
      $("detail").innerHTML='<b>'+(values[1]*100/total(values)).toFixed(1)+'%</b><p>'+values[1]+' failed out of '+total(values)+
        ' attempts. '+values[2]+' cancelled.</p>';
      for(const b of $("agents").querySelectorAll("button")) b.setAttribute("aria-pressed",String(b.dataset.agent===key));
    }
    $("agents").onclick=e=>{const b=e.target.closest("button");if(b)inspect(b.dataset.agent);};
    inspect("bo");
    document.querySelectorAll("[data-answer]").forEach(b=>{
      b.onclick=()=>{
        document.querySelectorAll("[data-answer]").forEach(item=>item.setAttribute("aria-pressed",String(b===item)));
        $("feedback").textContent=(b.dataset.answer==="no"?"Correct. ":"Look at Manipulation. ")+
          "One invocation failed. To reconstruct a transfer, you need the attempt history for its cycle.";
      };
    });
  }
  $("how").onclick=()=>$("instructions").showModal();
  $("selection").onclick=e=>{
    const b=e.target.closest("[data-cycle]");
    if (b) choose(b.dataset.cycle);
  };
  $("prev").onclick=()=>choose(Number($("cycle").value)-1);
  $("next").onclick=()=>choose(Number($("cycle").value)+1);
  $("reset").onclick=()=>{$("mass").value=17;$("hold").checked=false;choose(14);};
  for (const id of ["cycle","mass","hold"]) $(id).oninput=draw;
  lesson();
  window.addEventListener("hashchange",lesson);
  async function status(){
    try {
      const r = await fetch("/api/tutorials/workshop", {cache:"no-store"});
      if(r.ok) $("workshop-status").textContent=(await r.json()).running?"Jupyter running":"Starts on open";
    } catch { $("workshop-status").textContent="Status unavailable"; }
  }
  status();
  window.addEventListener("focus",status);
  fetch("/static/tutorials/campaign.json").then(response=>{
    if(!response.ok) throw Error(response.status);
    return response.json();
  }).then(data=>{
    rows=data.observations;
    attempts=data.attempts;
    $("status").hidden=true;
    $("cycle").value=14;
    setupAudit();
    lesson();

    new ResizeObserver(()=>{if(!$("studies").hidden && !$("selection").hidden)draw();}).observe($("plot"));
  }).catch(()=>{
    $("status").hidden=false;
    $("status").textContent="Campaign unavailable. Download the notebook to work offline.";
  });
})();
