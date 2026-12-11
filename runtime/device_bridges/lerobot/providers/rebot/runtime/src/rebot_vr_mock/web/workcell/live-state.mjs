/** Pure validation shared by polling and tests. Radians / metres match URDF. */
export function robotPose(snapshot, home) {
  const positions={...home}, states={};
  for(const side of ['left','right']) {
    const arm=snapshot?.arms?.[side], values=arm?.joints;
    const names=Array.from({length:6},(_,i)=>`${side}_joint${i+1}`);
    const valid=arm?.state==='connected' && names.every(n=>Number.isFinite(values?.[n]));
    states[side]=valid?'connected':'disconnected';
    if(valid) for(const name of Object.keys(home)) {
      if(name.startsWith(side+'_') && Number.isFinite(values[name])) positions[name]=values[name];
    }
  }
  return {positions,states};
}

export function serialFresh(snapshot) {
  return snapshot?.state==='connected' && snapshot.stale===false
    && Number.isFinite(snapshot.age_s) && snapshot.age_s>=0
    && snapshot.measurement?.valid===true && snapshot.measurement.checksum_valid===true;
}

// Workcell contact calibration: 367 mm gap at |DISP2| = 314.46 mm.
// Confirmed against the received QM frame on 2026-11-09; never auto-zero on connect.
export const QM100T_REFERENCE=Object.freeze({channel:'disp2',referenceAbsMm:314.46,referenceGapMm:367});

export function serialGap(snapshot, calibration=QM100T_REFERENCE) {
  if(!serialFresh(snapshot) || !['disp1','disp2'].includes(calibration?.channel)) return null;
  const {channel,referenceAbsMm,referenceGapMm}=calibration;
  const m=snapshot.measurement, displacement=m.values?.[channel];
  if(m.units?.[channel]!=='mm' || ![displacement,referenceAbsMm,referenceGapMm].every(Number.isFinite)
    || referenceAbsMm<0 || referenceGapMm<0) return null;
  const gap=referenceGapMm-(Math.abs(displacement)-referenceAbsMm);
  return gap>=0 && gap<=740 ? gap : null;
}
