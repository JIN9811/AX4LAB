import test from 'node:test';
import assert from 'node:assert/strict';
import {robotPose,serialGap} from '../src/rebot_vr_mock/web/workcell/live-state.mjs';
const home=Object.fromEntries(['left','right'].flatMap(s=>Array.from({length:6},(_,i)=>[`${s}_joint${i+1}`,0])));
test('each unavailable arm returns to home and finite measured radians are preserved',()=>{
 const joints=Object.fromEntries(Object.keys(home).filter(n=>n.startsWith('left_')).map(n=>[n,.5]));
 const r=robotPose({arms:{left:{state:'connected',joints}}},home);
 assert.equal(r.positions.left_joint2,.5);assert.equal(r.positions.right_joint2,0);
 joints.left_joint1=NaN;assert.equal(robotPose({arms:{left:{state:'connected',joints}}},home).positions.left_joint2,0);
 assert.deepEqual(robotPose(null,home).positions,home);
});
const sample={state:'connected',stale:false,age_s:.1,measurement:{valid:true,checksum_valid:true,values:{disp1:-687.8},units:{disp1:'mm'}}};
const cal={channel:'disp1',referenceAbsMm:677.8,referenceGapMm:30};
test('installed QM100T uses absolute DISP2 against the measured 367 mm reference',()=>{
 const snapshot={state:'connected',stale:false,age_s:.02,measurement:{valid:true,checksum_valid:true,
   values:{load:0,disp1:1.93,disp2:314.46,pot:0,load_range:2000},
   units:{load:'kgf',disp1:'mm',disp2:'mm',pot:'mm',load_range:'kgf'}}};
 for(const [displacement,want] of [[314.46,367],[-314.46,367],[324.46,357],[304.46,377],[682.46,null]]){
   snapshot.measurement.values.disp2=displacement;
   assert.equal(serialGap(snapshot),want);
 }
 snapshot.measurement.values.disp2=314.46;
 assert.equal(serialGap({...snapshot,stale:true}),null);
 assert.equal(serialGap({...snapshot,measurement:{...snapshot.measurement,checksum_valid:false}}),null);
});
test('absolute downward displacement reduces gap and uncalibrated never moves',()=>{
 assert.ok(Math.abs(serialGap(sample,cal)-20)<1e-8);
 assert.equal(serialGap(sample,{...cal,referenceAbsMm:null}),null);
 assert.equal(serialGap({...sample,stale:true},cal),null);
 assert.equal(serialGap({...sample,state:'disconnected'},cal),null);
 assert.equal(serialGap({...sample,measurement:{...sample.measurement,checksum_valid:false}},cal),null);
 assert.equal(serialGap({...sample,measurement:{...sample.measurement,units:{disp1:'inch'}}},cal),null);
 assert.equal(serialGap(sample,{...cal,referenceGapMm:0}),null);
});
