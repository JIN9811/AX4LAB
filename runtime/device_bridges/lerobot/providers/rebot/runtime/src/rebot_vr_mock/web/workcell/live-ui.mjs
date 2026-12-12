import {robotPose,serialFresh,serialGap,QM100T_REFERENCE} from './live-state.mjs';
const $=id=>document.getElementById(id);
const emptyCalibration=()=>({...QM100T_REFERENCE,referenceAbsMm:null});
const stored=(key,fallback)=>{try{return JSON.parse(localStorage.getItem(key))??fallback;}catch{return fallback;}};
const save=(key,value)=>{try{localStorage.setItem(key,JSON.stringify(value));}catch{}};
async function get(url) {
  const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(1500)});
  if(!response.ok) throw Error('수신 경로 응답 없음');
  return response.json();
}
export function startLive({robot,home,setGap}) {
  $('calibration-reference').textContent=`기본 실측 기준 |DISP2| ${QM100T_REFERENCE.referenceAbsMm} mm에서 간격 ${QM100T_REFERENCE.referenceGapMm} mm. 변위 절댓값이 증가하면 간격이 줄어듭니다. 변경한 보정값은 이 브라우저의 선택한 프로필에 저장됩니다.`;
  let profile='', calibration={...QM100T_REFERENCE}, enabled=true, epoch=0;
  let requestedProfile=new URLSearchParams(location.search).get('profile_id')||'';
  let robotReceipt=0,robotAge=0,lastProfiles=0,serialData=null;
  const active=()=>enabled && !document.hidden;
  const calKey=()=>`workcell.qm.calibration.v1.${profile}`;
  function homePose(){robot.setPose(home);$('robot-left').textContent='왼팔 · 홈';$('robot-right').textContent='오른팔 · 홈';}
  function serialInactive(label){serialData=null;$('serial-state').textContent=label;$('serial-values').textContent='Load — · DISP1 — · DISP2 —';$('gap').disabled=false;}
  function loadCalibration(){
    calibration=stored(calKey(),{...QM100T_REFERENCE});
    if(calibration.channel==='disp2'&&calibration.referenceAbsMm===677.8&&calibration.referenceGapMm===30){
      calibration={...QM100T_REFERENCE};save(calKey(),calibration);
    }
    $('channel').value=calibration.channel==='disp2'?'disp2':'disp1';
    $('reference-abs').value=Number.isFinite(calibration.referenceAbsMm)?calibration.referenceAbsMm:'';
    $('reference-gap').value=Number.isFinite(calibration.referenceGapMm)?calibration.referenceGapMm:QM100T_REFERENCE.referenceGapMm;
    $('calibration-state').textContent=Number.isFinite(calibration.referenceAbsMm)?'이 프로필의 보정값 적용 중':'기준값을 입력하면 압축판 위치에 반영됩니다.';
  }
  function applySerial(data){
    serialData=data;
    if(!serialFresh(data)){serialInactive(data?.state==='connected'?'시리얼 · 유효한 수신 대기':'시리얼 · 연결 대기');return;}
    const m=data.measurement;
    $('serial-values').textContent=['load','disp1','disp2'].map(k=>`${k.toUpperCase()} ${Number.isFinite(m.values?.[k])?m.values[k]:'—'} ${m.units?.[k]||''}`).join(' · ');
    const mm=serialGap(data,calibration);
    $('gap').disabled=mm!==null;
    $('serial-state').textContent=mm!==null?'시리얼 · 위치 반영 중':Number.isFinite(calibration.referenceAbsMm)?'시리얼 · 수신 중 / 보정·범위 확인':'시리얼 · 수신 중 / 보정 필요';
    if(mm!==null)setGap(mm);
  }
  function choose(id){profile=id;epoch++;save('workcell.qm.profile',id);loadCalibration();serialInactive(id?'시리얼 · 수신 대기':'시리얼 · 프로필 선택');
    $('back-serial').href='http://127.0.0.1:7861/serial?'+new URLSearchParams({module_id:'qm_indicator',...(id?{profile_id:id}:{})});}
  $('profile').onchange=e=>{requestedProfile='';choose(e.target.value);};
  $('live').onchange=e=>{enabled=e.target.checked;epoch++;if(!enabled){homePose();serialInactive('시리얼 · 표시 일시정지');}};
  document.addEventListener('visibilitychange',()=>{epoch++;if(document.hidden){homePose();serialInactive('시리얼 · 표시 일시정지');}});
  $('calibration').onsubmit=e=>{
    e.preventDefault();if(!profile)return;
    const abs=$('reference-abs').value.trim(),ref=$('reference-gap').value.trim();
    if(!abs || !ref)return;
    const next={channel:$('channel').value,referenceAbsMm:Number(abs),referenceGapMm:Number(ref)};
    if(![next.referenceAbsMm,next.referenceGapMm].every(Number.isFinite)||next.referenceAbsMm<0||next.referenceGapMm<0||next.referenceGapMm>740)return;
    calibration=next;save(calKey(),next);loadCalibration();if(serialData)applySerial(serialData);
  };
  $('clear-calibration').onclick=()=>{calibration=emptyCalibration();save(calKey(),calibration);loadCalibration();if(serialData)applySerial(serialData);};
  $('restore-calibration').onclick=()=>{calibration={...QM100T_REFERENCE};save(calKey(),calibration);loadCalibration();if(serialData)applySerial(serialData);};
  async function profiles(){
    lastProfiles=performance.now();const data=await get('/api/serial/profiles');
    const selected=profile||requestedProfile||stored('workcell.qm.profile','');
    const list=data.profiles||[];const select=$('profile');select.replaceChildren(new Option('QM100T 프로필 선택',''));
    for(const p of list)select.add(new Option(p.name,p.id));
    // A deep link must never silently bind a different device profile.
    const next=list.some(p=>p.id===selected)?selected:requestedProfile?'':list.length===1?list[0].id:'';
    select.value=next;if(next!==profile)choose(next);
  }
  async function pollRobot(){
    if(active()){
      const generation=epoch;
      try{
        const data=await get('/api/robot');
        if(generation===epoch && active()){
          robotReceipt=performance.now();robotAge=data.age_s??Infinity;
          const pose=robotPose(data,home);robot.setPose(pose.positions);
          for(const [s,label] of [['left','왼팔'],['right','오른팔']]) $( 'robot-'+s).textContent=label+(pose.states[s]==='connected'?' · 실측 반영':' · 홈');
        }
      }catch{if(generation===epoch)homePose();}
    }
    setTimeout(pollRobot,100);
  }
  async function pollSerial(){
    const started=performance.now();
    if(active()){
      let generation=epoch;
      try{
        if(performance.now()-lastProfiles>5000 || !lastProfiles){await profiles();generation=epoch;}
        if(profile){const data=await get('/api/serial/latest?profile_id='+encodeURIComponent(profile));if(generation===epoch&&active())applySerial(data);}
      }catch{if(generation===epoch)serialInactive('시리얼 · AX4LAB 연결 대기');}
    }
    // Target 10 Hz including request time; never overlap or queue catch-up reads.
    setTimeout(pollSerial,Math.max(0,100-(performance.now()-started)));
  }
  setInterval(()=>{if(robotReceipt && (performance.now()-robotReceipt)/1000+robotAge>1.5)homePose();},100);
  // Let the browser suspend document timers in bfcache and resume on return.
  // visibilitychange already clears displayed readings and invalidates requests.
  homePose();loadCalibration();pollRobot();pollSerial();
}
