const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const root = 'device_bridges/lerobot/providers/rebot/workcell/assets/';
const asModule = source=>'data:text/javascript;base64,'+Buffer.from(source).toString('base64');
const data = asModule(fs.readFileSync(root+'hud_data.js'));
const hud = import(data);
const panel = import(asModule(fs.readFileSync(root+'hud_panel.js','utf8').replace('./hud_data.js',data)));

function fixture(){
  const ids=['printer_left','printer_right','left_arm','right_arm','scale','utm'];
  const names=['left_joint2','left_joint1','left_joint3','left_joint4','left_joint5','left_joint6'];
  const layout={revision:51,bed_revision:36,entities:ids.map(id=>({id,state:{bed_down_mm:255}}))};
  const anchors=Object.fromEntries(ids.map(id=>[id,{part:id,position_m:[0,0,.3],quaternion_xyzw:[0,0,0,1]}]));
  const signals={timestamp:100,stations:{
    printer_left:{state:'RUNNING',nozzle_c:214,sampled_at:99,ttl_s:15,state_at:95,progress_percent:83},
    printer_right:{state:'IDLE',nozzle_c:28,sampled_at:98,ttl_s:15,state_at:98},
    scale:{state:'connected'},
    utm:{state:'connected',ttl_s:2,sampled_at:100,profile_id:'press',
      channels:{load:{value:0,unit:'kgf'},disp1:{value:-17.2,unit:'mm'}}},
  }};
  const sample={joints:{timestamp:99,names,positions:[Math.PI/2,0,0,0,0,0]},utm:{profile_id:'press'}};
  return {layout,anchors,signals,sample,now:100};
}
test('a frame carries world references, native units and distinct device associations',async()=>{
  const {spatialFrame}=await hud;
  const frame=spatialFrame(fixture());
  const rows=frame.stations;
  assert.equal(frame.frame,'world');
  assert.equal(frame.bed_revision,36);
  assert.equal(rows.left_arm.metrics.j2.value,90);
  assert.ok(rows.left_arm.live && !rows.right_arm.live);
  assert.equal(rows.printer_left.metrics.nozzle_c.value,214);
  assert.equal(rows.printer_right.metrics.nozzle_c.value,28);
  assert.equal(rows.printer_right.metrics.progress,undefined);
  assert.equal(rows.scale.metrics.weight,undefined);
  assert.equal(rows.scale.state,'waiting');
  assert.equal(rows.utm.metrics.load.value,0);
  assert.equal(rows.utm.metrics.load.unit,'kgf');
  assert.equal(rows.utm.metrics.disp1.value,-17.2);
});
test('stale values remain labeled, profile conflicts and archived worlds never inherit signals',async()=>{
  const {spatialFrame}=await hud;
  const input=fixture();
  const rows=spatialFrame({...input,now:150}).stations;
  assert.equal(rows.left_arm.state,'stale');
  assert.equal(rows.utm.metrics.load.source,'last_sample');
  assert.equal(rows.printer_left.metrics.progress.source,'last_sample');
  input.sample.utm.profile_id='other';
  assert.equal(spatialFrame(input).stations.utm.metrics.load,undefined);
  for(const scope of ['recorded','virtual','replay']){
    const view=spatialFrame({...input,context:{scope,tasks:{scale:{mass_g:12.3}}}});
    assert.equal(view.stations.scale.metrics.cycle_mass.value,12.3);
    for(const station of Object.values(view.stations)){
      assert.equal(station.live,false);
      assert.ok(Object.values(station.metrics).every(metric=>metric.source==='cycle'));
    }
  }
});
test('subscribers cannot mutate another renderer and can unsubscribe',async()=>{
  const {spatialFeed,spatialFrame}=await hud;
  const stream=spatialFeed();
  let calls=0;
  const unsubscribe=stream.api.subscribe(frame=>{calls++;frame.stations.utm.anchor.position_m[0]=10;});
  stream.publish(spatialFrame(fixture()));
  assert.equal(stream.api.getSnapshot().stations.utm.anchor.position_m[0],0);
  unsubscribe();stream.publish(spatialFrame(fixture()));
  assert.equal(calls,1);
});
test('history stays bounded, skips repeats and resets for replay',async()=>{
  const {recordTrace}=await panel;
  const history=[];
  const station={live:true,kind:'arm',metrics:{j2:{value:0,unit:'deg',source:'joint_state'}}};
  for(let i=0;i<2000;i++){
    const timestamp=100+i*.25;
    station.metrics.j2.sampled_at=timestamp;
    recordTrace(station,history,{timestamp});
    recordTrace(station,history,{timestamp});
  }
  assert.equal(history.length,241);
  recordTrace(station,history,{scope:'replay'});
  assert.equal(history.length,0);
});
