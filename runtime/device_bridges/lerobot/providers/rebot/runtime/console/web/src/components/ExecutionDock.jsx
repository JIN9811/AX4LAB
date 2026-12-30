import {useState} from 'react';
import {CircleCheck,Info,AlertCircle,Clock3,ChevronsUp,ChevronsDown} from 'lucide-react';
import {runDisplayState,STATUS} from '../model';
import {useLocale} from '../i18n';
const modeLabel=(run,environment)=>run.mode==='planning'?(run.plan_only?'MTC 경로 계획':(run.execution_target?run.execution_target==='isaac':environment==='isaac_sim')?'Isaac Sim':'실제 로봇'):'동작 모의';
export default function ExecutionDock({skills,environment,localEvents,run,runs,validation,validationCurrent,onValidate,onSelectNode,onInspectRun,busy,initialTab="events",onTabChange}) {
 const {locale,t,message,displayLabel}=useLocale();const formatTime=value=>{const date=new Date(value);return Number.isNaN(date.getTime())?value:date.toLocaleString(locale==='ko'?'ko-KR':'en-GB',{hour12:false});};
 const [expanded,setExpanded]=useState(false);
 const [tab,setTab]=useState(initialTab);const events=[...(run?.events||[]).map(event=>({...event,source:'run'})).reverse(),...localEvents].slice(0,300);
 const errors=validationCurrent?validation?.errors||[]:[];
 const state=run&&runDisplayState(run);
 const compact=tab==='events'&&!expanded&&!events.length&&!errors.length&&!run?.error&&!run;
 return <section className="execution-dock" data-expanded={expanded} data-compact={compact} aria-label={t('실행 기록과 XML')}>
  <div className="dock-heading"><div role="tablist" aria-label={t('실행 정보')}>
   {[['events','이벤트'],['xml','XML'],['history','실행 기록']].map(([key,label])=><button key={key} role="tab" aria-selected={tab===key} aria-controls={`panel-${key}`} id={`tab-${key}`} className={tab===key?'active':''} onClick={()=>{if(compact&&key===tab)setExpanded(true);setTab(key);onTabChange?.(key);}}>{t(label)}{key==='events'&&errors.length>0&&<span className="error-count">{errors.length}</span>}</button>)}
  </div>{skills}{run&&<div className="run-summary"><span className={`state-dot state-${state.toLowerCase()}`}/><strong aria-live="polite">{t(STATUS[state]||state)}</strong><span>{displayLabel(run.task_name)} · r{run.revision}</span><span className="mode-label">{t(modeLabel(run,environment))}</span></div>}
   <button type="button" className="dock-size" aria-expanded={expanded}
     aria-label={expanded?'Collapse results':'Expand results'} title={expanded?'Collapse results':'Expand results'}
     onClick={()=>setExpanded(value=>!value)}>
    {expanded?<ChevronsDown size={18}/>:<ChevronsUp size={18}/>}
   </button>
  </div>
  <div hidden={compact} className="dock-body" role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
   {tab==='events'&&<>
    {errors.length>0&&<div className="validation-errors">{errors.map((error,index)=><button key={index} onClick={()=>error.node_id&&onSelectNode(error.node_id)}><AlertCircle size={15}/><span>{error.node_id?`${error.node_id}: `:''}{message(error.message)}</span></button>)}</div>}
    {run?.error&&<div className="run-error"><AlertCircle size={15}/>{message(run.error)}</div>}
    <table className="event-table"><thead><tr><th>{t('시간')}</th><th>{t('메시지')}</th><th>{t('상태')}</th></tr></thead><tbody>
     {events.map((event,index)=><tr key={`${event.source||'local'}-${event.seq}-${index}`}><td>{formatTime(event.time)}</td><td><button className="event-message" onClick={()=>event.node_id&&onSelectNode(event.call_node_id||event.node_id)} disabled={!event.node_id}>{['FAILURE','FAILED','UNKNOWN'].includes(event.status)?<AlertCircle className="danger-text" size={15}/>:['SUCCESS','SUCCEEDED'].includes(event.status)?<CircleCheck className="success-text" size={15}/>:<Info size={15}/>}<span>{event.message?message(event.message):`${event.node_id||t('실행')} · ${t(STATUS[event.status]||event.status)}`}</span></button></td><td>{t(STATUS[event.status]||event.status)}</td></tr>)}
     {!events.length&&<tr><td>—</td><td><span className="empty-event"><Info size={15}/>{t('이벤트 없음')}</span></td><td>{t('상태:대기')}</td></tr>}
    </tbody></table>
   </>}
   {tab==='xml'&&(validationCurrent&&validation?.xml?<pre className="xml-preview">{validation.xml}</pre>:<div className="dock-empty"><button onClick={onValidate} disabled={busy}>{t('검증 후 XML 보기')}</button></div>)}
   {tab==='history'&&<table className="history-table"><thead><tr><th>{t('시작 시간')}</th><th>{t('작업')}</th><th>{t('동작')}</th><th>{t('결과')}</th><th>{t('상세')}</th></tr></thead><tbody>{runs.map(item=>{const state=runDisplayState(item);return <tr key={item.id}><td>{formatTime(item.started_at)}</td><td>{displayLabel(item.task_name)} <span className="muted">r{item.revision}</span></td><td>{t(modeLabel(item,environment))}</td><td><span className={`status-text state-${state.toLowerCase()}`}>{t(STATUS[state]||state)}</span></td><td><button onClick={async()=>{await onInspectRun(item.id);setTab('events');}}>{t('기록 보기')}</button></td></tr>;})}{!runs.length&&<tr><td colSpan={5}><span className="empty-event"><Clock3 size={15}/>{t('저장된 실행 기록이 없습니다.')}</span></td></tr>}</tbody></table>}
  </div>
 </section>;
}
