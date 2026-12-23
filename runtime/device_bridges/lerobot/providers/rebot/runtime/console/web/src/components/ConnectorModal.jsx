import {useCallback,useEffect,useRef,useState} from 'react';
import {Circle,Save,Square,X} from 'lucide-react';
import Modal from './Modal';
import {useLocale} from '../i18n';
import {api} from '../api';
const capabilityNames={workflow:'워크플로',stored_poses:'저장 자세',trajectory_replay:'기록 궤적 재생',pose_capture:'현재 자세 저장',trajectory_recording:'궤적 기록'};
export default function ConnectorModal({onClose}) {
 const {t,message}=useLocale();const [connector,setConnector]=useState(null);const [status,setStatus]=useState({available:false,recording:false,samples:0,duration_s:0});
 const [poseName,setPoseName]=useState('');const [poseArm,setPoseArm]=useState('both');const [recordName,setRecordName]=useState('');const [recordArm,setRecordArm]=useState('both');
 const [busy,setBusy]=useState(false);const busyRef=useRef(false);const [notice,setNotice]=useState(null);const live=useRef(true);const version=useRef(0);
 const refresh=useCallback(async()=>{
  const current=++version.current;
  const results=await Promise.allSettled([api.connector(),api.teachingStatus()]);
  if(!live.current||current!==version.current)return;
  if(results[0].status==='fulfilled')setConnector(results[0].value);
  else setConnector(previous=>previous?{...previous,connected:false,ready:false,capabilities:{}}:null);
  if(results[1].status==='fulfilled')setStatus(previous=>{
   const next=results[1].value;
   return !next.available&&previous.recording&&!next.recording?{...previous,available:false,message:next.message}:next;
  });
  else setStatus(previous=>({...previous,available:false,message:results[1].reason?.message||'교시 상태를 가져오지 못했습니다.'}));
 },[]);
 useEffect(()=>{
  live.current=true;let timer,stopped=false;
  const poll=async()=>{await refresh();if(!stopped&&live.current)timer=setTimeout(poll,1000);};poll();
  return()=>{stopped=true;live.current=false;++version.current;clearTimeout(timer);};
 },[refresh]);
 const perform=async action=>{
  if(busyRef.current)return;
  busyRef.current=true;setBusy(true);setNotice(null);
  try{const result=await action();if(result.success===false)throw new Error(result.message);if(live.current){
   if(typeof result.recording==='boolean')setStatus(previous=>({...previous,...result}));
   setNotice({kind:'success',message:result.message});
  }}
  catch(error){if(live.current)setNotice({kind:'error',message:error.message});}
  finally{await refresh();busyRef.current=false;if(live.current)setBusy(false);}
 };
 const armSelect=(label,value,setValue)=><label className="modal-field">{t(label)}<select value={value} onChange={event=>setValue(event.target.value)} disabled={busy||status.recording}>{[['both','양팔'],['left','왼팔'],['right','오른팔']].map(([id,label])=><option key={id} value={id}>{t(label)}</option>)}</select></label>;
 const canCapture=connector?.capabilities?.pose_capture&&!status.recording;
 const canRecord=connector?.capabilities?.trajectory_recording&&status.available&&!status.recording;
 return <Modal title={t('연결')} onClose={onClose}>
  <div className="connector-info"><strong>{connector?.label||t('서버 연결 중…')}</strong>{connector&&<><span>{connector.transport}</span><span>ROS Domain: {connector.ros_domain??'—'}</span><span>{t(connector.connected?'연결됨':'연결 끊김')}</span></>}</div>
  {connector&&<div className="capabilities">{Object.entries(capabilityNames).map(([key,label])=><span key={key} className={`capability ${connector.capabilities?.[key]?'available':''}`} title={t(connector.capabilities?.[key]?'사용 가능':'사용 불가')}>{t(label)}</span>)}</div>}
  <section className="connector-section"><h3>{t('현재 자세 저장')}</h3><div className="connector-grid"><label className="modal-field">{t('자세 이름')}<input value={poseName} onChange={event=>setPoseName(event.target.value)} maxLength={80} disabled={busy||status.recording}/></label>{armSelect('저장할 팔',poseArm,setPoseArm)}</div><button disabled={busy||!canCapture||!poseName.trim()} onClick={()=>perform(()=>api.capturePose({name:poseName.trim(),arm:poseArm}))}><Save size={15}/>{t('현재 자세 저장')}</button></section>
  <section className="connector-section"><h3>{t('궤적 기록')}</h3>
   {status.recording?<div className="recording-live" role="status"><Circle size={13} fill="currentColor"/><strong>{status.name||t(status.pending?'기록 요청 확인 중':'기록 상태 확인 필요')}</strong><span>{t('{duration}초 · {samples}개 샘플',{duration:Number(status.duration_s||0).toFixed(1),samples:status.samples||0})}</span></div>:<div className="connector-grid"><label className="modal-field">{t('기록 이름')}<input value={recordName} onChange={event=>setRecordName(event.target.value)} maxLength={80} disabled={busy}/></label>{armSelect('기록할 팔',recordArm,setRecordArm)}</div>}
   <div className="connector-actions">{status.recording?<><button className="primary" disabled={busy} onClick={()=>perform(()=>api.recordTrajectory({action:'stop'}))}><Square size={15}/>{t('중지 후 저장')}</button><button disabled={busy} onClick={()=>perform(()=>api.recordTrajectory({action:'cancel'}))}><X size={15}/>{t('기록 버리기')}</button></>:<button disabled={busy||!canRecord||!recordName.trim()} onClick={()=>perform(()=>api.recordTrajectory({action:'start',name:recordName.trim(),arm:recordArm}))}><Circle size={15}/>{t('기록 시작')}</button>}</div>
  </section>
  {status.message&&<p className="connector-message" role="status">{message(status.message)}</p>}
  {notice?.message&&<p className={notice.kind==='error'?'field-error':'connector-message'} role={notice.kind==='error'?'alert':'status'}>{message(notice.message)}</p>}
 </Modal>;
}
