import VisionNavigation, {VisionHelp} from './VisionNavigation';
import {useEffect,useRef,useState} from 'react';
import {api} from '../api';
import {useLocale} from '../i18n';

const cameras={d555:'상부 D555',d405_left:'왼손목 D405',d405_right:'오른손목 D405'};
const states={disabled:'연결 해제됨',standby:'작업 대기',connecting:'연결 중',streaming:'수신 중',error:'오류',unavailable:'상태 수신 끊김'};
const modes={disabled:'연결 해제됨',auto:'작업 시 연결',connected:'상시 연결'};

export default function GraspCameras({activeRun,target}) {
 const {t,message}=useLocale();
 const [status,setStatus]=useState(null);
 const [pending,setPending]=useState('');
 const [error,setError]=useState('');
 const version=useRef(0);
 const changing=useRef(false);

 useEffect(()=>{
  let stopped=false,timer;
  const controller=new AbortController();
  async function poll() {
   if(!changing.current) {
    const turn=version.current;
    try {
     const result=await api.cameraStatus(AbortSignal.any([controller.signal,AbortSignal.timeout(5000)]));
     if(!stopped&&version.current===turn)setStatus(result);
    } catch(error) {
     if(!stopped&&version.current===turn)setStatus({available:false,message:error.message});
    }
   }
   if(!stopped)timer=setTimeout(poll,1000);
  }
  poll();
  return ()=>{stopped=true;controller.abort();clearTimeout(timer);};
 },[]);

 const blocked=!status?.available||status.busy||!!activeRun||!!pending;
 async function configure(id,mode) {
  if(blocked||changing.current)return;
  changing.current=true;
  version.current++;
  setPending(id);
  setError('');
  try {
   setStatus(await api.configureCamera(id,mode));
  } catch(error) {
   setError(error.message);
  } finally {
   changing.current=false;
   setPending('');
  }
 }

 return <main className="grasp-models-page model-manager">
  <VisionNavigation current="vision"/>
  <section aria-labelledby="camera-title">
   <h2 id="camera-title">{t('비전')}</h2>
   <p className="muted">{t('연결한 카메라는 작업 사이에도 유지하며, 해제하면 장치 연결을 종료합니다.')}</p>
   {!status?<p role="status">{t('카메라 상태를 불러오는 중…')}</p>:
    !status.available?<VisionHelp detail={message(status.message||status.error||'')} target={target}/>:
    Object.keys(cameras).some(id=>['error','unavailable'].includes(status.cameras?.[id]?.state||'unavailable'))?
     <p className="camera-retry" role="status">{t('Check the affected camera’s power and connection, then select Connect in its row.')}</p>:null}
   <>
    {(status?.busy||activeRun)&&<p className="muted">{t('작업 중에는 카메라 설정을 변경할 수 없습니다.')}</p>}
    <table className="model-residency" aria-label={t('실시간 카메라 상태')}>
     <thead><tr><th scope="col">{t('카메라')}</th><th scope="col">{t('연결 방식')}</th><th scope="col">{t('실시간 상태')}</th><th scope="col">{t('마지막 프레임')}</th><th scope="col">{t('연결 제어')}</th></tr></thead>
     <tbody>{Object.entries(cameras).map(([id,label])=>{
      const camera=status?.available?status.cameras?.[id]:null;
      const state=camera?.state||'unavailable';
      const frameAge=Number.isFinite(camera?.last_frame_at)?Math.max(0,Date.now()/1000-camera.last_frame_at):null;
      return <tr key={id}>
       <th scope="row">{t(label)}</th>
       <td data-label={t('연결 방식')}>{t(modes[camera?.mode]||'미보고')}</td>
       <td data-label={t('실시간 상태')}>
        <span className={`camera-state ${state}`} aria-live="polite">{t(pending===id?'변경 중':camera?.in_use&&camera.state==='streaming'?'작업 중':states[state]||'미보고')}</span>
        {camera?.error&&<small className="model-diagnostic">{message(camera.error)}</small>}
       </td>
       <td data-label={t('마지막 프레임')}>{frameAge===null?'—':t('{seconds}초 전',{seconds:frameAge.toFixed(1)})}</td>
       <td className="model-action camera-actions">
        <button type="button" aria-label={`${t(label)} ${t('카메라 연결')}`} disabled={blocked||camera?.state==='connecting'||camera?.mode==='connected'&&camera.state==='streaming'} onClick={()=>configure(id,'connected')}>{t('카메라 연결')}</button>
        <button type="button" aria-label={`${t(label)} ${t('카메라 해제')}`} disabled={blocked||camera?.mode==='disabled'} onClick={()=>configure(id,'disabled')}>{t('카메라 해제')}</button>
        {id!=='d555'&&<button type="button" aria-label={`${t(label)} ${t('작업 시 연결')}`} disabled={blocked||camera?.mode==='auto'} onClick={()=>configure(id,'auto')}>{t('작업 시 연결')}</button>}
       </td>
      </tr>;
     })}</tbody>
    </table>
   </>
   {error&&<p role="alert" className="field-error">{message(error)}</p>}
  </section>
 </main>;
}
