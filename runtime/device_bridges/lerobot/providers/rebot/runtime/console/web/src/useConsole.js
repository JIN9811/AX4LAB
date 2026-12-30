import {useCallback,useEffect,useMemo,useReducer,useRef,useState} from 'react';
import {keepSnapshot} from './pollSnapshot';
import {api,getExecutionTarget,setExecutionTarget} from './api';
import {useLocale} from './i18n';
import {message} from './locale';
import {callRevisions,createMtcTask,createTask,editTree,findNode,historyReducer,mtcRunRequirements,runBlockReason,uid,unresolved} from './model';
const CACHE='rebot-console-draft-v1';
function initialDraft(t) {
 try {
  const value=JSON.parse(localStorage.getItem(CACHE));
  if(value?.task?.schema_version===1 && (value.task.root===null || Array.isArray(value.task.root?.children))) {
   const {task}=value;
   const legacyBlank=task.root&&value.saved===null&&value.revision===null&&!value.archivedAt&&['새 작업','New task'].includes(task.name)&&task.description===''&&task.root.type==='Sequence'&&['시작 순서','Start sequence'].includes(task.root.label)&&!task.root.children.length&&!Object.keys(task.root.params||{}).length&&!Object.keys(task.layout||{}).length;
   return legacyBlank?{...value,saved:JSON.stringify(task)}:value;
  }
 } catch { /* Ignore a corrupt browser draft. */ }
 const task=createTask(t('새 작업'),t('작업 흐름'));
 return {task,revision:null,saved:JSON.stringify(task)};
}
export default function useConsole() {
 const {t,displayLabel}=useLocale();
 const [initial]=useState(()=>initialDraft(t));
 const [history,dispatch]=useReducer(historyReducer,{past:[],present:initial.task,future:[]});
 const task=history.present; const taskRef=useRef(task); taskRef.current=task;
 const [revision,setRevision]=useState(initial.revision??null); const revisionRef=useRef(revision);
 const [saved,setSaved]=useState(initial.saved??null);
 const [archivedAt,setArchivedAt]=useState(initial.archivedAt??null);const archivedRef=useRef(archivedAt);const archived=!!archivedAt;
 const [selected,setSelected]=useState(task.root?.id??null);
 const [target,setTarget]=useState(getExecutionTarget);const [targets,setTargets]=useState(null);const targetRef=useRef(target);
 const [backend,setBackend]=useState({connected:false,ready:false,mode:null,message:'서버 연결 중…'});
 const [reconnecting,setReconnecting]=useState(false); const [reconnectError,setReconnectError]=useState(null);
 const [recovering,setRecovering]=useState(false); const [recoveryError,setRecoveryError]=useState(null);
 const backendUpdate=useRef(0);
 const [activeRun,setActiveRun]=useState(null); const [lastRun,setLastRun]=useState(null); const [runs,setRuns]=useState([]);
 const activeRunRef=useRef(null); const runUpdate=useRef(0);
 const [tasksAvailable,setTasksAvailable]=useState(null);
 const [tasks,setTasks]=useState([]); const [catalog,setCatalog]=useState([]);
 const [projects,setProjects]=useState(null);
 const [draftProject,setDraftProject]=useState(initial.draftProject??'');
 const syncProjects=useCallback(next=>{
  if(next)setProjects(previous=>!previous||next.revision>previous.revision?next:previous);
 },[]);
 const projectId=revision===null?draftProject:projects?.assignments[task.id]??'';
 const editProjects=async changes=>{
  const next=await api.editProjects({...changes,revision:projects.revision});
  syncProjects(next);
  return next;
 };
 const [states,setStates]=useState({states:[],available:false,message:'저장 자세를 불러오는 중…'});
 const [trajectories,setTrajectories]=useState({trajectories:[],available:false,message:'기록 목록을 불러오는 중…'});
 const [validation,setValidation]=useState(null); const [busy,setBusy]=useState(false); const busyRef=useRef(false);
 const [notice,setNotice]=useState(null); const [localEvents,setLocalEvents]=useState([]);
 const serial=useMemo(()=>JSON.stringify(task),[task]); const dirty=serial!==saved;
 const validated=validation?.serial===serial?validation.valid:revision!==null&&!dirty;
 const mtcRun=useMemo(()=>mtcRunRequirements(task.root,tasks),[task.root,tasks]);
 const updateRun=useCallback(run=>{activeRunRef.current=run;setActiveRun(keepSnapshot(run));if(run)setLastRun(keepSnapshot(run));},[]);
 const log=useCallback((message,status='IDLE')=>{setLocalEvents(entries=>[{seq:uid('event'),time:new Date().toISOString(),message,status},...entries].slice(0,100));},[]);
 const fail=useCallback(error=>{setNotice({kind:'error',message:error.message,conflict:error.status===409});log(error.message,'FAILURE');},[log]);
 const rememberTask=data=>setTasks(previous=>{
  const item={id:data.task.id,name:data.task.name,description:data.task.description,revision:data.revision,updated_at:data.updated_at,archived_at:data.archived_at??null};
  return previous.some(entry=>entry.id===item.id)?previous.map(entry=>entry.id!==item.id?entry:
   entry.revision===item.revision?{...entry,...item}:item):[...previous,item];
 });
 useEffect(()=>{try {localStorage.setItem(CACHE,JSON.stringify({task,revision,saved,archivedAt,draftProject}));}catch{/* Browser storage may be disabled. */}},[task,revision,saved,archivedAt,draftProject]);
 useEffect(()=>{
  let stopped=false,timer; let nextResources=0; let lastConnected=false;
  async function poll() {
   const runVersion=runUpdate.current, backendVersion=backendUpdate.current;
   try {
    const data=await api.status(); if(stopped)return;
    if(backendVersion===backendUpdate.current){
     setTargets(keepSnapshot(data.targets||null));setBackend(keepSnapshot(data.backend));if(data.backend.ready)setRecoveryError(null);
    }
    if(runVersion===runUpdate.current)updateRun(data.active_run);
    if(Date.now()>nextResources || data.backend.connected!==lastConnected) {
     nextResources=Date.now()+2000; lastConnected=data.backend.connected;
     const results=await Promise.allSettled([api.runs(),api.states(),api.tasks(),api.catalog(),api.trajectories()]); if(stopped)return;
     if(results[0].status==='fulfilled'){
      const nextRuns=results[0].value.runs;setRuns(keepSnapshot(nextRuns));
      if(runVersion===runUpdate.current)setLastRun(previous=>previous&&previous.id!==activeRunRef.current?.id?(keepSnapshot(nextRuns.find(run=>run.id===previous.id)||previous)(previous)):previous);
     }
     if(results[1].status==='fulfilled')setStates(keepSnapshot(results[1].value));
     setTasksAvailable(results[2].status==='fulfilled');
     if(results[2].status==='fulfilled'){
      setTasks(keepSnapshot(results[2].value.tasks));
      syncProjects(results[2].value.projects);
      const current=results[2].value.tasks.find(item=>item.id===taskRef.current.id);
      if(current&&!busyRef.current){archivedRef.current=current.archived_at??null;setArchivedAt(archivedRef.current);}
     }
     if(results[3].status==='fulfilled')setCatalog(keepSnapshot(results[3].value.nodes));
     if(results[4].status==='fulfilled')setTrajectories(keepSnapshot(results[4].value));
     else setTrajectories({trajectories:[],available:false,message:results[4].reason?.message||'기록 목록을 가져오지 못했습니다.'});
    }
   } catch(error) {
    if(stopped)return;
    setTasksAvailable(false);
    if(backendVersion===backendUpdate.current)setBackend(previous=>({...previous,connected:false,ready:false,plan_ready:false,native_plan_ready:false,message:error.message}));
    if(runVersion===runUpdate.current&&unresolved(activeRunRef.current))updateRun({...activeRunRef.current,status:'UNKNOWN'});
   }
   if(!stopped) timer=setTimeout(poll,unresolved(activeRunRef.current)?500:2000);
  }
  poll(); return ()=>{stopped=true;clearTimeout(timer);};
 },[updateRun,target,syncProjects]);
 const perform=async(fn)=>{
  if(busyRef.current)return; busyRef.current=true;setBusy(true);setNotice(null);
  try{return await fn();}catch(error){fail(error);return null;}finally{busyRef.current=false;setBusy(false);}
 };
 const chooseTarget=value=>{
  if(busyRef.current||unresolved(activeRunRef.current)||!targets?.[value])return;
  setExecutionTarget(value);targetRef.current=value;setTarget(value);
  setBackend(targets[value].backend);updateRun(targets[value].active_run);setRuns([]);setLastRun(null);
  setReconnectError(null);setRecoveryError(null);backendUpdate.current++;runUpdate.current++;
 };
 const reconnectTarget=value=>perform(async()=>{
  const state=targets?.[value];
  if(unresolved(state?.active_run)&&!(value==='isaac'&&(!state.backend.connected||state.active_run.status==='UNKNOWN')))return;
  setReconnecting(value);setReconnectError(null);
  try {const data=await api.reconnectTarget(value);setTargets(data.targets);
   if(targetRef.current===value){backendUpdate.current++;setBackend(data.backend);}
  } catch(e){setReconnectError(e.message);}finally{setReconnecting(false);}
 });
 const reconnect=()=>perform(async()=>{
  if(!backend.reconnect_supported||unresolved(activeRunRef.current))return;
  setReconnecting(true);setReconnectError(null);
  try {
   const data=await api.reconnectMtc();
   backendUpdate.current+=1;setBackend(data.backend);log('MTC에 다시 연결했습니다.','SUCCESS');
  } catch(error) {
   setReconnectError(error.message);log(error.message,'FAILURE');
  } finally {setReconnecting(false);}
 });
 const resetSpecimen=()=>perform(async()=>{
  if(!backend.connected||backend.mode!=='planning'||unresolved(activeRunRef.current))return;
  const selected=targetRef.current;
  const result=await api.resetSpecimen(selected);
  if(!result?.cleared)throw new Error(result?.message||'Specimen reset was not confirmed.');
  backendUpdate.current++;
  setBackend(current=>({...current,attachment:null}));
  setTargets(current=>current?.[selected]?{...current,[selected]:{...current[selected],
   backend:{...current[selected].backend,attachment:null}}}:current);
  const message='Task specimen cleared. No robot motion.';
  log(message,'SUCCESS');setNotice({kind:'success',message});
  return result;
 });
 const recover=()=>perform(async()=>{
  if(!backend.recovery_supported||!backend.connected||unresolved(activeRunRef.current)||
     backend.execution_recovery&&backend.execution_recovery.recoverable!==true)return;
  setRecovering(true);setRecoveryError(null);
  try {
   const data=await api.recoverMtc();
   backendUpdate.current+=1;setBackend(data.backend);
   log(data.recovery?.message||'복구 완료. 현재 자세와 시편 상태를 유지합니다.','SUCCESS');
  } catch(error) {setRecoveryError(error.message);log(error.message,'FAILURE');}
  finally {setRecovering(false);}
 });
 const edit=useCallback(operation=>{
  if(busyRef.current||archivedRef.current)return;
  try {editTree(taskRef.current,operation);dispatch({type:'edit',operation});return true;}catch(error){fail(error);return false;}
 },[fail]);
 const reset=(next,rev=null,snapshot=null,archivedAt=null,folder='')=>{taskRef.current=next;revisionRef.current=rev;archivedRef.current=archivedAt;dispatch({type:'reset',task:next});setRevision(rev);setSaved(snapshot);setArchivedAt(archivedAt);setDraftProject(folder);setSelected(next.root?.id??null);setValidation(null);setNotice(null);};
 const openEnvelope=data=>{reset(data.task,data.revision,JSON.stringify(data.task),data.archived_at??null);rememberTask(data);return data;};
 const load=(id,{force=false}={})=>id===taskRef.current.id&&!force?Promise.resolve(null):perform(async()=>openEnvelope(await api.task(id)));
 const save=()=>perform(async()=>{
  if(archivedRef.current)throw new Error('보관된 작업은 복원한 뒤 편집하거나 실행하세요.');
  if(!taskRef.current.root)throw new Error('저장·검증·실행 전에 시작 노드를 추가하세요.');
  const snapshot=taskRef.current;
  const folder=revisionRef.current===null&&draftProject&&projects?.folders.some(p=>p.id===draftProject);
  const data=folder?await api.save(snapshot,null,draftProject):await api.save(snapshot,revisionRef.current);
  syncProjects(data.projects);setDraftProject('');
  revisionRef.current=data.revision;setRevision(data.revision);setSaved(JSON.stringify(data.task));rememberTask(data);
  if(JSON.stringify(taskRef.current)===JSON.stringify(snapshot))dispatch({type:'reset',task:data.task});
  setNotice({kind:'success',message:message('저장되었습니다 · 리비전 {revision}',{revision:data.revision})});log(message('“{name}” 저장 · 리비전 {revision}',{name:displayLabel(data.task.name),revision:data.revision}));return data;
 });
 const validate=()=>perform(async()=>{
  if(!taskRef.current.root)throw new Error('저장·검증·실행 전에 시작 노드를 추가하세요.');
  const snapshot=taskRef.current;const data=await api.validate(snapshot);setValidation({...data,serial:JSON.stringify(snapshot)});
  setNotice({kind:data.valid?'success':'error',message:data.valid?'검증 통과':message('검증 오류 {count}개',{count:data.errors.length})});log(data.valid?'작업 검증 통과':'작업 검증 실패',data.valid?'SUCCESS':'FAILURE');return data;
 });
 const exportXml=()=>perform(async()=>{
  if(!taskRef.current.root)throw new Error('저장·검증·실행 전에 시작 노드를 추가하세요.');
  const data=await api.validate(taskRef.current,{draft:true});
  if(!data.valid)throw new Error(data.errors[0]?.message||'XML을 내보낼 수 없습니다.');
  return data.xml;
 });
 const requestRunChange=async request=>{
  const result=await request();runUpdate.current+=1;updateRun(result);return result;
 };
 const run=(requestedTarget,emptyPick)=>perform(async()=>{
  if(!taskRef.current.root)throw new Error('저장·검증·실행 전에 시작 노드를 추가하세요.');
  if(taskRef.current!==task||revisionRef.current!==revision)throw new Error('변경사항을 먼저 저장하세요.');
  let currentBackend=backend;
  if(targets){
   const selected=requestedTarget||targetRef.current;
   if(!['physical','isaac'].includes(selected))throw new Error('Invalid execution target');
   if(unresolved(activeRunRef.current))throw new Error('Finish the active task before changing execution targets.');
   const fresh=await api.status(selected);currentBackend=fresh.backend;
   if(unresolved(fresh.active_run))throw new Error('This target already has an active task.');
   setExecutionTarget(selected);targetRef.current=selected;setTarget(selected);setBackend(currentBackend);setTargets(fresh.targets);setRuns([]);setLastRun(null);backendUpdate.current++;runUpdate.current++;
  }
  const reason=runBlockReason({backend:currentBackend,activeRun:activeRunRef.current,revision,dirty,validated,...mtcRun,archived:!!archivedRef.current});if(reason)throw new Error(reason);
  const args=[task.id,revision,currentBackend.mode];
  if(emptyPick){
   if(emptyPick!==currentBackend.attachment||requestedTarget==='isaac'||taskRef.current!==task||revisionRef.current!==revision)
    throw new Error('Task or attachment changed. No motion requested.');
   args.push('physical',emptyPick);
  }else if(targets)args.push(targetRef.current);
  const linked=callRevisions(task.root,tasks);
  if(linked)args[5]=linked;
  const result=await requestRunChange(()=>api.start(...args));log(message('실행 요청 · {id}',{id:result.id}));return result;
 });
 const changePause=(expected,request)=>perform(async()=>{
  const current=activeRunRef.current;
  if(current?.id!==activeRun?.id||current?.status!=='RUNNING'||current.pause_state!==expected)return;
  return requestRunChange(()=>request(current.id));
 });
 const pause=()=>changePause('RUNNING',api.pause);
 const resume=()=>changePause('PAUSED',api.resume);
 const cancel=()=>perform(async()=>{
  const current=activeRunRef.current;
  if(!unresolved(current)||current.id!==activeRun?.id||current.status==='CANCELING')return;
  const result=await requestRunChange(()=>api.cancel(current.id));
  log('취소 요청을 전송했습니다. 실행기의 최종 응답을 기다립니다.');return result;
 });
 const duplicate=(name,folder=projectId)=>{if(busyRef.current)return;const next=structuredClone(taskRef.current);next.id=uid('task');next.name=name.trim()||t('{name} 복사본',{name:displayLabel(next.name)});reset(next,null,null,null,folder);return next;};
 const archive=()=>perform(async()=>{if(revisionRef.current===null||archivedRef.current)return null;const data=openEnvelope(await api.archive(taskRef.current.id,revisionRef.current));log('작업을 보관했습니다.');return data;});
 const restore=()=>perform(async()=>{if(!archivedRef.current)return null;const data=openEnvelope(await api.restore(taskRef.current.id,revisionRef.current));log('작업을 복원했습니다.');return data;});
 const remove=()=>perform(async()=>{
  if(!archivedRef.current||revisionRef.current===null)throw new Error('작업을 보관한 뒤 영구 삭제할 수 있습니다.');
  const id=taskRef.current.id;await api.remove(id,revisionRef.current);
  const next=createTask(t('새 작업'),t('작업 흐름'));reset(next,null,JSON.stringify(next));setTasks(previous=>previous.filter(item=>item.id!==id));log('작업을 삭제했습니다.');return true;
 });
 const importTask=(format,content)=>perform(async()=>{const data=await api.import(format,content);const next={...data.task,id:uid('task')};reset(next);log('가져온 작업을 새 초안으로 열었습니다.');return next;});
 const remote=tasks.find(item=>item.id===task.id)?.revision;
 const remoteRevision=revision!==null&&remote>revision?remote:null;
 const selectedNode=useMemo(()=>findNode(task,selected)?.node||task.root,[task,selected]);
 const changeHistory=type=>{if(!busyRef.current&&!archivedRef.current)dispatch({type});};
 return {serial,target,targets,chooseTarget,reconnectTarget,task,history,revision,remoteRevision,dirty,archived,archivedAt,selected:selectedNode?.id??null,selectedNode,backend,activeRun,lastRun,runs,tasks,tasksAvailable,catalog,states,trajectories,validation,validated,...mtcRun,busy,notice,localEvents,
  edit,select:setSelected,load,save,validate,exportXml,run,pause,resume,cancel,duplicate,archive,restore,remove,importTask,
  projects,projectId,editProjects,
  reconnect,reconnecting,reconnectError,recover,recovering,recoveryError,resetSpecimen,
  newTask:(name,mtcPreset,folder='')=>{if(!busyRef.current)reset(mtcPreset?createMtcTask(name,t('MTC 작업'),mtcPreset,t):createTask(name,t('작업 흐름')),null,null,null,folder);},undo:()=>changeHistory('undo'),redo:()=>changeHistory('redo'),clearNotice:()=>setNotice(null),notify:setNotice,
  inspectRun:async id=>{try{const result=await api.run(id);setLastRun(result);return result;}catch(error){fail(error);}},
 };
}
