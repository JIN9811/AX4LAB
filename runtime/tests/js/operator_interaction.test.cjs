const { test } = require('node:test');
const assert = require('node:assert/strict');
const ui = require('../../web/static/operator_interaction.js');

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
