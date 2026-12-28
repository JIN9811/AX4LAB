/* Timeline projection only. The replay endpoint and the live queue never share controls. */
(() => {
  'use strict';
  const DAY = 86400, HOUR = 3600;
  const windows = [[0,'Full span'],[365*DAY,'365 days'],[90*DAY,'90 days'],[30*DAY,'30 days'],
    [7*DAY,'7 days'],[DAY,'24 hours'],[6*HOUR,'6 hours'],[HOUR,'1 hour'],[900,'15 min']];
  const policies = {current:'Rolling baseline', early_lhs:'Early LHS', early_all:'Early LHS + BO'};
  const labels = {print:'Printing',prepare:'Preparation',observe:'Observation',load:'Load via scale',
    test:'Compression',unload:'Retrieval',clear:'Platen check',verify:'Placement check',readback:'Readback',
    design:'Design',decision:'Decision',analysis:'Analysis',knowledge:'Knowledge',guardian:'Guardian',
    vision:'Vision',bo:'BO','advance BO':'BO proposal',waiting:'Waiting for pickup',schedule:'ORC decision'};
  const roles = {load:'Robot',unload:'Robot',test:'UTM',vision:'Checks'};
  const lanes = ['Left','Right','Robot','UTM','Checks','Planning','ORC','Design'];
  const names = ['Left printer','Right printer','Transfer','UTM','Checks','Planning','ORC','Design'];
  const escape = value => String(value ?? '').replace(/[&<>"']/g, x =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
  const pad = n => String(n).padStart(2,'0');
  const dateKey = d => d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate());
  const dateLabel = sec => {
    const d = new Date(sec*1000);
    return dateKey(d)+' '+pad(d.getHours())+':'+pad(d.getMinutes())+':'+pad(d.getSeconds());
  };
  const elapsed = s => {
    const v = Math.max(0,Math.round(s));
    return (v>=DAY ? Math.floor(v/DAY)+'d ' : '')+pad(Math.floor(v/HOUR)%24)+':'+pad(Math.floor(v/60)%60)+':'+pad(v%60);
  };
  function duration(s) {
    if (!Number.isFinite(s)) return '—';
    if (s<60) return Math.round(s)+'s';
    if (s<HOUR) return Math.floor(s/60)+'m'+(Math.floor(s%60)?' '+Math.floor(s%60)+'s':'');
    const m = Math.round(s/60);
    return (m>=1440 ? Math.floor(m/1440)+'d ' : '')+Math.floor(m/60)%24+'h '+pad(m%60)+'m';
  }
  function liveSpans(queue, time) {
    const events = [];
    for (const row of queue?.items || []) {
      const n = row.ordinal;
      const lane = row.station==='printer_right' ? 'Right' : row.station==='printer_left' ? 'Left' : row.printer;
      function append(stage,resource,start,end,open) {
        const a = Date.parse(start)/1000, b = end ? Date.parse(end)/1000 : (open ? time : NaN);
        if (Number.isFinite(a) && Number.isFinite(b) && b>=a)
          events.push({stage,lane:resource,n,start_s:a,end_s:b,open:!end});
      }
      append('print',lane,row.fabrication_started,row.fabrication_finished,row.status==='printing');
      append('waiting',lane,row.fabrication_finished,row.testing_started,row.status==='ready');
      for (const e of row.stage_times || [])
        append(e.stage,roles[e.stage] || 'Planning',e.start,e.end,row.status==='testing');
    }
    // The printer and the test tail already have per-stage receipts. Draw
    // concurrent design work separately so a busy planning lane cannot hide it.
    for (const job of queue?.coordination?.agents || []) {
      if (job.stage!=='design' && job.stage!=='orc') continue;
      const start=Date.parse(job.start)/1000, end=job.end?Date.parse(job.end)/1000:time;
      if (end>=start && (job.end || job.status==='running'))
        events.push({stage:job.stage==='orc'?'schedule':'design',lane:job.stage==='orc'?'ORC':'Design',
          n:job.ordinal,start_s:start,end_s:end,open:!job.end});
    }
    return events.sort((a,b)=>a.start_s-b.start_s);
  }

  // Work in seconds, never signed 32-bit milliseconds. Only draw occupied bins
  // in the visible interval. Sparse multi-year histories cost no extra pixels.
  function groups(events,start,span,pixels) {
    const visible = [];
    const min = span*6/Math.max(200,pixels);
    for (const e of events) {
      if (e.end_s<=start || e.start_s>=start+span) continue;
      const lo = Math.max(start,e.start_s), hi = Math.min(start+span,e.end_s);
      const prior=visible.at(-1);
      if (prior && !!prior.events[0].forecast===!!e.forecast && lo-prior.lo<min && hi-lo<min && prior.hi-prior.lo<min) {
        prior.hi=Math.max(prior.hi,hi);
        prior.events.push(e);
      } else visible.push({lo,hi,events:[e]});
    }
    return visible;
  }
  function scaleTicks(start,size,count,absolute) {
    const ticks=[];
    if (absolute && size>=90*DAY) {
      const d = new Date(start*1000);
      const step=[1,2,3,6,12,24,60].find(m=>m*30.44*DAY*count>=size)||120;
      d.setHours(0,0,0,0);
      d.setDate(1);
      d.setMonth(Math.ceil(d.getMonth()/step)*step);
      if (d.getTime()/1000<start) d.setMonth(d.getMonth()+step);
      while (d.getTime()/1000<start+size) {
        ticks.push([d.getTime()/1000,d.toLocaleDateString('en-GB',{month:'short',year:'numeric'})]);
        d.setMonth(d.getMonth()+step);
      }
    } else {
      const increment = [60,300,600,900,1800,HOUR,2*HOUR,3*HOUR,6*HOUR,12*HOUR,DAY,2*DAY,
        7*DAY,14*DAY,30*DAY,90*DAY,180*DAY,365*DAY].find(n=>n*count>=size) || Math.ceil(size/count);
      const base = absolute ? new Date(start*1000).setHours(0,0,0,0)/1000 : 0;
      for (let v=base+Math.ceil((start-base)/increment)*increment; v<start+size; v+=increment) {
        const d=new Date(v*1000);
        const clock=absolute ? pad(d.getHours())+':'+pad(d.getMinutes()) : elapsed(v).slice(0,-3);
        const day=absolute ? dateKey(d).slice(5) : Math.floor(v/DAY)+'d';
        ticks.push([v,size>2*DAY ? day : size>DAY && absolute ? day+' '+clock : clock]);
      }
    }
    return ticks;
  }
  const esc=escape;
  const options=(pairs,key)=>pairs.map(([v,t])=>'<option value="'+esc(v)+'"'+(String(v)===String(key)?' selected':'')+'>'+esc(t)+'</option>').join('');
  const fmtMetric=(label,v)=>'<div><small>'+esc(label)+'</small><b>'+esc(v)+'</b></div>';
  const control=(name,label,title)=>'<button type="button" data-action="'+name+'" aria-label="'+esc(title)+'" title="'+esc(title)+'">'+label+'</button>';
  function advisory(d, sync, expanded) {
    const choices=d.decisions || [];
    const profile=d.agent_profile, modules=Object.entries(profile?.module_totals || {});
    const peak=Math.max(1,...modules.map(([,v])=>v.native_ms));
    const outage=d.outage;
    let html='<div class="wt-advice"><div class="wt-nav"><strong>ORC scheduling</strong>'+
      ['agentic','agent_sync'].map((action,i)=>'<button type="button" data-action="'+action+'" aria-pressed="'+(sync===!!i)+'">'+
        (i?'After check':'During check')+'</button>').join('')+'</div>'+
      '<p class="wt-note">'+esc(d.model)+' · '+choices.length+' recorded decisions · '+
      Number(d.prefetch_saved_s).toFixed(1)+'s saved per series by overlapping decisions with placement checks.</p>';
    if (outage) html+='<p class="wt-note">P2 unavailable for 45 min · #6 used '+Number(outage.agentic.observed)+
      ' results vs '+Number(outage.early_all.observed)+' with fixed early release. Median finish '+
      elapsed(outage.agentic.total_s)+' vs '+elapsed(outage.early_all.total_s)+'.</p>';
    html+='<details class="wt-trace"'+(expanded?' open':'')+'><summary>Decisions and agent timing</summary>'+
      '<div class="wt-scroll"><table><thead><tr><th>Next</th><th>Printer</th><th>Release</th><th>Results</th><th>Pending</th><th>Call</th></tr></thead><tbody>';
    for (const e of choices) {
      const chosen=e.choices[e.choice];
      html+='<tr><td>#'+Number(e.next_specimen)+'</td><td>'+esc(e.printer)+(e.printer_unavailable_s?' · delay':'')+
        '</td><td>'+(e.choice==='release'?'Early':'After test')+'</td><td>'+Number(chosen.measured)+'</td><td>'+
        Number(chosen.pending)+'</td><td>'+Number(e.inference_s).toFixed(2)+'s</td></tr>';
    }
    html+='</tbody></table></div>';
    if (modules.length) {
      html+='<p class="wt-note">Source run · Native session time by host module · '+Number(profile.starts)+
        ' task starts · Median queue '+Number(profile.median_queue_ms)+' ms · P95 '+Number(profile.p95_queue_ms)+' ms</p>';
      for (const [id,v] of modules) html+='<div class="wt-module"><span>'+esc(id==='bo'?'BO':id)+'</span><span class="wt-meter"><i style="width:'+
        100*v.native_ms/peak+'%"></i></span><span>'+Number(v.sessions)+' calls</span><b>'+elapsed(v.native_ms/1000)+'</b></div>';
      html+='<p class="wt-note">Cumulative native sessions can overlap. Queue time is measured from task queued to running.</p>';
    }
    return html+'</details></div>';
  }
  function commissioning(report) {
    const twin=report.twin, estimate=twin?.estimate;
    if (!Number.isFinite(estimate?.elapsed_s)) return '';
    const names=new Map((twin.routes||[]).map((r,i)=>[r.printer,r.station==='printer_right'?'P2':r.station==='printer_left'?'P1':'P'+(i+1)]));
    const scenarios=Object.entries(twin.outages||{}).map(([id,forecast])=>
      fmtMetric((names.get(id)||id)+' offline',duration(forecast.elapsed_s))).join('');
    const basis=estimate.unknown_material_count?'Material estimate incomplete':
      Number(estimate.known_material_g).toFixed(1)+' g estimated';
    const assignments=(report.assignments||[]).filter(a=>a.selected).slice(-6).reverse();
    const mode=report.optimization?.mode==='cost_aware'?'Cost-aware BO':'Performance only';
    return '<p class="wt-note">Capacity estimate · '+Number(twin.count)+' copies of the first design · '+esc(basis)+'</p>'+
      '<div class="wt-metrics">'+fmtMetric('All printers',duration(estimate.elapsed_s))+
      scenarios+fmtMetric('Bottleneck',estimate.bottleneck)+'</div>'+
      '<p class="wt-note">'+mode+' · Cost records '+Number(report.cost_sample_count??report.cost_samples?.length??0)+
      ' · Accepted '+Number(report.cursor?.accepted||0)+' / '+Number(twin.count)+'</p>'+
      (assignments.length?'<div class="wt-scroll"><table><thead><tr><th>Part</th><th>Printer</th><th>Print time</th><th>Assignment</th><th>Reused</th></tr></thead><tbody>'+
      assignments.map(a=>{
        const score=a.estimates?.find(c=>c.printer===a.selected);
        const why=a.pinned?'Reviewed route':a.estimates?.length===1?'Available route':
          a.estimates?.every(c=>c.placed_s===score?.placed_s)?'Tied estimates':
          score===a.estimates?.[0]?'Earliest placement':'Available route';
        const prep=(report.decisions||[]).find(d=>d.next_specimen===a.ordinal)?.preparation;
        const used=[prep?.geometry_reused?'Geometry':'',prep?.slice_reused?'Slice':'',prep?.motion_reused?'Transfer':''].filter(Boolean);
        return '<tr><td>#'+Number(a.ordinal)+'</td><td>'+esc(names.get(a.selected)||a.selected)+'</td><td>'+
          esc(duration(score?.print_s))+'</td><td>'+why+'</td><td>'+esc(used.join(' · ')||'—')+'</td></tr>';
      }).join('')+'</tbody></table></div>':'');
  }
  function coordination(report,expanded) {
    const jobs=report.agents || [], decisions=report.decisions || [];
    const total=key=>jobs.reduce((sum,j)=>sum+(Number(j[key])||0),0);
    const released=decisions.filter(d=>d.choice==='release').length;
    const advanced=decisions.filter(d=>d.advance_design).length;
    const count=(n,label)=>n+' '+label+(n===1?'':'s');
    const title=(report.archived?.agents?'ORC · Recent activity · ':'ORC · ')+count(released,'early release')+
      ' · '+count(advanced,'advance design')+' · '+count(total('calls'),'model lease')+' · '+total('lease_wait_s').toFixed(2)+'s queued';
    return '<div class="wt-advice"><details class="wt-trace"'+(expanded?' open':'')+'><summary>'+title+'</summary>'+commissioning(report)+
      (decisions.length?'<div class="wt-scroll"><table><thead><tr><th>Next</th><th>Phase</th><th>Printer</th><th>Decision</th><th>Model time</th><th>Reason</th></tr></thead><tbody>'+
        decisions.map(d=>'<tr><td>#'+Number(d.next_specimen)+'</td><td>'+esc(d.phase)+'</td><td>'+esc(captionOf(d.printer))+'</td><td>'+
        (d.choice==='release'?'Release':'Wait')+'</td><td>'+(d.inference_s!=null?Number(d.inference_s).toFixed(1)+'s':'—')+
        '</td><td>'+esc(d.fallback||(d.deferred_for?.length?'Deferred · '+d.deferred_for.join(', '):d.reason))+'</td></tr>').join('')+'</tbody></table></div>':
        '<p class="wt-note">Waiting for the first transfer.</p>')+'</details></div>';
    function captionOf(station) {
      return station==='printer_left'?'P1 · Left':station==='printer_right'?'P2 · Right':station;
    }
  }
  const scenarios = {equal:'Two-hour prints',delay:'Printer delay',mixed:'Mixed durations'};
  const hasStudy = s => s?.schema==='ax4lab.adaptive_study.v1' && Object.keys(scenarios).every(k=>
    [0,1].every(i=>Array.isArray(s[k]?.example?.[i]?.events) && Number.isFinite(s[k]?.medians?.total_s?.[i])));
  function studyPanel(study,key,index) {
    const row=study[key], metrics=row.medians, example=row.example[index], proxy=study.proxy;
    const signed = v=>(v<0?'−':'')+duration(Math.abs(v));
    const options=Object.entries(scenarios).map(([id,label])=>'<option value="'+id+'"'+(id===key?' selected':'')+'>'+label+'</option>').join('');
    const pair=['Previous ORC','Adaptive'].map((label,i)=>'<button type="button" data-action="comparison'+i+'" aria-pressed="'+(i===index)+'">'+label+' · '+elapsed(metrics.total_s[i])+'</button>').join('');
    return '<div class="wt-advice"><div class="wt-nav"><select aria-label="Replay scenario" data-field="scenario">'+options+'</select>'+pair+'</div>'+
      '<div class="wt-metrics">'+fmtMetric('Median finish',elapsed(metrics.total_s[index]))+
      fmtMetric('Refill gaps',duration(metrics.refill_gap_s[index]))+fmtMetric('Pickup wait',duration(metrics.pickup_wait_s[index]))+
      fmtMetric('Paired saving',signed(row.median_saved_s))+'</div>'+
      '<p class="wt-note">'+Number(row.trials).toLocaleString('en-US')+' paired replays · '+Number(row.wins)+' faster · '+
      Number(row.ties)+' tied · '+Number(row.losses)+' slower'+(row.losses?' · Worst delay '+duration(row.max_loss_s):'')+
      '. Matched example '+(Number(row.representative)+1)+' finishes in '+elapsed(example.total_s)+'.</p>'+
      '<p class="wt-note">LHS 4 + BO 6 · 2 printers · 30 min tests · Separate timing model with design during transfer. '+
      ({equal:'2 h per print.',delay:'One print delayed by 1 h.',mixed:'80–160 min per printer.'})[key]+'</p>'+
      (proxy?.medians?.best?'<p class="wt-note">BO proxy · '+Number(proxy.seeds)+' seeds · Median best score · '+
        proxy.medians.best.map((x,i)=>['1 pending','2 pending','2 pending + trend'][i]+' '+Number(x).toFixed(5)).join(' · ')+
        '. Interpolated from recorded runs.</p>':'')+'</div>';
  }
  function forecastSpans(forecast,now) {
    return (forecast?.events||[]).filter(e=>e.end_s>now && e.end_s>e.start_s).map(e=>({
      ...e, start_s:Math.max(now,e.start_s),forecast:true,
      lane:e.station==='printer_left'?'Left':e.station==='printer_right'?'Right':e.station
    }));
  }
  function runPanel(q,now,show) {
    const f=q.coordination?.forecast, last=q.coordination?.recovery?.at(-1), c=q.coordination?.capacity;
    let html='';
    if (last) html+='<p class="wt-note">Recovery · '+esc(last.printer)+' · '+esc(last.action.replaceAll('_',' '))+'</p>';
    if (c?.conserve) html+='<p class="wt-note">Advance design deferred · '+[c.cpu_busy?'CPU pool':'',c.memory_busy?'RAM':'',c.gpu_busy?'GPU':''].filter(Boolean).join(' / ')+'</p>';
    if (!f?.finish_s || !q.remaining || q.hold) return html;
    if (f.pickup_delay_s && f.at+f.pickup_delay_s>now) {
      html+='<p class="wt-note">Pickup order · Waiting up to '+duration(f.at+f.pickup_delay_s-now)+
        ' for #'+Number(f.next_pickup)+' · Estimated saving '+duration(f.estimated_gain_s)+'</p>';
    }
    const drift=(f.events||[]).filter(e=>e.stage==='print' && Math.abs(e.drift_s)>=1)
      .sort((a,b)=>Math.abs(b.drift_s)-Math.abs(a.drift_s))[0];
    const delta=drift?(drift.drift_s>0?'+':'−')+duration(Math.abs(drift.drift_s)):'—';
    return html+'<div class="wt-nav"><strong>Forecast</strong>'+control('forecast',show?'Actual only':'Show forecast','Toggle projected stages')+
      '<span class="wt-note">'+esc(f.engine)+' · '+Number(f.horizon)+' pickups · '+esc(f.bottleneck)+' · '+(q.virtual?'Nominal device times':'Updated '+dateLabel(f.at).slice(11))+'</span></div>'+
      '<div class="wt-metrics">'+fmtMetric('Estimated finish',f.finish_s>now?dateLabel(f.finish_s):'Updating')+
      fmtMetric('Next pickup',f.next_pickup?'#'+f.next_pickup:'—')+fmtMetric('Pickup wait',duration(f.pickup_wait_s))+
      fmtMetric(drift?'#'+drift.n+' ETA change':'ETA change',delta)+'</div>'+
      (f.unavailable?.length?'<p class="wt-note">Unavailable · '+esc(f.unavailable.join(', '))+'</p>':'');
  }
  function create(host) {
    const shell = document.createElement('section'), feed = document.createElement('div');
    shell.className='vp-card wt'; shell.hidden=true;
    host.replaceChildren(shell,feed);
    let sim=null, queue=null, source='', policy='current', selected=null, zoom=0, offset=0;
    let dateMode=false, lo=0, hi=1, view=1, range=1, events=[], targets=[], signature='', session='';
    let scenario='equal', comparison=1, projected=true;
    let hidden=false, error=false, loading=false, lastRead=0, lastWidth=0, page=0, rows=[];
    const perPage=60;
    const clock=t=>dateMode ? dateLabel(t) : elapsed(t);
    const reset=()=>{selected=null;zoom=0;offset=0;page=0;};
    const showSource = v=>{source=v;reset();};
    const stamp=e=>(e.forecast?'Forecast · '+e.source+' · ':e.open?'Running · ':'')+'#'+e.n+' · '+(labels[e.stage] || e.stage)+' · '+clock(e.start_s)+' – '+(e.open?'in progress':clock(e.end_s))+' · '+duration(e.end_s-e.start_s);
    function stageTable() {
      const box=shell.querySelector('.wt-table');
      if (!box || !box.closest('details').open) return;
      const pages=Math.ceil(rows.length/perPage);
      page=Math.max(0,Math.min(pages-1,page));
      const navigation=pages>1?'<div class="wt-page">'+control('back','‹','Previous rows')+
        '<span>Page '+(page+1)+' of '+pages+'</span>'+control('forward','›','Next rows')+'</div>':'';
      box.innerHTML=navigation+'<div class="wt-scroll"><table><thead><tr><th>ID</th><th>Resource</th><th>Stage</th><th>Start</th><th>End</th><th>Duration</th></tr></thead><tbody>'+
        rows.slice(page*perPage,(page+1)*perPage).map(e=>'<tr><td>#'+esc(e.n)+'</td><td>'+esc(caption(e.lane))+'</td><td>'+esc((e.forecast?'Forecast · ':'')+(labels[e.stage]||e.stage))+'</td><td>'+clock(e.start_s)+'</td><td>'+(e.open?'Active':clock(e.end_s))+'</td><td>'+elapsed(e.end_s-e.start_s)+'</td></tr>').join('')+
        '</tbody></table></div>';
    }
    const printerAt=lane=>dateMode && (lane==='Left'||lane==='Right') ?
      queue?.items?.find(r=>r.station==='printer_'+lane.toLowerCase())?.printer : '';
    function caption(lane) {
      const index=lanes.indexOf(lane);
      const alias=dateMode?sim?.example?.current?.printers?.[printerAt(lane)]:['P1','P2'][index];
      return alias && (index===0||index===1)?alias+' · '+lane:names[index]||lane;
    }
    async function read() {
      if (loading) return;
      loading=true;
      lastRead=Date.now();
      try {
        const r=await fetch('/api/planning/workcell-timing',{cache:'no-store'});
        if (!r.ok) throw Error();
        const x=(await r.json()).simulation;
        sim=x?.schema==='ax4lab.workcell_timing.v1' && Object.keys(policies).every(k=>
          Array.isArray(x?.example?.[k]?.events) && x.stats?.[k]?.total_s?.length===3) ? x : null;
        error=false;
      } catch {error=true;}
      loading=false;
      if (!source && sim) source='simulation';
      draw();
    }
    function draw() {
      shell.hidden=!sim && !queue && !error;
      if (shell.hidden) return;
      const active = document.activeElement;
      const focus = shell.contains(active) && (active.dataset.action || active.dataset.field);
      const open = shell.querySelector('.wt-stages')?.open;
      const traceOpen=shell.querySelector('.wt-trace')?.open;
      const y=shell.querySelector('.wt-stages .wt-scroll')?.scrollTop || 0;
      const live = !!queue && (source==='run' || !sim);
      const q=live ? queue : null;
      const dispatch=sim?.example?.agentic?.dispatch;
      const choices={...policies};
      if (dispatch) choices.agentic='ORC timing study';
      if (sim?.stats?.coordinated && sim.example.coordinated?.events) choices.coordinated='ORC integrated';
      else if (policy==='coordinated') policy='current';
      const study=hasStudy(sim?.adaptive)?sim.adaptive:null;
      if (study) choices.adaptive='Adaptive';
      else if (policy==='adaptive') policy='current';
      const adaptive = !live && policy==='adaptive' && study;
      if (!dispatch && policy.startsWith('agent')) policy='current';
      const stats=!live && sim?.stats?.[policy];
      const total=stats?.total_s;
      const title=live ? (q.virtual ? 'Virtual run' : 'Run stages') : 'Simulation';
      let html='<div class="vp-heading"><strong>Workcell schedule</strong><span class="wt-tag">'+esc(title)+'</span>';
      if (queue && sim) html+=control('switch',live?'Compare schedules':'Back to run','Switch between the current run and saved simulation');
      html+=control('toggle',hidden?'Show':'Hide','Toggle workcell schedule')+'</div>';
      if (hidden) {shell.innerHTML=html;return;}
      html+='<div class="wt-body">';
      if (error) html+='<div class="wt-note">Comparison unavailable. '+control('refresh','Retry','Reload comparison')+'</div>';
      if (stats || adaptive) {
        const activePolicy=policy==='agent_sync'?'agentic':policy;
        html+='<div class="wt-options" role="group" aria-label="Compare print release policies">'+Object.entries(choices).map(([k,name])=>
          '<button type="button" data-action="'+k+'" aria-pressed="'+(k===activePolicy)+'"><span>'+name+'</span><b>'+elapsed(k==='adaptive'?study[scenario].medians.total_s[1]:sim.stats[k===activePolicy?policy:k].total_s[1])+'</b></button>').join('')+'</div>';
      }
      if (adaptive) html+=studyPanel(study,scenario,comparison);
      if (stats) {
        html+='<p class="wt-note">Median of '+Number(sim.samples).toLocaleString('en-US')+' runs each · LHS 4 + BO 6 · 2 printers × '+duration(sim.print_s)+' · 1 UTM × '+duration(sim.test_s)+' · Shared robot</p>';
        html+='<div class="wt-metrics">'+fmtMetric('Printer use',stats.printer_pct[1].toFixed(1)+'%')+fmtMetric('UTM use',stats.utm_pct[1].toFixed(1)+'%')+
          fmtMetric('Print wait¹',duration(stats.waiting_for_print_s[1]))+fmtMetric('Time saved',policy==='current'?'Baseline':duration(stats.saved_s[1]))+'</div>';
        if (policy.startsWith('agent')) html+=advisory(dispatch,policy==='agent_sync',traceOpen);
        if (policy==='coordinated') html+='<p class="wt-note">Installed queue replay · ORC consults during transfer. The printer slot opens after the placement check. BO prepares the next proposal in the previous cycle.</p>';
        const pair=sim.measured;
        if (pair?.rolling && pair.coordinated) {
          html+='<p class="wt-note">Recorded virtual bridge · '+esc(pair.model)+' · '+Number(pair.count)+' specimens per run · Device time accelerated</p>'+
            '<div class="wt-metrics">'+fmtMetric('Rolling wall time',elapsed(pair.rolling.wall_s))+
            fmtMetric('ORC wall time',elapsed(pair.coordinated.wall_s))+fmtMetric('Early releases',pair.coordinated.releases)+
            fmtMetric('ORC accepted',pair.coordinated.accepted+' / '+pair.count)+'</div>';
        }
      }
      dateMode=live;
      const now=Date.now()/1000;
      events=live ? liveSpans(q,now) : adaptive ? study[scenario].example[comparison].events : sim?.example?.[policy]?.events || [];
      const forecast=live && projected && !q.hold && q.remaining && q.coordination?.forecast;
      if (forecast) events=events.concat(forecastSpans(forecast,now)).sort((a,b)=>a.start_s-b.start_s);
      if (live) {
        html+='<p class="wt-note">'+Number(q.completed)+' of '+Number(q.limit)+' accepted · '+Number(q.width)+' printers · Agent stage times, including processing</p>';
        html+=runPanel(q,now,projected);
        if (q.coordination) html+=coordination(q.coordination,traceOpen);
        if (q.hold || q.waiting_for) html+='<p class="wt-note">'+esc(q.hold || q.waiting_for.replaceAll('_',' '))+'</p>';
      }
      if (!events.length) {
        shell.innerHTML=html+(live?'<p class="wt-note">Waiting for timestamped stages.</p>':'')+'</div>';
        return;
      }
      lo=live?Math.min(events[0].start_s,now):0;
      hi=events.reduce((end,e)=>Math.max(end,e.end_s),lo+1);
      range=hi-lo;
      if (zoom>=range) zoom=0;
      view=zoom || range;
      offset=Math.max(0,Math.min(offset,range-view));
      const start=lo+offset;
      const end=start+view;
      const menu=windows.filter(([n])=>n<range);
      const numbers=[...new Set(events.map(e=>e.n))].sort((a,b)=>a-b);
      html+='<div class="wt-nav"><select data-field="zoom" aria-label="Visible time range">'+options(menu,zoom)+'</select>'+
        (numbers.length<=150 ? '<select data-field="specimen" aria-label="Find specimen">'+options([['','All specimens'],...numbers.map(n=>[n,'Specimen '+n])],selected??'')+'</select>' :
          '<input data-field="specimen" type="number" aria-label="Find specimen number" placeholder="Specimen ID" min="1" max="'+Number(numbers.at(-1))+'" value="'+(selected||'')+'">');
      if (live && range>DAY) html+='<input type="date" data-field="date" aria-label="Go to date" min="'+dateKey(new Date(lo*1000))+'" max="'+dateKey(new Date(hi*1000))+'" value="'+dateKey(new Date(start*1000))+'">';
      if (zoom) html+=control('previous','‹','Previous interval')+control('next','›','Next interval')+control('end','End','Go to end');
      html+='</div><div class="wt-extent"><span>'+clock(start)+' – '+clock(end)+'</span><span>'+(live?'Local time':'Elapsed')+'</span></div>';
      if (zoom) html+='<input class="wt-seek" type="range" aria-label="Move visible interval" min="0" max="'+(range-view)+'" step="any" value="'+offset+'" data-field="seek">';
      const pixels=Math.max(160,shell.clientWidth-132);
      const ticks=scaleTicks(start,view,Math.max(2,Math.floor(pixels/(view>DAY?97:63))),live);
      const left=t=>100*(t-start)/view;
      const order=lanes.concat([...new Set(events.map(e=>e.lane).filter(l=>!lanes.includes(l)))]);
      html+='<div class="wt-plot"><div class="wt-axis"><div></div><div>'+ticks.map(([v,t])=>left(v)>95?'':'<span style="left:'+left(v)+'%">'+esc(t)+'</span>').join('')+'</div></div>';
      targets=[];
      for (const lane of order) {
        const items=events.filter(e=>e.lane===lane);
        if (!items.length) continue;
        const index=lanes.indexOf(lane);
        html+='<div class="wt-row"><span title="'+esc(printerAt(lane)||caption(lane))+'">'+esc(caption(lane))+'</span><div class="wt-rail wt-color-'+index+'">'+
          ticks.map(([v])=>'<i style="left:'+left(v)+'%"></i>').join('');
        if (forecast && start<=now && end>=now) html+='<i class="wt-now" title="Now" style="left:'+left(now)+'%"></i>';
        for (const group of groups(items,start,view,pixels)) {
          const es=group.events, e=es[0], multi=es.length>1;
          const label=multi?es.length+' stages · '+clock(group.lo)+' – '+clock(group.hi):stamp(e);
          const size=(group.hi-group.lo)/view*100;
          const text=multi?'+'+es.length:e.stage==='waiting'?'Wait':'#'+e.n;
          const css=multi?'group':e.stage==='waiting'?'wait':e.stage==='unload'?'unload':e.stage==='prepare'?'prep':'';
          const dim=selected && !es.some(x=>x.n===selected);
          targets.push(group);
          html+='<button type="button" class="wt-mark '+css+(dim?' dim':'')+(e.open?' running':'')+(e.forecast?' forecast':'')+(e.forecast && e.drift_s>0?' delayed':'')+'" data-target="'+(targets.length-1)+
            '" style="left:'+left(group.lo)+'%;width:'+size+'%" aria-label="'+esc(label)+'" title="'+esc(label)+'">'+(size*pixels/100>27?esc(text):'')+'</button>';
        }
        html+='</div></div>';
      }
      html+='</div><div class="wt-key"><span>Load via scale</span><span class="wt-unload">Retrieval</span>'+
        (targets.some(g=>g.events.length>1)?'<span class="wt-cluster">Grouped · select to zoom</span>':'')+
        (live?'<span class="wt-wait">Pickup wait</span>':'')+
        (forecast?'<span class="wt-future">Forecast</span><span class="wt-late">Delayed</span><span class="wt-current">Now</span>':'')+'</div>';
      const detail=selected ? events.filter(e=>e.n===selected) : events.filter(e=>e.end_s>start && e.start_s<end);
      if (selected) {
        let list=detail.filter(e=>['print','load','test','unload'].includes(e.stage));
        html+='<div class="wt-note wt-focus">#'+selected+' · '+list.map(e=>esc(labels[e.stage])+' '+duration(e.end_s-e.start_s)).join(' · ')+'</div>';
      }
      rows=detail;
      html+='<details class="wt-stages"'+(open?' open':'')+'><summary>Stage times · '+detail.length+'</summary><div class="wt-table"></div></details>';
      if (stats) {
        const first=sim.example[policy].proposals?.[4];
        html+='<p class="wt-note">Matched replay '+(Number(sim.representative)+1)+' · '+duration(hi)+' · P05–P95 '+duration(total[0])+' – '+duration(total[2])+
          '. ¹ Waiting for prints after the first pickup.'+(first?' First BO decision uses '+Number(first.observed)+' results and '+Number(first.pending)+' pending.':'')+
          ' Simulation only. Equipment settings are unchanged.</p>';
      }
      shell.innerHTML=html+'</div>';
      shell.querySelector('.wt-stages').addEventListener('toggle',stageTable);
      if (open) stageTable();
      if (y && open) shell.querySelector('.wt-stages .wt-scroll').scrollTop=y;
      if (focus) shell.querySelector('[data-action="'+focus+'"],[data-field="'+focus+'"]')?.focus({preventScroll:true});
    }
    function center(t) {
      offset=t-lo-(zoom||range)/2;
    }
    shell.addEventListener('change',e=>{
      const {field}=e.target.dataset,v=e.target.value;
      page=0;
      if (field==='scenario' && Object.hasOwn(scenarios,v)) {scenario=v;reset();}
      else if (field==='specimen') {
        selected=Number(v)||null;
        if (!selected) reset();
        else {
          const items=events.filter(x=>x.n===selected);
          if (!items.length) {reset();draw();return;}
          const start=items[0].start_s,end=items.at(-1).end_s;
          zoom=windows.filter(([n])=>n>=end-start).at(-1)?.[0] || 0;
          center((start+end)/2);
        }
      } else if (field==='zoom') {
        const middle=lo+offset+view/2;
        zoom=Number(v);center(middle);
      } else if (field==='seek') offset=Number(v);
      else if (field==='date' && v) {
        zoom=DAY; offset=new Date(v+'T00:00:00').getTime()/1000-lo;
      } else return;
      draw();
    });
    shell.addEventListener('click',e=>{
      const button=e.target.closest('button');
      if (!button) return;
      const {action,target}=button.dataset;
      if (action==='back' || action==='forward') {
        page+=action==='back'?-1:1;
        stageTable();
        shell.querySelector('[data-action="'+action+'"]')?.focus({preventScroll:true});
        return;
      }
      page=0;
      if (action==='forecast') {projected=!projected;reset();}
      else if (action==='comparison0' || action==='comparison1') {comparison=Number(action.at(-1));reset();}
      else if (action && (action==='adaptive' || Object.hasOwn(policies,action) || action==='agentic' || action==='agent_sync' || action==='coordinated')) {policy=action;reset();}
      else if (action==='switch') showSource(dateMode?'simulation':'run');
      else if (action==='toggle') hidden=!hidden;
      else if (action==='refresh') {read();return;}
      else if (action==='previous') offset-=view;
      else if (action==='next') offset+=view;
      else if (action==='end') offset=range-view;
      else if (target!==undefined) {
        const group=targets[Number(target)];
        selected=group.events.length===1 ? group.events[0].n : null;
        if (!selected || view>DAY || (group.hi-group.lo)*shell.clientWidth/view<9) {
          zoom=windows.filter(([n])=>n>=(group.hi-group.lo)*2 && n<view).at(-1)?.[0] || Math.min(900,view);
          center((group.hi+group.lo)/2);
        }
      } else return;
      draw();
    });
    if (window.ResizeObserver) new ResizeObserver(()=>{
      if (!shell.clientWidth || Math.abs(shell.clientWidth-lastWidth)<8) return;
      lastWidth=shell.clientWidth;draw();
    }).observe(shell);
    return {feed,update(state){
      const next=state?.specimen_pipeline || state?.run_metadata?.specimen_pipeline;
      const key=state?.run_id||'';
      const sig=JSON.stringify([key,next?.completed,next?.hold,next?.waiting_for,
        next?.coordination?.forecast?.revision, next?.coordination?.forecast?.at, next?.coordination?.recovery?.at(-1)?.at,
        next?.coordination?.cursor,next?.coordination?.decisions?.at(-1)?.preparation,
        next?.coordination?.decisions?.length,next?.coordination?.agents?.map(j=>[j.status,j.calls]),
        next?.items?.map(r=>[r.ordinal,r.status,r.fabrication_finished,r.stage_times?.length,r.stage_times?.at(-1)?.end]),
        next?.remaining ? Math.floor(Date.now()/15000) : 0]);
      if (signature!==sig) {
        if (session!==key || !!queue!==!!next) {
          session=key;showSource(next?'run':'simulation');
        }
        signature=sig;queue=next;draw();
      }
      if (!loading && Date.now()-lastRead>300000) read();
    }};
  }
  const instances=new WeakMap();
  function mount(host,state) {
    if (!instances.get(host)?.feed?.isConnected) instances.set(host,create(host));
    const view=instances.get(host);
    view.update(state);
    return view.feed;
  }
  document.addEventListener('click',e=>{
    if (e.target.closest('[data-open-schedule]')) {
      document.querySelector('[data-live-view="timeline"]')?.click();
      document.getElementById('live-timeline-detail-panel')?.scrollTo(0,0);
    }
  });
  window.AX4LABWorkcellTiming={mount};
})();
