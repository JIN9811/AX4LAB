import {FilePlus2,Route,Save,Upload,Download,Check,Pause,Play,Square,Undo2,Redo2,Network,Cpu,Camera} from 'lucide-react';
import {runBlockReason,unresolved} from '../model';
import {useLocale} from '../i18n';
export function ToolButton({icon:Icon,children,...props}) { return <button type="button" {...props}>{Icon&&<Icon size={17} strokeWidth={1.7}/>}<span>{children}</span></button>; }
export default function Toolbar(p) {
 const {t,message}=useLocale();const reason=runBlockReason(p); const pending=p.activeRun?.status==='CANCELING';
 const physical=p.backend.mode==='planning';
 const isaac=p.backend.environment==='isaac_sim';
 const taskPlanning=p.planOnly&&(physical||p.nativePlanOnly&&!p.transferPlanOnly);
 const planning=taskPlanning&&unresolved(p.activeRun)&&p.activeRun.task_id===p.taskId&&p.activeRun.revision===p.revision;
 const pauseState=p.activeRun?.status==='RUNNING'?p.activeRun.pause_state:null;
 const pausing=pauseState==='PAUSING';
 const paused=pauseState==='PAUSED';
 const emptyRun=(backend,target,blocked)=>{
  const key=backend.attachment;
  if(!p.pickArm||p.planOnly||backend.mode!=='planning'||backend.environment==='isaac_sim'
     ||target==='isaac'||!key||p.dirty||unresolved(p.activeRun))return null;
  const arm=key.split('_')[0];
  if(!['left','right'].includes(arm)||!['auto',arm].includes(p.pickArm))return null;
  return <ToolButton key={key} icon={Play} className="run-button physical"
   disabled={p.busy||!!blocked} onClick={()=>p.onRun(target,key)}
   title={blocked?message(blocked):t('시편을 들고 있지 않을 때만 실행하세요. 이전 가상 시편을 지우고 로봇을 실행합니다.')}>
   {t('실제 로봇 실행')}
  </ToolButton>;
 };
 return <div className="toolbar" aria-label={t('작업 도구')}>
  <ToolButton icon={FilePlus2} onClick={p.onNew} disabled={p.busy}>{t('새 작업')}</ToolButton>
  {p.onNewMtc&&<ToolButton icon={Route} onClick={p.onNewMtc} disabled={p.busy}>{t('새 MTC 작업')}</ToolButton>}
  <ToolButton icon={Save} onClick={p.onSave} disabled={p.busy||p.archived}>{t('저장')}</ToolButton>
  <ToolButton icon={Upload} onClick={p.onImport} disabled={p.busy}>{t('가져오기')}</ToolButton>
  <ToolButton icon={Download} onClick={p.onExport} disabled={p.busy}>{t('내보내기')}</ToolButton>
  <ToolButton icon={Check} onClick={p.onValidate} disabled={p.busy}>{t('검증')}</ToolButton>
  <span className="toolbar-divider"/>
  {p.targets?['physical','isaac'].map(target=>{
   const state=p.targets[target]||{};const backend=state.backend||{connected:false,ready:false};
   const blocked=runBlockReason({...p,backend,activeRun:p.activeRun||state.active_run});
   const reset=emptyRun(backend,target,blocked);
   if(reset)return reset;
   const label=p.planOnly?(target==='isaac'?'Isaac Sim 계획':'실제 로봇 계획'):(target==='isaac'?'Isaac Sim 실행':'실제 로봇 실행');
   return <ToolButton key={target} icon={Play} className={`run-button ${target==='physical'&&!p.planOnly?'physical':''}`} onClick={()=>p.onRun(target)} disabled={p.busy||!!blocked} title={blocked?message(blocked):t(label)}>{t(label)}</ToolButton>;
  }):emptyRun(p.backend,undefined,reason)??(<ToolButton icon={Play} className={`run-button ${physical&&!isaac&&!taskPlanning?'physical':''}`} onClick={p.onRun} disabled={p.busy||!!reason} title={reason?message(reason):t(taskPlanning?'MTC 경로 계획 · 로봇 이동 없음':isaac?'Isaac Sim · MTC 계획 및 물리 실행':physical?'실제 MTC 계획 및 로봇 실행':'워크플로만 모의 실행합니다. 경로 계획이나 로봇 이동은 수행하지 않습니다.')}>
   {t(taskPlanning?(planning?'MTC 계획 중':'MTC 계획'):isaac?'Isaac Sim 실행':physical?'실제 로봇 실행':'동작 모의 실행')}
  </ToolButton>)}
  {['RUNNING','PAUSING','PAUSED'].includes(pauseState)&&<ToolButton icon={paused?Play:Pause} onClick={paused?p.onResume:p.onPause} disabled={p.busy||pausing} title={paused?undefined:t('현재 동작이 끝나면 일시정지합니다.')}>
   {t(paused?'재개':pausing?'일시정지 대기 중':'일시정지')}
  </ToolButton>}
  <ToolButton icon={Square} onClick={p.onCancel} disabled={p.busy||!unresolved(p.activeRun)||pending}>{t(pending?'취소 확인 중':'취소 요청')}</ToolButton>
  <span className="toolbar-spacer"/><a className="models-link" href="http://127.0.0.1:7861/static/virtual-lab.html" target="_blank" rel="noopener">Virtual Lab ↗</a>
  <a className="models-link" href="#grasp-models"><Cpu size={16}/>{t('파지 모델 관리')}</a>
  <a className="models-link" href="#vision"><Camera size={16}/>{t('비전')}</a>
  <button className="icon-button" title={t('실행 취소 (Ctrl+Z)')} aria-label={t('실행 취소')} onClick={p.onUndo} disabled={!p.canUndo||p.busy||p.archived}><Undo2 size={17}/></button>
  <button className="icon-button" title={t('다시 실행 (Ctrl+Shift+Z)')} aria-label={t('다시 실행')} onClick={p.onRedo} disabled={!p.canRedo||p.busy||p.archived}><Redo2 size={17}/></button>
  <button className="icon-button" title={t('순서대로 자동 배치')} aria-label={t('자동 배치')} onClick={p.onLayout} disabled={p.busy||p.archived}><Network size={17}/></button>
 </div>;
}
