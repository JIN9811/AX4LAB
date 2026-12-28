// Event replay uses the read-only workcell ledger. Never interpolate a robot pose.
const title = {
  design:'Design', specimen:'Print', printer:'Print', transfer:'Transfer', mass:'Weigh',
  manipulation:'Transfer', vision:'Vision', measure:'Compression', equipment:'Compression',
  remove:'Removal', analysis:'Analysis', knowledge:'Knowledge', bo:'Optimization', guardian:'Review',
};
const name = key => title[key] || String(key || 'Event').replaceAll('_',' ');
const time = value => !Number.isFinite(Date.parse(value)) ? '' :
  new Date(value).toLocaleTimeString('en-GB',{timeZone:'Asia/Seoul'})+' KST';
const shown = (row, key, index) => Number.isInteger(row.evidence_at?.[key]) && row.evidence_at[key]<=index;
const absolute = id => ['left','right'].includes(id) ? id+'_arm' : null;

export function eventView(row, index) {
  const event=row.events[index], op=event.operation;
  const cleared = op==='manipulation' && (event.simulated_clearance ||
    row.events.slice(0,index).some(e=>['equipment','measure'].includes(e.operation) && e.status==='completed'));
  const action=cleared?'Removal':name(op);
  const station=event.station || (['specimen','printer'].includes(op) ? row.printer?.station :
    ['measure','equipment'].includes(op) ? 'utm' : op==='mass' ? 'scale' :
      ['transfer','manipulation','remove'].includes(op) ? absolute(row.side) : null);
  const notes={};
  if (shown(row,'printer',index) && row.printer?.station) notes[row.printer.station]=[row.printer.name];
  if (shown(row,'mass',index) && Number.isFinite(row.mass_g)) notes.scale=[row.mass_g+' g'];
  if (shown(row,'analysis',index) && Number.isFinite(row.metrics?.peak_force_N))
    notes.utm=['Peak '+Number(row.metrics.peak_force_N.toFixed(2))+' N'];
  if (station) notes[station]=[action+' · '+event.status,...(notes[station] || [])];
  const details=[time(event.at),action,String(event.status||'').replaceAll('_',' ')];
  if (['specimen','printer'].includes(op) && shown(row,'printer',index)) details.push(row.printer?.name);
  if (event.reason) details.push(event.reason);
  const tasks={};
  if (shown(row,'printer',index) && row.printer?.station)
    tasks[row.printer.station]={device:row.printer.name,geometry:row.geometry};
  if (shown(row,'mass',index)) tasks.scale={mass_g:row.mass_g};
  if (shown(row,'analysis',index)) tasks.utm={peak_force_N:row.metrics?.peak_force_N,
    full_curve_peak_force_N:row.metrics?.full_curve_peak_force_N};
  if(station) tasks[station]={...tasks[station],action,status:event.status,at:event.at};
  const following=row.events.slice(index+1).find(e=>e.operation!==op);
  const removal=following?.operation==='manipulation' && (following.simulated_clearance ||
    row.events.slice(0,row.events.indexOf(following)).some(e=>['equipment','measure'].includes(e.operation) && e.status==='completed'));
  const next=following && {operation:following.operation,stage:following.stage,action:removal?'Removal':name(following.operation)};
  return {notes,station,action,tasks,cycle:row.loop+1,event,next,steps:row.events.slice(0,index+1),
    specimen_id:row.specimen_id,printer:row.printer?.station,side:row.side,detail:details.filter(Boolean).join(' · ')};
}

export function replay(el, send) {
  const runs=el('history-run'), cycles=el('history-cycle'), slider=el('cursor');
  let record, row, timer, request, runId;
  function pause(){
    clearInterval(timer); timer=null;
    el('play').textContent='Play';
  }
  function seek(i){
    if (!row) return;
    const max=row.events.length-1;
    const index=Math.max(0,Math.min(max,i));
    slider.value=String(index);
    el('previous').disabled=index===0;
    el('next').disabled=index===max;
    el('event-position').textContent=(index+1)+' / '+(max+1);
    const view=eventView(row,index);
    el('event').textContent=view.detail;
    el('progress').href='/static/virtual-lab.html?'+new URLSearchParams({
      run_id:record.run_id,loop:row.loop,step:index,
    })+'#progress';
    const group=el('milestones');
    for (const b of group.children) {
      const active=index>=+b.dataset.start && index<=+b.dataset.end;
      b.classList.toggle('past', index>+b.dataset.end);
      b.setAttribute('aria-pressed',String(active));
      if (active && group.scrollWidth>group.clientWidth)
        group.scrollLeft=b.offsetLeft-group.firstChild.offsetLeft-(group.clientWidth-b.offsetWidth)/2;
    }
    send({...view,run_id:record.run_id});
    if (index===max) pause();
  }
  function select(){
    pause();
    row=record?.cycles.find(c=>String(c.loop)===cycles.value);
    const group=el('milestones');
    group.replaceChildren();
    el('transport').hidden=!row;
    el('progress').hidden=!row;
    el('part').textContent='';
    if (!row) {
      el('event').textContent='No recorded events in this run.';
      send(null);
      return;
    }
    el('part').textContent=[row.source==='virtual'?'Virtual bridge':row.mode,
      row.geometry,row.dimensions_mm?.length ? row.dimensions_mm.join(' × ')+' mm' : ''].filter(Boolean).join(' · ');
    el('part').title=row.specimen_id || '';
    slider.max=String(row.events.length-1);
    let tested=false;
    row.events.forEach((e,i)=>{
      const label=e.operation==='manipulation' && (tested||e.simulated_clearance)?'Removal':name(e.operation);
      if (['equipment','measure'].includes(e.operation) && e.status==='completed') tested=true;
      let b=group.lastElementChild;
      if (!b || b.textContent!==label){
        b=document.createElement('button');
        b.textContent=label;
        b.dataset.start=i;
        b.onclick=()=>{pause();seek(i);};
        group.append(b);
      }
      b.dataset.end=i;
    });
    seek(0);
  }
  async function load(id) {
    pause();
    request?.abort();
    const job=request=new AbortController();
    row=null;
    send(null);
    el('part').textContent='';
    el('transport').hidden=el('progress').hidden=true;
    cycles.replaceChildren();
    el('event').textContent='Loading recorded events…';
    try {
      const url='/api/virtual-lab/progress'+(id?'?run_id='+encodeURIComponent(id):'');
      const response=await fetch(url,{signal:job.signal,cache:'no-store'});
      if (!response.ok) throw Error('No history');
      const data=await response.json();
      if (request!==job) return;
      const ids=[...new Set([data.run_id,...data.available].filter(Boolean))];
      runs.replaceChildren(...ids.map(r=>new Option(r,r)));
      if (!id && runId && runId!==data.run_id && ids.includes(runId)) return load(runId);
      record=data;
      runs.value=data.run_id;
      runs.title=data.run_id || '';
      for(const cycle of data.cycles) if (cycle.events?.length && !cycle.preview)
        cycles.add(new Option('Cycle '+(cycle.loop+1),cycle.loop));
      select();
    }catch (err){
      if (job.signal.aborted) return;
      el('event').textContent='History unavailable. Choose another run or reopen Replay to retry.';
    }
  }
  el('previous').onclick=()=>{pause();seek(+slider.value-1);};
  el('next').onclick=()=>{pause();seek(+slider.value+1);};
  slider.oninput=()=>{pause();seek(+slider.value);};
  function play(){
    if (!row) return;
    if (+slider.value===+slider.max) seek(0);
    el('play').textContent='Pause';
    timer=setInterval(()=>seek(+slider.value+1),1250/Number(el('speed').value));
  }
  el('play').onclick=()=>timer?pause():play();
  el('speed').onchange=()=>{if(timer){pause();play();}};
  cycles.onchange=select;
  runs.onchange=()=>load(runs.value);
  return {
    open(id){runId=id; if(row) seek(+slider.value); else load();},
    close(){pause();request?.abort();},
    pause,
    refresh(){if(row) seek(+slider.value);},
  };
}
