const { test } = require('node:test');
const assert = require('node:assert/strict');
const ui = require('../../web/static/operator_interaction.js');

test('inactive checkpoints can request recovery without reopening stop or idle paths',()=>{
  const snapshot = stage => ({is_running:false,state:{run_id:'a',stage}});
  assert.equal(ui.canRequestResume(snapshot('idle')),false);
  for (const stage of ['complete','design','error']) {
    assert.equal(ui.canRequestResume(snapshot(stage)),true);
  }
  assert.equal(ui.canRequestResume({is_running:true,state:{stage:'design'}}),false);
  assert.equal(ui.canRequestResume({is_running:true,state:{is_paused:true}}),true);
  assert.equal(ui.canRequestResume({is_running:false,state:{stage:'error',safe_stop_requested:true}}),false);
});

test('a captured replay event does not change the controller status',()=>{
  const snapshot={is_running:false,state:{run_id:'a',stage:'complete'}};
  assert.equal(ui.afterEvent(snapshot,{event_type:'replay_event',state:{run_id:'a',is_paused:true}}),snapshot);
});

// Run the workspace's own render functions without connecting any devices.
function workspace(file, context, ...functions) {
  const source = require('node:fs').readFileSync(require.resolve('../../web/static/' + file + '.js'),'utf8');
  for (const name of functions) {
    const start = source.indexOf('function ' + name + '(');
    assert.notEqual(start,-1,name);
    const from = source.slice(start-6,start)==='async ' ? start-6 : start;
    require('node:vm').runInNewContext(source.slice(from, source.indexOf('\n}',start)+2),context);
  }
  return context;
}

test('compact SSE updates from another window reconcile control state and task completion',async()=>{
  const timers=new Map(), reads=[];
  const ctx=workspace('app',{EventSource:class { addEventListener(k,fn){ctx.receive=fn} },
    pushEvent:()=>{},runSnapshot:{is_running:true},runRead:0,TERMINAL_EVENTS:new Set(['run_complete','run_error']),
    setTimeout:fn=>{timers.set(fn,fn);return fn},clearTimeout:fn=>timers.delete(fn),
    refreshRunState:async()=>reads.push('read')},'connectEventStream');
  const flush=async()=>{for (const fn of [...timers.values()]){timers.delete(fn);await fn();}};
  ctx.connectEventStream();
  for(const event_type of ['run_pause','run_resume','run_error','run_complete','replay_empty','run_emergency_stop']){
    const count=reads.length;
    ctx.receive({data:JSON.stringify({run_id:'r',event_type,timestamp_stage:'design'})});
    await flush();
    assert.ok(reads.length>count,event_type);
    if(event_type==='run_complete'){
      const n=reads.length;
      await flush();
      assert.ok(reads.length>n,'final event may precede task completion');
    }
  }
});

test('reject feedback is visible before a stalled refresh and both waits are bounded',async()=>{
  let release;
  const read=new Promise(resolve=>{release=resolve});
  const signals=[];
  const button={textContent:'Start test'};
  const ctx=workspace('app',{modeSelect:{value:'test'},submitting:new Set(),messageVersion:0,
    backendSelect:{},btnGpuClear:{},actionStatus:{dataset:{}},runRead:0,runSnapshot:{},operator:ui,
    syncControls(){},updateIndicators(){},AbortSignal,
    fetch:async(path,options)=>{
      signals.push(options.signal);
      if(options.method==='POST')return {ok:true,json:async()=>({ok:false,message:'Check PLC'})};
      return read;
    }},'refreshRunState','runCommand');
  const pending=ctx.runCommand(button,'/api/run/start');
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(ctx.actionStatus.textContent,/Check PLC/);
  assert.equal(signals.length,2);
  assert.ok(signals.every(s=>s instanceof AbortSignal));
  release({ok:false});
  await pending;
  assert.equal(ctx.submitting.size,0);
});

test('a successful capability check alone cannot enable an incomplete equipment flow',()=>{
  const button={};
  const ctx=workspace('windows_equipment',{btnAgenticRun:button,agenticLiveRunActive:false,
    equipmentRunnerAvailable:true,equipmentSkillFlow:{enabled:true,blocks:[{id:'load'}]},
    equipmentSkillFlowReadiness:{ready:true,blocks:[{block_id:'other',ready:true}]}},
    'equipmentFlowAvailability','syncAgenticRunButton');
  ctx.syncAgenticRunButton();
  assert.ok(button.disabled);
  ctx.equipmentSkillFlowReadiness.blocks[0].block_id='load';
  ctx.syncAgenticRunButton();
  assert.equal(button.disabled,false);
  for (const [available,active] of [[false,false],[true,true]]) {
    ctx.equipmentRunnerAvailable=available;ctx.agenticLiveRunActive=active;
    ctx.syncAgenticRunButton();
    assert.ok(button.disabled);
  }
});

function printerGate(button) {
  return workspace('printer',{btnStartPublish:button,startGateModeDetail:null,printerOperationLockDepth:0,
    fleetReady:true,connectionDirty:false,newInstance:false,
    materialInput:{value:'PLA'},fleetProfileInput:{value:'p1'},lastWritableRemoteDir:'cache',
    lastFleetPayload:{active_profile_id:'p1',available_printers:[
      {profile_id:'p1',enabled:true,verified:true},{profile_id:'p2',enabled:true,verified:true}
    ]},lastHttpArtifactUrl:'a',checkedPublishTarget:''},'activeView','selectedInstance',
    'applyStartPublishBedClearGate','setPublishEvidence','publishTarget','publishCheckPassed');
}

test('printer evidence belongs to the checked file, material and printer only',()=>{
  const button={dataset:{},removeAttribute(){}};
  const ctx=printerGate(button);
  for (const change of [()=>ctx.materialInput.value='ABS',()=>ctx.lastHttpArtifactUrl='b',
                        ()=>{ctx.lastFleetPayload.active_profile_id='p2';ctx.fleetProfileInput.value='p2';}]){
    const before=ctx.publishTarget();
    ctx.setPublishEvidence(true,before);
    assert.equal(button.disabled,false);
    change();
    ctx.applyStartPublishBedClearGate(false);
    assert.ok(button.disabled);
    ctx.setPublishEvidence(true,before);
    assert.ok(button.disabled,'late result');
  }
  assert.equal(ctx.publishCheckPassed({ok:false,ready_to_publish:true}),false);
  assert.equal(ctx.publishCheckPassed({ok:true,ready_to_publish:true}),true);
});

test('publish needs a start signal and bed clearance; neither replaces a pending operation',()=>{
  const button={dataset:{},removeAttribute(key){delete this[key]}};
  const ctx=printerGate(button);
  ctx.applyStartPublishBedClearGate(false);
  assert.ok(button.disabled);
  ctx.setPublishEvidence(true);
  assert.equal(button.disabled,false);
  ctx.applyStartPublishBedClearGate(true);
  assert.ok(button.disabled);
  ctx.printerOperationLockDepth=1;
  ctx.applyStartPublishBedClearGate(false);
  assert.ok(button.disabled);
  ctx.printerOperationLockDepth=0;
  ctx.setPublishEvidence(false);
  assert.ok(button.disabled);
  assert.match(button.title,/gate/i);
});

test('even fresh publish evidence cannot override a pending tab, LAN change, or unverified printer',()=>{
  for (const change of [ctx=>ctx.fleetProfileInput.value='p2',ctx=>ctx.connectionDirty=true,
                        ctx=>ctx.fleetReady=false,ctx=>ctx.newInstance=true,
                        ctx=>ctx.selectedInstance().verified=false,ctx=>ctx.selectedInstance().read_only=true]){
    const button={dataset:{},removeAttribute(){}};
    const ctx=printerGate(button);
    change(ctx);
    ctx.setPublishEvidence(true);
    assert.ok(button.disabled);
  }
});

test('calibration stop stays reachable on uncertain status but not a confirmed stop',()=>{
  const stop={},start={};
  const ctx=workspace('vision_utm_device_bridge',{state:{busy:false},
    el:id=>id.endsWith('-stop')?stop:start},'syncCalibrationControls');
  for(const [status,disabled] of [['running',false],['stopped',true],['error',false]]){
    ctx.state.calibrationStatus=status;ctx.syncCalibrationControls();
    assert.equal(stop.disabled,disabled);
    assert.equal(start.disabled,status==='running');
  }
});

test('unavailable robot status cannot be presented as an empty session list',()=>{
  const ctx=workspace('lerobot',{sessionPillEl:{},lastSessions:[],sessionListKnown:false},
    'isActiveSession','renderSessionBadge');
  ctx.renderSessionBadge({ok:false});
  assert.match(ctx.sessionPillEl.textContent,/unknown|unavailable/i);
  ctx.sessionListKnown=true;
  ctx.renderSessionBadge();
  assert.match(ctx.sessionPillEl.textContent,/no active session/i);
});

test('a successful non-session response does not create or drop a robot session',()=>{
  const badge={};
  const ctx=workspace('lerobot',{sessionPillEl:badge,lastSessions:[],sessionListKnown:true},'isActiveSession','renderSessionBadge');
  ctx.renderSessionBadge({ok:true});
  assert.equal(badge.className,'badge idle');
  ctx.lastSessions=[{session_id:'s1',status:'RUNNING'}];
  ctx.renderSessionBadge({ok:true});
  assert.match(badge.textContent,/s1/);
  ctx.renderSessionBadge({session_id:'s1',status:'STOPPED',ok:true});
  assert.equal(badge.className,'badge idle');
});

test('pause, error and emergency override task liveness; no snapshot is not idle', () => {
  const snapshot = state => ({is_running: true, state});
  assert.equal(ui.runState(snapshot({is_paused:true})), 'PAUSED');
  assert.equal(ui.runState(snapshot({stage:'error',is_paused:true})), 'ERROR');
  assert.equal(ui.runState(snapshot({emergency_stop_requested:true,stage:'error'})), 'E-STOP');
  assert.equal(ui.runState(snapshot({stage:'equipment'})), 'RUNNING');
  assert.equal(ui.runState({is_running:false,state:{stage:'idle'}}), 'IDLE');
  assert.equal(ui.runState({}), 'UNKNOWN');
});

test('a late ordinary event cannot restart a stopped task or clear a pause', () => {
  const idle = {is_running:false,state:{run_id:'a',stage:'complete'}};
  const event = {event_type:'log',state:{run_id:'a'}};
  assert.equal(ui.afterEvent(idle,event).is_running, false);
  const paused = ui.afterEvent({is_running:true,state:{run_id:'a',is_paused:true}},event);
  assert.equal(ui.runState(paused),'PAUSED');
  assert.equal(ui.runState(ui.afterEvent(paused,{event_type:'run_resume',state:{run_id:'a',is_paused:false}})),'RUNNING');
  assert.equal(ui.afterEvent(paused,{event_type:'run_complete',state:{run_id:'older'}}),paused);
});

test('blocked, conflict, malformed and offline actions are not successful requests', async () => {
  const ok = {ok:true,status:200};
  assert.equal(ui.actionError(ok,{ok:true}), '');
  assert.match(ui.actionError(ok,{ok:false,status:'blocked',message:'Check PLC.'}), /Check PLC/);
  assert.match(ui.actionError({ok:false,status:409},{detail:{message:'Dry-run required.'}}),/Dry-run/);
  assert.match(ui.actionError(ok,{status:'busy'}), /busy/i);
  assert.ok(ui.actionError(ok,{}));
  let calls = 0;
  const result = await ui.submit(async () => { calls++; throw Error('secret stack'); });
  assert.match(result.error,/unconfirmed/i);
  assert.doesNotMatch(result.error,/secret stack/);
  assert.equal(calls,1);
});

test('saved profile summaries distinguish physical motion from print-body execution', () => {
  const agents = {specimen:{device_mode:'real'},vision:{device_mode:'virtual'},
    manipulation:{device_mode:'real'},lab_equipment:{device_mode:'real'}};
  const profile = {agents,printer_flow:{print_body:'skip',auto_ejection:true}};
  assert.match(ui.profileSummary(profile),/robot.*UTM.*print skipped.*ejection on/i);
  assert.doesNotMatch(ui.profileSummary(profile),/vision/i);
  assert.match(ui.profileSummary({}),/unknown/i);
});
