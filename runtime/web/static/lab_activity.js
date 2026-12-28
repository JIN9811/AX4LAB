// Run-scoped workflow, independent of camera and station selection.
const roles={printer:'specimen',measure:'equipment',mass:'manipulation',remove:'manipulation',
  transfer:'manipulation',planning:'orchestrator'};
const actions={
  prepare_existing:'Prepare existing specimen',fabrication:'Print specimen',placement_verification:'Verify placement',
  clearance_verification:'Verify clearance',pickup_observation:'Inspect pickup zone',removal:'Remove specimen',
  compression:'Compression test',final_report:'Prepare final report',propose_design:'Propose next design',
  awaiting_observations:'Await measurements',
  design:'Design specimen',specimen:'Prepare specimen',printer:'Print specimen',vision:'Inspect specimen',
  transfer:'Transfer specimen',manipulation:'Transfer specimen',mass:'Weigh specimen',measure:'Compression test',
  equipment:'Compression test',remove:'Remove specimen',analysis:'Analyze results',knowledge:'Record findings',
  bo:'Optimize next design',guardian:'Review cycle',orchestrator:'Coordinate experiment',complete:'Finish run',
};
const role=op=>roles[op] || op;
const pretty=s=>String(s||'').replaceAll('_',' ').replace(/^./,c=>c.toUpperCase());
const station=id=>({utm_platen:'utm',scale_pan:'scale'})[id] || id;
const printers=['printer_left','printer_right'];
const label=(op,task)=>task && task!==op && !/[^\x20-\x7e]/.test(task) ? actions[task]||pretty(task) : actions[op]||pretty(op);

// A log describes the last process station, not an optical measurement.
// Reconstruct from the prefix only so seeking backward removes future placements.
export function stepLocation(events,printer,side) {
  let at=null,tested=false;
  for(const e of events){
    const op=e.operation, done=e.status==='completed';
    const removal=op==='remove' || op==='manipulation' && (tested || e.simulated_clearance);
    if(e.released || removal && done) at={state:'cleared'};
    else if(removal) at={state:'removing',station:'utm'};
    else if(['printer','specimen'].includes(op)) {
      const id=station(e.station || printer);
      at=printers.includes(id)?{state:done?'printed':'assigned',station:id}:null;
    } else if(['transfer','manipulation'].includes(op)){
      at=done && op==='transfer'?{state:'placed',station:'utm'}:
        {state:'transfer',station:['left','right'].includes(side)?side+'_arm':null};
    } else if(op==='mass') at={state:'weighing',station:'scale'};
    else if(['measure','equipment'].includes(op)) {
      at={state:'test',station:'utm'};
      if(done)tested=true;
    }
    if(at)at.source='ledger';
  }
  return at;
}

export function mission(scope,data,live){
  if(scope==='replay') {
    if(!data)return {phase:'Replay',agents:[],specimens:[]};
    const {event:e,next,steps,printer,side,specimen_id:id}=data;
    const at=stepLocation(steps,printer,side);
    return {phase:pretty(e.status),agents:[{agent:role(e.stage || e.operation),task:e.operation==='manipulation'?data.action:label(e.operation),status:e.status}],
      specimens:at?[{id,...at}]:[],specimen_id:id,
      next:next?{agent:role(next.stage || next.operation),task:next.operation==='manipulation'?next.action:label(next.operation),source:'replay'}:null};
  }
  const active=scope==='live' || scope==='virtual';
  const context=active?live:null, a=data?.agents || {}, q=data?.workcell;
  const stage=context?.stage || a.orchestrator?.stage;
  const phase=context?.paused?'Paused':context?.phase || pretty(a.orchestrator?.stage_status) || 'Idle';
  const id=context?.specimen_id || data?.specimen_id || null;
  const result={phase,agents:[],specimens:[],specimen_id:id,next:null};
  if(!stage || stage==='idle' || ['error','stopped','failed','complete','safe_stop','emergency_stopped'].includes(stage))return result;
  const events=data?.steps || [], last=events.at(-1);
  const op=context?.printing?'printer':context?.operation || (last?.stage===stage && last.operation) || stage;
  const owner=context?.printing?'specimen':role(stage);
  const route=data?.route || {};
  const purpose=op===stage || (op==='transfer' && stage==='manipulation')?route.task:null;
  const step=context?.step || label(op,purpose);
  const status=active?phase:last?.status || 'recorded';
  const printer=a.specimen?.station || context?.station;
  const side=a.manipulation?.side;
  const current={agent:owner,task:step,status};
  if(owner==='specimen' && printers.includes(printer))current.station=printer;
  if(owner==='equipment')current.station='utm';
  if(owner==='manipulation' && ['left','right'].includes(side))current.station=side+'_arm';
  result.agents.push(current);
  let at=stepLocation(events,printer,side);
  if(active && context?.placement && !['cleared','removing'].includes(at?.state)) at={station:'utm',state:'placed',source:'receipt'};
  if(active && !context?.step && owner==='equipment') at={station:'utm',state:'test',source:'workflow'};
  if(active && owner==='specimen' && printers.includes(printer))
    at={station:printer,state:'assigned',source:'workflow'};
  if(at)result.specimens.push({...at,id});
  if(!active)return result;
  for(const other of context?.running || []){
    if(other!==stage && other!==owner && actions[other])
      result.agents.push({agent:other,task:label(other),status:phase});
  }
  for(const [place,r] of Object.entries(q?.printers || {})){
    if(!printers.includes(place) || r.status==='testing')continue;
    if(r.status==='printing' && !result.agents.some(x=>x.station===place)) {
      const job={agent:'specimen',task:'Print #'+r.ordinal,station:place,status:r.status};
      const pending=result.agents.find(x=>x.agent==='specimen' && !x.station);
      if(pending)Object.assign(pending,job);
      else result.agents.push(job);
    }
    if(['printing','printed','ready'].includes(r.status) && !result.specimens.some(s=>s.station===place))
      result.specimens.push({station:place,id:r.specimen_id,ordinal:r.ordinal,state:r.status,source:'queue'});
  }
  const next=context?.next || route.next_stage;
  if(next && next!==stage)
    result.next={agent:role(next),task:label(next,next===route.next_stage?route.next_task:null),source:'orc'};
  if(q?.next_pickup!=null && !q.hold){
    const place=Object.keys(q.printers||{}).find(k=>q.printers[k].ordinal===q.next_pickup);
    result.pickup={agent:'manipulation',task:'Pick up #'+q.next_pickup,station:place,source:'schedule'};
    result.next??=result.pickup;
  }
  return result;
}

// Discard terminal job fields. The heartbeat can refer to a completed transfer
// long after the specimen was removed. Only fresh tracking reports are retained.
export function motionSample(packet){
  if(!packet?.available || packet.unknown || !Number.isFinite(packet.timestamp))return null;
  const t=packet.specimen_tracking;
  const sample={timestamp:packet.timestamp,tracking:t?.state,targets:[]};
  if(t?.state==='held' && ['left_tcp','right_tcp'].includes(t.link))sample.held=t.link.replace('_tcp','_arm');
  if(t?.state==='searching' && t.enabled && t.frame==='world' && Number.isFinite(t.observed_at)){
    sample.observed_at=t.observed_at;
    for(const [surface,position] of Object.entries(t.targets||{})){
      if(![...printers,'utm_platen','scale_pan','table'].includes(surface) ||
          !Array.isArray(position) || position.length!==3 || !position.every(Number.isFinite))continue;
      sample.targets.push({station:station(surface),position_m:position,sampled_at:t.observed_at,
        state:'observed',source:'d555'});
    }
  }
  if(packet.busy && packet.phase && !['DONE','FAILED','CANCELED','IDLE','PLANNED','RECOVERY_REQUIRED'].includes(packet.phase)){
    const side=packet.assigned_side || packet.side;
    if(packet.operation==='run' && ['SCALE_RETREAT','WEIGH','WEIGH_MEASURED','WEIGH_UNAVAILABLE','SCALE_REGRASP'].includes(packet.phase))
      sample.onScale=true;
    sample.action={agent:'manipulation',status:packet.operation==='plan'?'Planning':'Running',
      task:pretty(packet.phase.toLowerCase()),station:['left','right'].includes(side)?side+'_arm':null,
      source:'mtc',destination:station(packet.destination)};
  }
  return sample;
}
