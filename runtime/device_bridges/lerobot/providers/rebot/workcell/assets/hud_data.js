// Renderer-independent, read-only station projection. All transforms are in
// the AX4LAB world frame. Consumers own their world-to-display registration.
export const stationKinds = {
  printer_left:'printer', printer_right:'printer', left_arm:'arm', right_arm:'arm', utm:'utm', scale:'scale',
};
export const isArchive = scope => ['recorded','virtual','replay'].includes(scope);
const valid = Number.isFinite;
const fresh = (now,at,ttl) => valid(at) && now>=at-1 && now-at<=ttl;
const owners = {printer:'specimen',arm:'manipulation',utm:'equipment',scale:'analysis'};
function add(row,key,value,unit,source,at=null) {
  if(valid(value)) row.metrics[key]={value,unit,source,sampled_at:at};
}
function physical(row,entity,sample,signals,tracking,now) {
  const {id,kind}=row;
  let device=signals?.stations?.[id];
  if(kind==='utm' && sample?.utm?.profile_id && sample.utm.profile_id!==device?.profile_id) device=null;
  const d=device || {};
  const at=d.sampled_at;
  const current=fresh(now,at,d.ttl_s) && !d.stale;
  const online=fresh(now,signals?.timestamp,4);
  row.sampled_at=at ?? null;
  row.link=online ? d.state : 'unavailable';
  if (kind==='arm') {
    const j=sample?.joints, prefix=id.split('_')[0]+'_';
    row.sampled_at=j?.timestamp ?? null;
    let complete=true;
    for(let i=1;i<=6;i++){
      const q=j?.positions?.[j.names?.indexOf(prefix+'joint'+i)];
      if(!valid(q)) complete=false;
      add(row,'j'+i,q*180/Math.PI,'deg','joint_state',row.sampled_at);
    }
    for(let i=1;i<=2;i++){
      const q=j?.positions?.[j.names?.indexOf(prefix+'gripper_joint'+i)];
      add(row,'jaw'+i,q*1000,'mm','joint_state',row.sampled_at);
    }
    row.live=complete && fresh(now,row.sampled_at,2);
    row.link=row.live?'streaming':'unavailable';
    row.state=row.live?'tracking':row.sampled_at?'stale':'no_signal';
  } else if(kind==='printer') {
    const tracked=tracking?.[id]?.state==='tracking';
    row.tracking=tracked?'tracking':'holding';
    add(row,'bed_z',342.2-entity.state?.bed_down_mm,'mm',tracked?'d555':'layout');
    row.device=d.label;
    const reportFresh=online && current;
    const stateFresh=reportFresh && fresh(now,d.state_at,d.ttl_s);
    row.live=stateFresh;
    row.state=d.fault && row.live?'fault':stateFresh?String(d.state).toLowerCase():at?'stale':d.state||'model';
    row.link=row.live?'connected':at?'stale':d.state||'pending';
    const temperatureSource=reportFresh?'mqtt':'last_sample';
    for(const key of ['nozzle_c','bed_c','chamber_c','nozzle_target_c','bed_target_c'])
      add(row,key,d[key],'°C',temperatureSource,at);
    const jobSource=stateFresh?'mqtt':'last_sample';
    row.job=d.job;
    add(row,'progress',d.progress_percent,'%',jobSource,d.state_at);
    add(row,'layer',d.current_layer,'',jobSource,d.state_at);
    add(row,'layers',d.total_layers,'',jobSource,d.state_at);
    add(row,'remaining',d.remaining_min,'min',jobSource,d.state_at);
  } else {
    row.live=online && current && d.state==='connected';
    row.state=row.live?'receiving':at?'stale':row.link==='connected'?'waiting':row.link||'model';
    if (row.live || (d.state==='connected' && at)) {
      row.quality=d.quality;
      row.stable=d.stable;
      for(const [key,channel] of Object.entries(d.channels||{}))
        add(row,key,channel.value,channel.unit,row.live?'serial':'last_sample',at);
    }
    if(kind==='utm'){
      const u=sample?.utm;
      const serial=u?.gap_source==='serial' && u.serial_connected && fresh(now,u.serial_received_at,2);
      add(row,'gap',u?.gap_mm,'mm',serial?'serial':u?.gap_source==='serial'?'last_sample':'layout',u?.serial_received_at);
      for(const key of ['lower','upper']) add(row,key+'_z',u?.contacts?.[key]?.[2]*1000,'mm','model');
      if(!device && serial) { row.live=true; row.sampled_at=u.serial_received_at; row.state='receiving'; }
    } else {
      add(row,'pan_z',sample?.scale?.pan_surface_estimated?.[2]*1000,'mm','model');
    }
  }
}

// Physical observations are independent from the run ledger. Never attach
// an experiment ID to an anonymous visual candidate or a manual MTC action.
function workflow(context,motion,stations,archived,now) {
  const base=context.mission || {phase:'Idle',agents:[],specimens:[],next:null};
  const agents=[...base.agents], specimens=base.specimens.map(s=>({...s}));
  const m=!archived && fresh(now,motion?.timestamp,3)?motion:null;
  if(m?.action) {
    const index=agents.findIndex(a=>a.agent==='manipulation');
    if(index<0)agents.push(m.action);
    else agents[index]={...agents[index],...m.action,status:agents[index].status};
  }
  const detected=(m?.targets||[]).filter(t=>fresh(now,t.sampled_at,3));
  if(m?.held){
    const anchor=stations[m.held]?.anchor;
    detected.unshift({station:m.held,state:'held',source:'mtc',sampled_at:m.timestamp,
      position_m:anchor?.source==='fk'?anchor.position_m:null,reference:'tcp'});
  }
  if(m?.onScale && !m.held) {
    // These phases follow MTC's detach step. The scale center is only
    // a station reference, even when a fresh weight is available.
    const previous=specimens.findIndex(s=>s.state==='transfer' || s.station==='scale');
    if(previous>=0)specimens.splice(previous,1);
    specimens.unshift({source:'mtc',station:'scale',state:'weighing',sampled_at:m.timestamp});
  }
  for(const item of specimens) {
    const row=stations[item.station];
    if(!row)continue;
    const point=item.station==='utm'?row.anchor.support_m:row.anchor.position_m;
    item.position_m=point || null;
    item.reference='station';
  }
  const tracking=m?.tracking==='searching' && !fresh(now,m.observed_at,3)?'waiting_for_frame':m?.tracking;
  return {...base,agents,specimens,detected,tracking:tracking || null};
}

export function spatialFrame({layout,anchors,sample,signals,motion,tracking,context={},now=Date.now()/1000}) {
  const scope=context.scope || 'monitor', archived=isArchive(scope);
  const stations={};
  for(const entity of layout.entities) {
    const id=entity.id, kind=stationKinds[id];
    if(!kind || !anchors[id]) continue;
    const activity=context.activity?.[id] || {};
    const task=context.tasks?.[id] || {};
    const row=stations[id]={id,kind,owner:owners[kind],anchor:anchors[id],metrics:{},live:false,
      state:scope,task,running:!!activity.running,highlight:context.station===id,
      notes:(context.notes?.[id]||[]).filter(Boolean),sampled_at:null};
    if(!archived) physical(row,entity,sample,signals,tracking,now);
    // Anchor freshness is independent of the device link. A printer can
    // report temperatures while its bed estimate is held by the camera.
    const poseSource=kind==='arm'?(row.live?'fk':row.sampled_at?'held':'model'):
      kind==='printer'?(row.tracking==='tracking'?'d555':'held'):
      kind==='utm'?row.metrics.gap?.source:'model';
    row.anchor={...row.anchor,source:archived?'model':poseSource||'model',
      sampled_at:archived?null:kind==='arm'?row.sampled_at:kind==='utm'?row.metrics.gap?.sampled_at??null:null};
    add(row,'cycle_progress',activity.percent,'%','cycle');
    if(id==='scale') add(row,'cycle_mass',task.mass_g,'g','cycle');
    if(id==='utm') {
      add(row,'peak',task.peak_force_N,'N','cycle');
      add(row,'full_peak',task.full_curve_peak_force_N,'N','cycle');
    }
  }
  return {schema:'ax4lab.spatial-hud.v1',frame:'world',up_axis:'Z',handedness:'right',
    placement_calibrated:layout.placement_calibrated===true,
    timestamp:now,layout_revision:layout.revision,bed_revision:layout.bed_revision??0,
    scope,run_id:context.run_id??null,cycle:context.cycle??null,stations,
    mission:workflow(context,motion,stations,archived,now)};
}

// A copy per listener keeps UI state and other renderers isolated. Never tie
// sampling to the headset's render rate or accumulate an unbounded event log.
export function spatialFeed() {
  let latest=null;
  const listeners=new Set();
  function notify(fn){
    try { fn(structuredClone(latest)); } catch(error){console.warn('HUD listener',error);}
  }
  return {
    publish(value){latest=value;listeners.forEach(notify);},
    api:Object.freeze({
      getSnapshot:()=>structuredClone(latest),
      subscribe(fn){
        if(typeof fn!=='function') throw new TypeError('Expected a snapshot listener');
        listeners.add(fn);
        if(latest) notify(fn);
        return ()=>listeners.delete(fn);
      },
    }),
  };
}
