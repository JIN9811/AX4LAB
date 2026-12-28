/* The workcell ledger is read only. Never infer a completed move from elapsed time. */
(function () {
  "use strict";
  const stationNames = {design:"Design",printer:"Printer",transfer:"Transfer & weigh",utm:"Compression",remove:"Remove & discard",analysis:"Analysis",planning:"Next plan"};
  const stationOf = {mass:"transfer",design:"design",specimen:"printer",transfer:"transfer",manipulation:"transfer",measure:"utm",equipment:"utm",remove:"remove",analysis:"analysis",knowledge:"planning",bo:"planning",guardian:"planning"};
  const step = {mass:"Simulated mass",design:"Specimen design",specimen:"Fabrication",vision:"Camera check",transfer:"Transfer & weigh",manipulation:"Robot task",measure:"UTM test",equipment:"Test machine",remove:"Remove & discard",analysis:"Analyze results",knowledge:"Update knowledge",bo:"Optimization",guardian:"Final review"};
  const states = {ready:"Ready",waiting:"Awaiting check",completed:"Complete",running:"Running",failed:"Failed",error:"Error",unknown:"Unconfirmed",held:"On hold",refused:"Declined",blocked:"Blocked",cancelled:"Cancelled",superseded:"Superseded",reconciliation_required:"Review required"};
  const origins = {synthetic:"Synthetic run",live:"Live log",measured:"Measured",test:"Test",replay:"Replay",virtual:"Simulated",preview:"Next design"};
  const literal = (map,key) => Object.hasOwn(map,key) ? map[key] : key || "—";
  // The exported formatters retain their original locale for existing callers.
  const uiLocale = "en-US";
  const labels = {
    en: {
      locale: "en-US", energy: range=>"Absorbed energy, "+range, missed: "Target displacement not reached",
      correction: "Initial force corrected", specific: "Specific energy absorption at 50% strain",
      density: "Energy density at 50% strain", work: "Full-curve work · Raw force",
      parameters: {cell_size_mm:"Cell size",wall_thickness_mm:"Wall thickness",strut_diameter_mm:"Strut diameter",
        wavelength_mm:"Wavelength",site_count:"Voronoi site count",wave_count:"Wave count",solid_fraction:"Solid fraction",
        anisotropy_ratio:"Anisotropy ratio",defect_ratio:"Defect ratio",skin_thickness_mm:"Skin thickness"},
      repeated: "The simulation reused an earlier curve. It cannot compare design performance.",
      search: {initial_design:"Initial design",acquisition:"BO candidate selection",final_report:"Final report"},
      origin: {initial_design:"Initial LHS",acquisition:"BO proposal"},
      phase: {scheduled_design:"Initial design in progress",awaiting_observations:"Waiting for other specimens",
        final_report:"Run complete",propose_design:"Next design proposal"},
      next: n=>"Cycle "+n+" proposal · ", measured: "Measured score", simulated: "Simulated score",
    },
    ko: {
      locale: "ko-KR", energy: range=>range+" 흡수에너지", missed: "목표 변위 미도달",
      correction: "초기 하중 보정", specific: "50% 압축 · 질량당 흡수에너지",
      density: "50% 압축 · 체적당 흡수에너지", work: "전체 구간 일 · 원본 하중",
      parameters: {cell_size_mm:"셀 크기",wall_thickness_mm:"벽 두께",strut_diameter_mm:"스트럿 지름",
        wavelength_mm:"파장",site_count:"보로노이 점 개수",wave_count:"파동 개수",solid_fraction:"고체 분율",
        anisotropy_ratio:"이방성 비율",defect_ratio:"결함 비율",skin_thickness_mm:"외피 두께"},
      repeated: "앞 회차와 같은 가상 곡선 · 형상 성능 비교 불가",
      search: {initial_design:"초기 설계",acquisition:"BO 후보 선정",final_report:"최종 보고"},
      origin: {initial_design:"초기 LHS",acquisition:"BO 제안"},
      phase: {scheduled_design:"초기 설계 진행",awaiting_observations:"다른 시편 결과 대기",
        final_report:"실험 종료",propose_design:"다음 설계 제안"},
      next: n=>n+"회차 제안 ", measured: "실측 평가값", simulated: "가상 평가값",
    },
  };
  const copy = locale => /^ko(?:-|$)/i.test(locale) ? labels.ko : labels.en;
  const format = (v,unit="",locale=uiLocale) => Number.isFinite(v) ? v.toLocaleString(locale,{maximumFractionDigits:2})+unit : "—";
  function energyRows(m,locale="ko-KR") {
    const t=copy(locale);
    const rows=[];
    const exact=(v,unit)=>v.toLocaleString(t.locale,{maximumSignificantDigits:6})+" "+unit;
    const limit=m.energy_absorption_limit_mm;
    if (Number.isFinite(limit) && limit>0) {
      const windowLabel=t.energy("0–"+format(limit," mm",t.locale));
      if(m.energy_absorption_limit_reached===false) rows.push([windowLabel,t.missed]);
      else if(m.energy_absorption_limit_reached===true && m.energy_absorption_limit_strain===0.5) {
        if(Number.isFinite(m.energy_absorption_50pct_mJ))
          rows.push([windowLabel+" · "+t.correction,exact(m.energy_absorption_50pct_mJ,"mJ")]);
        if(Number.isFinite(m.specific_energy_absorption_J_per_g))
          rows.push([t.specific,exact(m.specific_energy_absorption_J_per_g,"J/g")]);
        if(m.energy_density_limit_reached!==false && Number.isFinite(m.energy_density_50pct_MJ_per_m3))
          rows.push([t.density,exact(m.energy_density_50pct_MJ_per_m3,"MJ/m³")]);
      }
    }
    const total=m.energy_absorption_mJ;
    if(Number.isFinite(total))
      rows.push([t.work,Math.abs(total)<1 ? exact(total,"mJ") : format(total," mJ",t.locale)]);
    return rows;
  }
  const time = value => !value ? "—" : new Date(value).toLocaleTimeString("en-GB",{hour12:false,timeZone:"Asia/Seoul"});
  const title = (event,c) => event.simulated_clearance==="pending" ? "Simulated removal"
    : event.simulated_clearance==="confirmed" ? "Simulated clearance"
    : event.operation==="specimen" && c?.printer?.action==="lower_only" ? "Lower bed without printing" : literal(step,event.operation);
  const stationKeys=Object.keys(stationNames);
  function frame(c, index=c.events.length-1) {
    const seen=c.events.slice(0,index+1);
    const latest=seen.at(-1)||{};
    let station="design", released=false, weighed=false, analyzed=false;
    const simulation=c.mode==="test"&&c.source==="virtual";
    let simulatedClear=false, verifyingClear=false;
    const status={}, indices={};
    for (const [i,e] of seen.entries()) {
      // Virtual manipulation covers both transfer and post-test removal. Neither releases a real fixture.
      if (simulation && e.operation==="manipulation" &&
          (e.simulated_clearance==="pending" || status.utm==="completed")) {
        station="remove";
        simulatedClear=false;
        verifyingClear=e.simulated_clearance==="pending";
      } else {
        station=stationOf[e.operation] || station;
        if (e.operation!=="vision") verifyingClear=false;
        if (["equipment","measure","transfer","remove"].includes(e.operation)) simulatedClear=false;
      }
      if (e.operation==="vision") {
        if (e.released) {station="remove";released=true;}
        else if (simulation && station==="remove") {
          simulatedClear=verifyingClear && e.status==="completed" && e.simulated_clearance==="confirmed";
          if (e.status!=="running") verifyingClear=false;
        }
        else if (station==="design") station="printer";
      }
      if (["transfer","remove"].includes(e.operation) && e.status==="running") released=false;
      if (e.operation==="transfer" && c.source!=="synthetic" || e.operation==="mass") weighed=e.status==="completed";
      if (e.operation==="measure" && c.source==="synthetic") analyzed=e.status==="completed";
      if (["measure","equipment"].includes(e.operation) && e.status==="running") analyzed=false;
      if (e.operation==="analysis") analyzed=e.status==="completed";
      status[station]=e.status;
      indices[station]=i;
      if (station==="remove" && e.status==="completed" && !released &&
          (c.mode==="live" || simulation&&!simulatedClear)) status.remove="waiting";
    }
    // A retry may replace the last verified result. Do not backfill earlier frames with it.
    const recorded=key=>!Object.hasOwn(c.evidence_at||{},key)||c.evidence_at[key]<=index;
    analyzed=analyzed&&recorded("analysis");
    weighed=weighed&&recorded("mass");
    const designReady=recorded("design")&&status.design==="completed";
    const search=analyzed&&recorded("bo")&&!c.preview?c.search??null:null;
    const source=c.preview?"preview":c.source==="measured"&&!analyzed?"live":c.source;
    return {event:latest,station,status:latest.status,states:status,indices,released,simulatedClear,
      curveReused:analyzed&&!c.preview&&c.mode==="test"&&source==="virtual"&&c.virtual_curve_reused===true,
      designReady,search,printerReady:indices.printer!==undefined&&recorded("printer"),
      mass:weighed&&!c.preview?c.mass_g??null:null,source,
      metrics:analyzed&&!c.preview?c.metrics||{}:{},curve:analyzed&&!c.preview?c.curve||[]:[]};
  }
  function imagePath(rid,c) {
    if(![rid,c.specimen_id].every(v=>typeof v==="string"&&/^[A-Za-z0-9_-]{1,192}$/.test(v))||
       typeof c.image_sha256!=="string"||!/^[0-9a-f]{64}$/.test(c.image_sha256))return "";
    if(Object.hasOwn(c,"design_attempt")){
      if(!Number.isSafeInteger(c.loop)||c.loop<0||c.loop>=999999||
          !Number.isSafeInteger(c.design_attempt)||c.design_attempt<1||c.design_attempt>999999)return "";
      const sequence=n=>String(n).padStart(6,"0");
      return "/api/runs/"+rid+"/artifact-file/runtime/loops/loop-"+sequence(c.loop+1)+
        "/design_agent/attempt-"+sequence(c.design_attempt)+"/files/"+c.image_sha256+"_viewer_capture.png";
    }
    return "/api/planning/artifacts/"+rid+"/"+c.specimen_id+"/specimen_preview.png?v="+c.image_sha256;
  }
  const readable = value => String(value||"").replaceAll("_"," ").replace(/^./,s=>s.toUpperCase());
  const variable = (domain,key) => domain?.variables?.find(v=>v.key===key);
  const parameterName = (key,locale,domain)=>variable(domain,key)?.label||copy(locale).parameters[key]||readable(key);
  function coordinateValue(key,value,unit,locale) {
    if(typeof value==="boolean")return value?"On":"Off";
    if(typeof value==="string")return readable(value);
    if(Array.isArray(value))return value.map(x=>coordinateValue(key,x,unit,locale)).join(", ");
    const suffix=unit??(key.endsWith("_mm")?"mm":key.endsWith("_deg")?"°":"");
    const text=Number.isFinite(value)?value.toLocaleString(copy(locale).locale,{maximumSignificantDigits:6}):"—";
    return text+(suffix?" "+suffix:"");
  }
  function coordinate(key,value,unit,locale="ko-KR",domain) {
    return parameterName(key,locale,domain)+" "+coordinateValue(key,value,unit??variable(domain,key)?.unit,locale);
  }
  function orderedKeys(values,domain) {
    const fields=domain?.variables?.map(v=>v.key).filter(k=>Object.hasOwn(values,k))||[];
    return [...new Set([...fields,...Object.keys(values).sort()])];
  }
  function designRows(c) {
    const d=c.domain||{}, values={...c.parameters,...c.options};
    const rows=[
      ["Domain",d.label], ["Geometry",d.geometry_label||c.geometry],
      ["Representation",readable(d.representation_label||d.representation)]
    ].filter(([,value])=>value);
    const dimensions=[];
    if(c.dimensions_mm?.length===3){
      ["x","y","z"].forEach((axis,i)=>{
        const label=d.axes?.[axis],value=c.dimensions_mm[i];
        const same=dimensions.find(r=>label&&r.label===label&&r.value===value);
        if(same)same.axis+="/"+axis.toUpperCase();
        else dimensions.push({axis:axis.toUpperCase(),label,value});
      });
      for(const {axis,label,value} of dimensions) {
        rows.push([[axis,label].filter(Boolean).join(" "),coordinateValue("",value,d.units?.length||"mm",uiLocale)]);
      }
    }
    if(d.loading_axis)rows.push(["Design load axis",[d.loading_label,d.loading_axis.toUpperCase()].filter(Boolean).join(" · ")]);
    for (const k of orderedKeys(values,d)) {
      const label=parameterName(k,uiLocale,d),unit=variable(d,k)?.unit;
      if(unit===d.units?.length&&dimensions.some(r=>r.label===label&&r.value===values[k]))continue;
      rows.push([label,coordinateValue(k,values[k],unit,uiLocale)]);
    }
    return rows;
  }
  function searchNote(s,repeated=false,locale="ko-KR",domain) {
    const t=copy(locale);
    const note=repeated?t.repeated:"";
    if(!s||!Number.isFinite(s.score))return note;
    const score=s.score.toLocaleString(t.locale,{maximumSignificantDigits:6});
    const metric=domain?.objectives?.find(o=>o.metric_id.toLowerCase()===s.metric?.toLowerCase());
    const objective=metric?.label||readable(s.metric);
    const source=["measured","utm_high"].includes(s.fidelity)?t.measured:t.simulated;
    const result=[source,score,s.score_unit||metric?.unit].filter(Boolean).join(" ");
    if(s.coordinates){
      const keys=orderedKeys(s.coordinates,domain);
      // Unlabelled legacy scores were issued only for complete two-coordinate points.
      if(s.fidelity!=="synthetic"||!keys.length||(!s.metric&&!domain?.variables&&keys.length<2)
          ||!keys.every(k=>Number.isFinite(s.coordinates[k])))return "";
      const phase=literal(t.search,s.phase);
      return [...keys.map(k=>coordinate(k,s.coordinates[k],undefined,locale,domain)),objective,result,phase,note].filter(Boolean).join(" · ");
    }
    const origin=s.origin?literal(t.origin,s.origin):"";
    const phase=s.scheduled&&s.phase==="scheduled_design"?"Scheduled specimen":literal(t.phase,s.phase);
    const point=s.parameter?coordinate(s.parameter,s.value,s.unit||undefined,locale,domain):"";
    const next=Number.isFinite(s.next_value)?t.next(s.next_ordinal)+coordinate(s.parameter,s.next_value,s.unit||undefined,locale,domain):"";
    return [origin,point,objective,result,phase,next,note].filter(Boolean).join(" · ");
  }
  function curveInfo(c,f=frame(c)) {
    const source=f.source==="measured"?"Measured UTM":literal(origins,f.source);
    const warning=f.curveReused?labels.en.repeated:"";
    return {source,warning};
  }
  function initialLoop(d) {
    if (d.active && d.cycles.some(c=>c.loop===d.loop)) return d.loop;
    return (d.cycles.filter(c=>!c.preview).at(-1)||d.cycles.at(-1))?.loop;
  }
  function scales(curves,limit,width) {
    const points=curves.flat().filter(p=>p.every(Number.isFinite)&&(!limit||p[0]<=limit));
    const xmin=Math.min(0,...points.map(p=>p[0])),xmax=limit||Math.max(1,...points.map(p=>p[0]));
    const ymin=Math.min(0,...points.map(p=>p[1])),top=Math.max(1,...points.map(p=>p[1]));
    const factor=10**Math.floor(Math.log10(top/4));
    const tick=[1,2,2.5,5,10].find(t=>t*factor>=top/4)*factor;
    const ymax=tick*Math.ceil(top/tick);
    const left=width<400?49:57,right=width-16,bottom=width<480?170:190;
    return {xmin,xmax,ymin,ymax,left,right,bottom,tick,width,
      x:v=>left+(v-xmin)/(xmax-xmin)*(right-left),y:v=>bottom-(v-ymin)/(ymax-ymin)*(bottom-20)};
  }
  function line(points,g) {
    return points.filter(([d,n])=>Number.isFinite(d)&&Number.isFinite(n)&&d<=g.xmax)
      .map(([d,n],i)=>(i?"L":"M")+g.x(d).toFixed(2)+" "+g.y(n).toFixed(2)).join("");
  }
  function reader(request,apply,failed) {
    let token=0;
    return async id=>{
      const key=++token;
      try {
        const response=await request(id);
        if (id && response.run_id!==id) throw new Error("Wrong run");
        if (key===token) apply(response);
      } catch(error) { if(key===token) failed(error); }
    };
  }
  if (typeof module!=="undefined"&&module.exports) module.exports={frame,energyRows,initialLoop,scales,line,reader,imagePath,coordinate,searchNote,designRows,curveInfo};
  if (typeof document==="undefined") return;

  const $=id=>document.getElementById(id);
  const put=(id,s)=>{if($(id).textContent!==s) $(id).textContent=s;};
  const node=(tag,str)=>{const el=document.createElement(tag);el.textContent=str;return el;};
  const svg=(tag,attrs={},text="")=>{
    const el=document.createElementNS("http://www.w3.org/2000/svg",tag);
    for(const [k,v] of Object.entries(attrs))el.setAttribute(k,String(v));
    el.textContent=text;
    return el;
  };
  const drawings={
    design:"M32 4 53 15 32 26 11 15Z M11 15V36L32 47 53 36V15 M32 26V47 M21 10 42 21V42 M42 10 21 21V42 M11 26 32 37 53 26",
    printer:"M10 4H54V46H10Z M15 10H49V38H15Z M15 15H49 M28 15V21L32 25 36 21V15 M20 35H44 M24 35V29H40V35 M43 42H49",
    transfer:"M6 40H22L25 45H3Z M9 40V32L20 14A6 6 0 1 1 31 11L46 20 42 27 25 19 17 34V40 M47 23 51 27 48 33 M49 26 56 28 55 33 M36 39H61L58 45H39Z M41 35H56",
    utm:"M10 40H54V46H10Z M13 5H51V11H13Z M16 11V40 M21 11V40 M43 11V40 M48 11V40 M21 18H43V23H21Z M32 11V18 M26 35V29H38V35 M23 35H41",
    remove:"M13 18H52 M16 19 20 45H45L49 19 M26 24 27 39 M39 24 38 39 M32 24V39 M25 5 35 2 39 12 29 15Z",
    analysis:"M9 5V43H57 M14 35 21 28 28 31 34 24 40 25 45 18 50 19 55 6 M15 15H26 M15 20H21",
    planning:"M13 18A20 20 0 0 1 50 16 M51 5V17H39 M51 32A20 20 0 0 1 14 34 M13 45V33H25 M24 25 30 31 41 20"
  };
  function icon(key) {
    const el=svg("svg",{viewBox:"0 0 64 50","aria-hidden":"true"});
    el.append(svg("path",{d:drawings[key],stroke:"currentColor","stroke-width":2,"stroke-linejoin":"round","stroke-linecap":"round",fill:"none"}));
    return el;
  }
  const url=new URL(location.href);
  const params=url.searchParams;
  const rehearsal=params.get("view")==="rehearsal"&&params.has("run_id");
  if (rehearsal) {
    $("run").disabled=true;
    $("compare").disabled=true;
    params.delete("compare");
  }
  let selected=params.get("run_id")||"", loop=params.has("loop")?Number(params.get("loop")):null;
  let index=params.has("step")?Number(params.get("step")):null;
  let current=null,previous=null,comparison=null, timer=0, play=0, synced=0, unavailable=false;
  let full=params.get("range")==="full", comparisonId=params.get("compare")||"";
  function persist() {
    for (const [name,value] of Object.entries({run_id:selected,loop,step:index,range:full?"full":null,compare:comparisonId})) {
      if (value==null||value==="") params.delete(name);else params.set(name,String(value));
    }
    history.replaceState(null,"",url);
    if (window.parent!==window) window.parent.postMessage({type:"ax4lab.virtual-lab.view",query:params.toString()},location.origin);
  }
  function choices(el,values,choice) {
    const key=JSON.stringify(values);
    if (el.dataset.key!==key) {el.replaceChildren(...values.map(([id,text])=>new Option(text,id)));el.dataset.key=key;}
    el.value=choice;
  }
  const shortRun=id=>id?.replace(/^(\d{4})(\d\d)(\d\d)_(\d\d)(\d\d)(\d\d)_KST_[A-Za-z_]+_/,"$2/$3 $4:$5 · ")||"";
  function cycle() {return current?.cycles.find(c=>c.loop===(loop??initialLoop(current)));}
  function stop() {clearInterval(play);play=0;put("play","Play");}
  function seek(value) {
    const c=cycle();
    if (!c) return;
    index=value===null?null:Math.max(0,Math.min(c.events.length-1,value));
    if (index!==null) {selected=current.run_id;loop=c.loop;}
    persist();paint();
  }
  let diagramKey="";
  function diagram(f,c) {
    const panel=$("cad");
    const key=current.run_id+"/"+c.loop;
    const path=f.designReady?imagePath(current.run_id,c):"";
    const available=f.designReady&&!!(path||c.geometry||c.dimensions_mm||c.domain?.geometry_label);
    const shown=c.preview||available&&diagramKey===key;
    $("plot-mode").hidden=c.preview||!available;
    $("plot-mode").onclick=()=>{diagramKey=shown?"":key;paint();};
    put("plot-mode",shown?"Show curve":"Show design");
    put("plot-title",shown?(c.supplied?"Reference geometry":c.preview?"Next design":"Specimen design"):"Force–displacement");
    $("plot-data").hidden=$("range-options").hidden=shown;
    panel.hidden=!shown;
    if(!shown){panel.replaceChildren();delete panel.dataset.path;return false;}
    const panelKey=JSON.stringify([path,key,c.parameters,c.options,c.domain,c.dimensions_mm,f.designReady]);
    if(panel.dataset.path===panelKey)return true;
    panel.dataset.path=panelKey;
    panel.replaceChildren();
    if(!f.designReady){panel.append(node("p","Waiting for the design."));return true;}
    const box=node("div","");box.className="cad-image";
    const missing=()=>box.replaceChildren(node("p","Design preview unavailable."));
    if(path){
      const image=node("img","");image.alt=(c.geometry||"Specimen")+" design preview";
      image.onerror=missing;image.src=path;box.append(image);
    }
    panel.classList.toggle("no-image",!path);
    const dl=node("dl","");
    for(const [name,value] of designRows(c))dl.append(node("dt",name),node("dd",value));
    const note=c.supplied?"Reference geometry for a supplied specimen. Its internal structure is unverified.":
      c.preview?"Created in Design Workspace. No print is scheduled.":"Created in Design Workspace.";
    if(path)panel.append(box);
    panel.append(dl,node("p",note));
    return true;
  }
  function chart(f,c,info) {
    if(diagram(f,c))return;
    const alt=comparison?.cycles?.find(t=>t.loop===c.loop&&t.curve?.length)
      ||comparison?.cycles?.filter(t=>!t.preview&&t.curve?.length).at(-1);
    const other=alt&&curveInfo(alt);
    const units=c.domain?.units||{};
    const displacement=units.displacement||"mm",force=units.force||"N";
    const enabled=!!f.metrics.peak_force_limit_mm;
    const limit=!full&&enabled?f.metrics.peak_force_limit_mm:null;
    $("planned").disabled=!enabled;
    $("planned").setAttribute("aria-pressed",String(!!limit));
    $("all").setAttribute("aria-pressed",String(!limit));
    put("planned",enabled?"0–"+format(f.metrics.peak_force_limit_mm," "+displacement):"Planned range");
    $("measures").replaceChildren(...[
      ["Mass",format(f.mass," "+(units.mass||"g"))],
      [enabled?"Peak at 0–"+format(f.metrics.peak_force_limit_mm," "+displacement):"Planned range peak",f.metrics.peak_force_limit_reached===false?"Not reached":format(f.metrics.peak_force_N," "+force)],
      ["Full-curve peak",format(f.metrics.full_curve_peak_force_N," "+force)]
    ].map(([a,b])=>{const el=node("div","");el.append(node("span",a),node("strong",b));return el;}));
    const energy=energyRows(f.metrics,uiLocale);
    $("energy").hidden=!energy.length;
    $("energy").replaceChildren(...energy.map(([label,value])=>{
      const row=node("div","");
      row.append(node("dt",label),node("dd",value));
      return row;
    }));
    $("legend").replaceChildren();
    const root=$("chart");
    root.replaceChildren();
    put("chart-note","");
    put("comparison",comparisonId&&f.curve.length ? (unavailable?"Comparison unavailable.":!comparison?"Loading comparison…":alt?
      ["Comparing",shortRun(comparison.run_id),alt.specimen_id,other.source,"Full-curve peak "+format(alt.metrics?.full_curve_peak_force_N," "+force),other.warning].filter(Boolean).join(" · "):"No curve to compare."):"");
    if (!f.curve.length) {
      root.append(node("p",c.preview?"The next design has no test results yet.":"No force–displacement data for this event."));
      return;
    }
    const series=[c,...(alt?[alt]:[])], curves=[f.curve,...(alt?[alt.curve]:[])];
    const w=Math.max(240,Math.floor(root.clientWidth)),g=scales(curves,limit,w);
    const h=g.bottom+47;
    const plot=svg("svg",{viewBox:"0 0 "+w+" "+h,role:"img","aria-label":"Displacement in "+displacement+" on the horizontal axis, force in "+force+" on the vertical axis. "+(limit?"0–"+format(limit," "+displacement):"Full curve")});
    const text=(x,y,t,anchor="middle")=>plot.append(svg("text",{x,y,"text-anchor":anchor,fill:"#4d6077"},t));
    const rule=(x,y,x2,y2)=>plot.append(svg("line",{x1:x,y1:y,x2,y2,stroke:"#dce4ef","shape-rendering":"crispEdges"}));
    text(g.left,12,"Force ("+force+")","start");
    text((g.left+g.right)/2,h-5,"Displacement ("+displacement+")");
    for(let i=0;i<=4;i++){
      const value=g.ymin+(g.ymax-g.ymin)*i/4,y=g.y(value);
      rule(g.left,y,g.right,y);text(g.left-8,y+4,format(value),"end");
    }
    const count=w<410?3:5;
    for(let i=0;i<=count;i++){
      const v=g.xmin+(g.xmax-g.xmin)*i/count;
      text(g.x(v),g.bottom+18,format(v),i===count?"end":i===0?"start":"middle");
    }
    series.forEach((s,i)=>{
      const name=(s.printer?.name||shortRun(i?comparison.run_id:current.run_id))+" · "+(i?other:info).source;
      $("legend").append(node("span",name));
      const color=i?"#a94b00":"#1246bc";
      plot.append(svg("path",{d:line(curves[i],g),fill:"none",stroke:color,"stroke-width":2.1,
        "stroke-dasharray":i?"6 3":"none","stroke-linejoin":"round","vector-effect":"non-scaling-stroke"}));
    });
    root.append(plot);
    put("chart-note",c.curve_source==="synthetic"?"Synthetic curve · "+format(c.point_count," points"):c.raw_changed?"Source unverified · Archived analysis":c.curve_source==="csv"?
      format(c.point_count," raw measurements")+" · Minima and maxima by interval":"Archived analysis · "+format(f.curve.length," points shown"));
  }
  function build(c) {
    const list=$("list");
    const key=[current.run_id,c.loop,c.events.length,c.events.at(-1)?.at].join("/");
    if(list.dataset.key===key)return;
    list.dataset.key=key;
    const buttons=c.events.map((e,i)=>{
      const b=node("button","");
      b.append(node("time",time(e.at)),node("b",title(e,c)),node("span",e.released?"Cleared":literal(states,e.status)));
      b.onclick=()=>{stop();seek(i);};return b;
    });
    list.replaceChildren(...buttons);
    $("stations").replaceChildren(...stationKeys.map(k=>{
      const b=node("button","");
      b.append(icon(k),node("b",k==="printer"&&c.printer?.name?c.printer.name.replace(/^3DP-20P-/,"Printer "):stationNames[k]),node("span",""));
      return b;
    }));
  }
  function paint() {
    if(!current)return;
    const c=cycle(),d=current;
    const runs=[...new Set([d.run_id,...d.available,comparisonId].filter(Boolean))].map(r=>[r,shortRun(r)]);
    choices($("run"),[["","Follow latest run"],...runs],selected);
    choices($("cycle"),d.cycles.map(t=>[t.loop,(t.preview?"Next design":"Cycle "+(t.loop+1))+" · "+(t.specimen_id||"Designing")]),c?.loop);
    choices($("compare"),[["","No comparison"],...runs.filter(([id])=>id!==d.run_id)],comparisonId);
    $("empty").hidden=!!c;$("trace").hidden=!c;
    if(!c){put("empty",d.active?"Waiting for the first event.":"No run history available.");return;}
    const last=c.events.length-1;
    const i=index===null?last:Math.min(last,Math.max(0,index));
    const f=frame(c,i);
    const holder=$("call-evidence");
    if (holder) {
      const ready=!rehearsal && (index===null || i===last);
      const markup=ready && globalThis.AX4LABToolEvidence?.slot?.(
        {run_id:d.run_id,mode:c.mode},{loop:c.loop,active:d.active}) || "";
      if (holder.dataset.evidence!==markup) {
        holder.dataset.evidence=markup;
        holder.innerHTML=markup;
      }
    }
    build(c);
    put("specimen",c.specimen_id||"Designing specimen");
    const info=curveInfo(c,f);
    put("source",info.source);$("source").dataset.type=f.source;
    put("curve-warning",info.warning);$("curve-warning").hidden=!info.warning;
    put("run-stamp",(index!==null?"Browsing history":d.active?"Running":"Archived")+" · "+d.run_id);
    const params=c.parameters||{};
    const coordinates=orderedKeys(params,c.domain).slice(0,3).map(k=>coordinate(k,params[k],undefined,uiLocale,c.domain));
    const labels=f.designReady?[c.domain?.specimen_label,c.domain?.geometry_label||c.geometry,c.supplied?"Reference geometry":null,...coordinates,
      c.preview?"Print on hold":null,c.preview&&c.training_point===false?"Measured data excluded from training":null]:[];
    const note=searchNote(f.search,false,uiLocale,c.domain);
    $("bo-note").hidden=!note;put("bo-note",note);
    const paired=i===last&&d.cycles.find(t=>c.preview?t.loop===c.loop-1:t.preview&&t.loop===c.loop+1);
    $("linked-design").hidden=!paired;
    if(paired){
      put("linked-design",c.preview?"Show test results":"Show next design");
      $("linked-design").onclick=()=>{stop();loop=paired.loop;selected=current.run_id;diagramKey="";seek(null);};
    }
    if(f.printerReady){
      if (c.printer?.job)labels.push("Job "+c.printer.job);
      if (c.printer?.action==="lower_only")labels.push("Lower bed without printing");
      if (c.printer?.action==="lower_bed")labels.push("Lower bed after printing");
    }
    put("design",labels.filter(Boolean).join("  ·  ")||"Checking the experiment plan");
    stationKeys.forEach((k,j)=>{
      const b=$("stations").children[j],status=f.states[k],at=f.indices[k];
      b.dataset.status=status||"";
      b.disabled=at===undefined;
      b.setAttribute("aria-current",String(f.station===k));
      b.lastChild.textContent=c.preview&&k!=="design"?"—":k==="transfer"&&Number.isFinite(f.mass)?format(f.mass," g"):
        k==="remove"&&f.released?"Cleared":k==="remove"&&f.simulatedClear?"Simulated clearance":literal(states,status);
      b.onclick=()=>{stop();seek(at);};
    });
    const waiting=d.active&&d.paused&&index===null;
    put("checkpoint",c.preview&&i===last?"Next design ready":(waiting?"Paused · ":"")+title(f.event,c)+" · "+literal(states,f.status));
    put("context",[time(f.event.at)+" KST",f.event.reason,f.released?"UTM cleared":f.simulatedClear?"Simulated UTM clearance":null].filter(Boolean).join("  ·  "));
    $("cursor").max=last;$("cursor").value=i;
    put("position",(i+1)+" / "+(last+1));
    $("previous").disabled=i===0;$("next").disabled=i===last;$("play").disabled=last===0;
    const list=$("list");
    const old=list.querySelector('[aria-current="true"]');
    const active=list.children[i];
    if(active!==old){
      old?.removeAttribute("aria-current");
      active?.setAttribute("aria-current","true");
      if(active)list.scrollTop=active.offsetTop-list.firstElementChild.offsetTop-list.clientHeight/2+active.clientHeight/2;
    }
    chart(f,c,info);
  }
  async function read(rid) {
    const path=rehearsal?"/api/runs/"+encodeURIComponent(rid)+"/disconnected-lab/progress":"/api/virtual-lab/progress"+(rid?"?run_id="+encodeURIComponent(rid):"");
    const res=await fetch(path,{cache:"no-store",signal:AbortSignal.timeout(10000)});
    if(!res.ok)throw new Error("HTTP "+res.status);
    return res.json();
  }
  const compare=reader(read,d=>{if(!comparisonId||d.run_id!==comparisonId)return;comparison=d;unavailable=false;paint();},()=>{
    unavailable=true;comparison=null;paint();
  });
  const update=reader(read,d=>{
    if (!d.cycles.some(c=>c.loop===loop)) loop=null;
    if (current&&current.run_id!==d.run_id) {stop();index=null;loop=null;}
    if (comparisonId===d.run_id) {comparisonId="";comparison=null;}
    current=d;
    synced=Date.now();
    const info=rehearsal?"Synthetic run":d.active?(d.paused?"Paused":"Live"):"Archived";
    put("connection",info+" · Updated "+time(synced)+" KST"+(selected&&!d.active?"":" · Every 3 s"));
    $("alert").hidden=!d.incomplete;
    put("alert",d.incomplete?"Some records lack a verified run ID or result. Those values are hidden.":"");
    const key=JSON.stringify(d);
    if(key!==previous){previous=key;paint();}
    if(comparisonId&&!comparison&&!unavailable)void compare(comparisonId);
    schedule();
  },()=>{
    $("alert").hidden=false;put("alert",current?"Disconnected · Last update "+time(synced)+" KST":"Unable to load history. Check the run ID and connection.");
    put("connection","Reconnecting…");
    if(!current){
      put("empty","Waiting for records…");
      if(!rehearsal) choices($("run"),[["","Follow latest run"],[selected,shortRun(selected)]],selected);
    }
    schedule(true);
  });
  function schedule(retry=false) {
    clearTimeout(timer);
    if(!document.hidden&&(retry||!selected||current?.active)) timer=setTimeout(()=>update(selected),retry?5000:3000);
  }
  function refresh() {
    clearTimeout(timer);previous=null;comparison=null;unavailable=false;void update(selected);
  }
  $("run").onchange=()=>{
    diagramKey="";stop();selected=$("run").value;loop=null;index=null;comparisonId="";current=null;
    $("trace").hidden=true;$("empty").hidden=false;put("empty","Loading run history…");persist();refresh();
  };
  $("cycle").onchange=()=>{stop();loop=Number($("cycle").value);selected=current.run_id;seek(null);};
  $("compare").onchange=()=>{
    comparisonId=$("compare").value;comparison=null;unavailable=false;persist();paint();
    if(comparisonId)void compare(comparisonId);
  };
  $("previous").onclick=()=>{stop();seek(Number($("cursor").value)-1);};
  $("next").onclick=()=>{stop();seek(Number($("cursor").value)+1);};
  $("cursor").oninput=()=>{stop();seek(Number($("cursor").value));};
  $("latest").onclick=()=>{stop();seek(null);};
  $("play").onclick=()=>{
    if(play){stop();return;}
    if(Number($("cursor").value)===cycle().events.length-1)seek(0);
    put("play","Pause");
    play=setInterval(()=>{
      const i=Number($("cursor").value)+1;
      if(i>=cycle().events.length){stop();return;}
      seek(i);
    },1050);
  };
  $("planned").onclick=()=>{full=false;persist();paint();};
  $("all").onclick=()=>{full=true;persist();paint();};
  $("reload").onclick=refresh;
  if(!Number.isInteger(index)||index<0)index=null;
  if(!Number.isInteger(loop)||loop<0)loop=null;
  document.addEventListener("visibilitychange",()=>{if(document.hidden){clearTimeout(timer);stop();}else refresh();});
  let lastWidth=0;
  new ResizeObserver(([entry])=>{if(lastWidth!==entry.contentRect.width){lastWidth=entry.contentRect.width;paint();}}).observe($("chart"));
  refresh();
})();
