import {useEffect,useRef,useState} from 'react';
import {ArrowLeft,Download,FolderOpen,Power} from 'lucide-react';
import {api} from '../api';
import {useLocale} from '../i18n';

const stateLabels={unloaded:'해제됨',partial:'일부 로드됨',loading:'로드 중',ready:'준비됨',unloading:'해제 중',error:'오류'};
const modelNames={graspnet:'GraspNet',yolo:'YOLO',foundationpose:'FoundationPose'};
const backendNames={graspnet:'GraspNet',yolo_obb:'YOLO OBB',yolo_foundationpose:'YOLO + FoundationPose'};
const pendingLabels={load:'모델 로드 응답 대기 중…',unload:'모델 해제 응답 대기 중…',backend:'백엔드 적용 응답 대기 중…'};
const completedLabels={load:'모델 로드를 완료했습니다.',unload:'모델 해제를 완료했습니다.',backend:'백엔드를 적용했습니다.'};
const isTransition=state=>state==='loading'||state==='unloading';

function acknowledged(status,action,target) {
 if(!status?.available||!stateLabels[status.state]||isTransition(status.state))return false;
 if(action==='backend')return status.backend===target;
 const loaded=action==='load';
 if(target) {
  const model=status.models?.[target];
  return model?.loaded===loaded&&!isTransition(model.state)&&model.state!=='error'&&!model.error;
 }
 return !status.error&&status.state===(loaded?'ready':'unloaded');
}

export default function GraspModels({activeRun}) {
 const {t,message}=useLocale();
 const [status,setStatus]=useState(null);
 const [selection,setSelection]=useState('');
 const [operation,setOperation]=useState('');
 const [result,setResult]=useState(null);
 const current=useRef(0);
 const changing=useRef(false);
 useEffect(()=>{
  let stopped=false,timer;
  async function poll() {
   if(!changing.current) {
    const read=current.current;
    try {
     const data=await api.graspModelStatus();
     if(!stopped&&read===current.current)setStatus(data);
    } catch(error) {
     if(!stopped&&read===current.current)setStatus({available:false,message:error.message});
    }
   }
   if(!stopped)timer=setTimeout(poll,1500);
  }
  poll();
  return ()=>{stopped=true;clearTimeout(timer);};
 },[]);

 const models=Object.entries(status?.models||{});
 const transitioning=isTransition(status?.state)||models.some(([,model])=>isTransition(model.state));
 const blocked=!status?.available||!!activeRun||!!operation||transitioning;
 const backends=status?.backends;
 const selectedBackend=backends?.[selection]?selection:status?.backend;
 const change=async(action,target)=>{
  if(changing.current||blocked)return;
  changing.current=true;
  ++current.current;
  setOperation(action);
  setResult(null);
  try {
   let data;
   if(action==='backend')data=await api.selectGraspBackend(target);
   else if(target)data=await api.changeGraspModel(action,target);
   else data=await api.changeGraspModel(action);
   setStatus(data);
   if(!acknowledged(data,action,target))throw new Error(data?.error||data?.message||'Worker did not confirm the requested model state.');
   if(action==='backend')setSelection('');
   setResult({ok:true,text:completedLabels[action]});
  } catch(error) {
   setResult({ok:false,text:error.message});
  } finally {
   changing.current=false;
   setOperation('');
  }
 };

 return <main className="grasp-models-page model-manager">
  <a className="back-to-editor" href="#"><ArrowLeft size={16}/>{t('작업 편집기')}</a>
  <section aria-labelledby="model-management-title">
   <div className="stl-heading"><h2 id="model-management-title">{t('파지 모델 관리')}</h2>
    <a className="models-link" href="#grasp-stls"><FolderOpen size={16}/>{t('STL 파일 관리')}</a>
   </div>
   {status?.available?<>
    <dl className="grasp-model-facts">
     <div><dt>{t('활성 인식 백엔드')}</dt><dd>{backendNames[status.backend]||status.backend}</dd></div>
     <div><dt>{t('백엔드 준비 상태')}</dt><dd role="status">{t(stateLabels[status.state]||status.state)}</dd></div>
    </dl>
    {backends?<div className="backend-choice">
     <label htmlFor="grasp-backend">{t('백엔드 선택')}</label>
     <div>
      <select id="grasp-backend" value={selectedBackend} disabled={blocked}
       onChange={event=>{setSelection(event.target.value);setResult(null);}}>
       {Object.keys(backends).map(id=><option key={id} value={id}>{backendNames[id]||id}</option>)}
      </select>
      <button disabled={blocked||!selectedBackend||selectedBackend===status.backend}
       onClick={()=>change('backend',selectedBackend)}>{t('백엔드 적용')}</button>
     </div>
     <p className="muted">{t('백엔드는 다음 검출에 적용됩니다. 모델은 아래에서 로드하거나 해제하세요.')}</p>
    </div>:<p className="muted">{t('이 워커는 백엔드 단위의 로드·해제만 지원합니다.')}</p>}
    <h3 className="residency-heading" id="grasp-residency">{t('모델 상주 상태')}</h3>
    <table className="model-residency" aria-labelledby="grasp-residency"><thead><tr>
     <th scope="col">{t('모델')}</th><th scope="col">{t('버전')}</th><th scope="col">{t('상주 상태')}</th>
     <th scope="col">PID</th>{backends&&<th scope="col">{t('모델 동작')}</th>}
    </tr></thead><tbody>{models.map(([name,model])=>{
     const label=modelNames[name]||name;
     const action=model.loaded?'unload':'load';
     const residency=model.state==='ready'||!model.state?(model.loaded?'메모리에 로드됨':'해제됨'):stateLabels[model.state]||model.state;
     return <tr key={name}>
      <th scope="row">{label}</th>
      <td data-label={t('버전')}>{model.version||t('미보고')}</td>
      <td data-label={t('상주 상태')}><span>{t(residency)}
       {model.error&&<small className="model-diagnostic">{message(model.error)}</small>}
      </span></td>
      <td data-label="PID">{model.pid??'—'}</td>
      {backends&&<td className="model-action">
       <button disabled={blocked} aria-label={t(model.loaded?'{name} 해제':'{name} 로드',{name:label})}
        onClick={()=>change(action,name)}>{t(model.loaded?'해제':'로드')}</button>
      </td>}
     </tr>;
    })}</tbody></table>
   </>:<p className="connector-message" role="status">{status?message(status.message||status.error||'Grasp model service response unavailable.'):t('모델 상태를 확인하는 중…')}</p>}
   <div className="connector-actions">
    <button className="primary" disabled={blocked||status?.state==='ready'} onClick={()=>change('load')}><Download size={16}/>{t('활성 백엔드 모델 로드')}</button>
    <button disabled={blocked||status?.state==='unloaded'} onClick={()=>change('unload')}><Power size={16}/>{t('활성 백엔드 모델 해제')}</button>
   </div>
   {activeRun&&<p className="connector-message">{t('현재 작업이 끝난 후 모델을 변경할 수 있습니다.')}</p>}
   {operation&&<p className="connector-message" role="status">{t(pendingLabels[operation])}</p>}
   {result&&<p className={result.ok?'connector-message':'field-error'} role={result.ok?'status':'alert'}>{message(result.text)}</p>}
   {status?.available&&status.error&&result?.text!==status.error&&<p className="field-error" role="alert">{message(status.error)}</p>}
  </section>
 </main>;
}
