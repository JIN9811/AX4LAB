const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
function moduleFrom(path){
  return import('data:text/javascript;base64,'+fs.readFileSync(path).toString('base64'));
}
const root='device_bridges/lerobot/providers/rebot/workcell/assets/';
const logic=moduleFrom('web/static/lab_activity.js');
const hud=moduleFrom(root+'hud_data.js');
const playback=moduleFrom('web/static/lab_replay.js');

test('the experiment, concurrent prints and next pickup keep separate identities',async()=>{
  const {mission}=await logic;
  const data={specimen_id:'s1',route:{next_stage:'analysis',next_task:'Compute metrics'},
    agents:{orchestrator:{stage:'equipment',stage_status:'running'}},
    workcell:{next_pickup:2,printers:{printer_right:{ordinal:2,status:'printing',specimen_id:'s2'}}}};
  const m=mission('live',data);
  assert.deepEqual(m.agents.map(a=>a.agent),['equipment','specimen']);
  assert.deepEqual(m.specimens.map(s=>[s.id,s.station]),[['s1','utm'],['s2','printer_right']]);
  assert.equal(m.next.task,'Compute metrics');
  assert.equal(m.pickup.station,'printer_right');
  assert.equal(mission('live',data,{stage:'equipment',paused:true}).phase,'Paused');
  assert.equal(mission('recorded',{agents:data.agents},{stage:'analysis',next:'bo'}).next,null);
  assert.equal(mission('monitor',null,{stage:'equipment'}).agents.length,0);
});
test('replay resolves the next distinct operation and forgets later placements when scrubbing',async()=>{
  const {mission}=await logic, {eventView}=await playback;
  const row={loop:0,specimen_id:'s',side:'right',printer:{station:'printer_left'},
    events:['printer','printer','transfer','measure','remove'].map((operation,i)=>({operation,status:i?'completed':'running'}))};
  const frame=index=>mission('replay',eventView(row,index));
  assert.equal(frame(4).specimens[0].state,'cleared');
  assert.equal(frame(2).specimens[0].station,'utm');
  assert.equal(frame(0).specimens[0].station,'printer_left');
  assert.equal(frame(0).next.agent,'manipulation');
  assert.equal(frame(4).next,null);
});
test('terminal job flags do not count as held, observations expire, and a grasp follows live TCP only',async()=>{
  const {motionSample}=await logic, {spatialFrame}=await hud;
  const previous={available:true,timestamp:111,phase:'DONE',busy:false,held:true,specimen_tracking:{
    enabled:true,frame:'world',state:'searching',observed_at:110,targets:{scale_pan:[.1,.2,.3],table:[null,.1,.2]}}};
  const motion=motionSample(previous);
  assert.equal(motion.held,undefined);
  const input={now:111,layout:{entities:[]},anchors:{},motion};
  assert.deepEqual(spatialFrame(input).mission.detected.map(t=>t.station),['scale']);
  assert.deepEqual(spatialFrame({...input,now:113.5}).mission.detected,[]);
  input.motion=motionSample({...previous,specimen_tracking:{state:'held',link:'left_tcp'}});
  input.layout.entities.push({id:'left_arm'});
  input.anchors.left_arm={position_m:[.1,.22,.31]};
  assert.equal(spatialFrame(input).mission.detected[0].position_m,null);
  input.sample={joints:{names:[1,2,3,4,5,6].map(i=>'left_joint'+i),positions:[0,0,0,0,0,0],timestamp:111}};
  assert.deepEqual(spatialFrame(input).mission.detected[0].position_m,[.1,.22,.31]);
  for(const scope of ['replay','recorded','virtual'])assert.deepEqual(spatialFrame({...input,context:{scope}}).mission.detected,[]);
});
test('screen pins move to the exposed contour and clipped paths skip foreground objects',async()=>{
  const {visibilityMap}=await moduleFrom(root+'hud_layout.js');
  const map=visibilityMap(400,240);
  const paint=(id,x1,x2,z)=>map.paint(id,{min:{x:x1,y:-.65,z},max:{x:x2,y:.65,z:z+.01}},
    [1,0,0,0,0,1,0,0,0,0,1,1,0,0,0,0]);
  paint(1,-.55,.6,1);
  const from={x:30,y:120},target={x:200,y:120};
  const pin=map.pin(1,from,target,[]);
  assert.ok(pin.x<110);
  paint(2,-.32,-.01,.5);
  const shifted=map.pin(1,from,target,[pin],pin);
  assert.ok(shifted.x>190);
  assert.equal(map.owner(shifted.x,shifted.y),1);
  const path=map.leader(from,shifted);
  assert.ok(path && !path.includes('NaN'));
  for(const [,x1,x2] of path.matchAll(/M(\d+) \d+L(\d+) \d+/g))assert.ok(+x2<=75 || +x1>=195);
  map.clear();
  assert.equal(map.pin(1,from,target,[]),null);
});

test('weighing uses the scale reference only after detach and parallel agents stay visible',async()=>{
  const {mission,motionSample}=await logic, {spatialFrame}=await hud;
  const base={timestamp:100,operation:'run',phase:'WEIGH',available:true,busy:true,assigned_side:'right'};
  const m=mission('live',{steps:[{operation:'transfer',status:'running'}]},
    {stage:'manipulation',running:['guardian','manipulation'],phase:'Running'});
  const view=packet=>spatialFrame({now:100,layout:{entities:[{id:'scale'}]},anchors:{scale:{position_m:[0,.12,.5]}},
    motion:motionSample(packet),context:{mission:m}}).mission;
  assert.deepEqual(view(base).agents.map(a=>a.agent),['manipulation','guardian']);
  assert.equal(view(base).agents[0].task,'Weigh');
  assert.equal(view(base).specimens[0].station,'scale');
  assert.equal(view(base).specimens[0].reference,'station');
  assert.notEqual(view({...base,operation:'plan'}).specimens[0].station,'scale');
});
