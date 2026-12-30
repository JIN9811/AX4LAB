import {useEffect,useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {RefreshCw,Play,Square,Pause,ExternalLink} from 'lucide-react';
import {api,connectWorkspace,request} from './api';
import {displayLabel,localizeMessage} from './locale';
import {callRevisions,mtcRunRequirements,runBlockReason,unresolved} from './model';
import PhysicalSkills from './components/PhysicalSkills';
import styles from './components/physicalSkills.css?inline';

const recordingStates=['warming','armed','recording','finalizing'];
const empty={id:'',name:''};
const translate=error=>localizeMessage('en',error?.message||String(error));
function runReason(status,task,tasks) {
 if(!task?.root)return 'Choose a saved task.';
 if(status?.backend?.mode!=='planning')return 'Start the task console in Planning mode to record a robot run.';
 const requirements=mtcRunRequirements(task.root,tasks);
 if(requirements.planOnly)return 'Choose an execution task to record motion.';
 return localizeMessage('en',runBlockReason({backend:status.backend,activeRun:status.active_run,
  revision:task.revision,validated:true,...requirements}));
}

// Embedded browsers do not all show the native popup. Keep keyboard selection
// native and let pointer users choose from the same options inside the page.
function Picker({label,value,options,disabled,onChange}){
 const [open,setOpen]=useState(false);
 return <div className="skill-picker">
  <label>{label}<select value={value} disabled={disabled} onChange={e=>{setOpen(false);onChange(e.target.value);}}
   onMouseDown={e=>{
    if(e.button!==0)return;
    e.preventDefault();e.currentTarget.focus();setOpen(!open);
   }} onBlur={()=>setOpen(false)} onKeyDown={()=>setOpen(false)}>
   {options.map(([id,name])=><option key={id} value={id}>{name}</option>)}
  </select></label>
  {open&&!disabled&&<div className="skill-options">
   {options.map(([id,name])=><button key={id} type="button" tabIndex={-1} aria-pressed={id===value}
    onMouseDown={e=>e.preventDefault()} onClick={()=>{setOpen(false);onChange(id);}}>{name}</button>)}
  </div>}
 </div>;
}

export function BridgeSkills({visible,selection,handoff,summary,editorUrl,episodeCount,remember}){
 const [catalog,setCatalog]=useState({tasks:[]});
 const [station,setStation]=useState({state:'connecting'});
 const [consoleState,setConsole]=useState(null);
 const [project,setProject]=useState(selection.project??null);
 const [chosen,setChosen]=useState(selection.id);
 const [expected,setExpected]=useState(selection.revision);
 const [saved,setSaved]=useState(null);
 const [reload,setReload]=useState(0);
 const [error,setError]=useState(''),[listError,setListError]=useState('');
 const [busy,setBusy]=useState(false);
 const [receipt,setReceipt]=useState(null);
 const requested=useRef(null);
 const prepared=useRef(null);
 const [starting,setStarting]=useState(false);
 const batch=station.collection?.active?station.collection:null;
 const locked=!!batch||recordingStates.includes(station.state);
 const id=batch?.task_id||locked&&station.task_id||chosen;
 const current=catalog.tasks.find(t=>t.id===id&&!t.archived_at);
 const task=current?{...current,name:displayLabel(current.name),root:saved?.id===id&&current.revision===saved.revision?saved.root:null}:empty;
 const {folders=[],assignments={}}=catalog.projects||{};
 const filter=locked?(assignments[id]??''):(project??assignments[id]??'*');
 const projectId=id?(assignments[id]??'unfiled'):filter==='*'?null:filter||'unfiled';
 const inProject=key=>catalog.tasks.filter(t=>!t.archived_at&&(key==='*'||(assignments[t.id]??'')===key));
 const rows=inProject(filter);
 const active=unresolved(consoleState?.active_run)?consoleState.active_run:null;
 const mine=active&&(active.id===receipt?.id||active.id===station.id||active.id===batch?.run_id);
 const pinned=batch?.revision??(locked?station.revision:expected);
 const mismatch=pinned&&pinned!==current?.revision;
 const reason=listError||(!current&&id?'The selected task is unavailable. Choose another saved task.':
  mismatch?'The saved revision has changed. Select the latest revision to continue.':
  runReason(consoleState,task,catalog.tasks));
 useEffect(()=>{
  if(!selection.id&&selection.project==null)return;
  setChosen(selection.id);setExpected(selection.revision);setProject(selection.project??null);setError('');
 },[selection]);
 useEffect(()=>{
  if(!visible)return;
  let done=false;
  setListError('');
  api.tasks().then(data=>{
   if(done)return;
   setCatalog(data);
   setProject(prev=>prev&&prev!=='*'&&!data.projects?.folders.some(p=>p.id===prev)?'*':prev);
  }).catch(e=>{if(!done)setListError(translate(e));});
  return ()=>{done=true;};
 },[visible,reload]);
 useEffect(()=>{
  if(!visible||!current)return;
  let done=false;
  setSaved(null);
  api.task(current.id).then(data=>{
   if(done)return;
   if(data.revision!==current.revision||data.archived_at)setError('Task changed. Refresh the saved task list.');
   else setSaved({id:current.id,revision:data.revision,root:data.task.root});
  }).catch(e=>{if(!done)setError(translate(e));});
  return ()=>{done=true;};
 },[current,visible]);
 useEffect(()=>{
  if(!visible)return;
  let done=false,timer;
  async function poll(){
   try{
    const status=await api.status('physical');
    if(!done)setConsole(status);
   }catch{if(!done)setConsole(null);}
   if(!done)timer=setTimeout(poll,locked||active?1000:4000);
  }
  poll();
  return ()=>{done=true;clearTimeout(timer);};
 },[visible,locked,!!active,reload,busy]);
 useEffect(()=>{
  if(visible)summary(station.state,station.takes?.length||0,station.datasets);
 },[station,summary,visible]);
 useEffect(()=>{
  if(station.collection?.last_take&&!station.collection.active)
   setReceipt({id:station.collection.last_take,status:'SUCCEEDED',task_id:station.collection.task_id});
 },[station.collection?.last_take,station.collection?.active]);
 // Only the tab that launched a successful recording preselects its dataset.
 // Do not navigate, train, or switch the operator's teleoperation profile.
 useEffect(()=>{
  if(!receipt?.id||prepared.current===receipt.id||station.state!=='idle')return;
  const take=station.takes?.find(t=>t.id===receipt.id);
  const dataset=station.datasets?.find(d=>d.repo_id===take?.dataset_id);
  if(dataset?.ready&&dataset.split==='train'){
   prepared.current=receipt.id;
   handoff?.('prepare',dataset);
  }
 },[receipt?.id,station,handoff]);
 useEffect(()=>{
  if(!visible||!unresolved(receipt)||active?.id===receipt.id)return;
  let done=false;
  api.run(receipt.id).then(row=>{if(!done)setReceipt(row);}).catch(()=>{});
  return ()=>{done=true;};
 },[visible,consoleState,receipt?.id]);
 // Only the tab that received the arm response can dispatch this click.
 // Polling, reloading a page or seeing another tab's recorder never starts motion.
 function onArm(response){
  requested.current={id:response.arm_id,dispatching:false};
  setStarting(true);
  setStation(response);
  setReceipt(null);setError('');
 }
 function clearRequest(){
  requested.current=null;
  setStarting(false);
 }
 useEffect(()=>{
  const intent=requested.current;
  if(!intent)return;
  if(!visible||station.arm_id!==intent.id||station.id||!['warming','armed'].includes(station.state)){
   clearRequest();
   return;
  }
  if(station.state==='armed'&&!busy&&!intent.dispatching){
   intent.dispatching=true;
   void command('start',intent);
  }
 },[station,visible,busy]);
 useEffect(()=>()=>{requested.current=null;},[]);
 async function command(action,intent){
  if(busy)return;
  setBusy(true);setError('');
  try{
   if(action==='start'){
    const [fresh,recorder]=await Promise.all([api.status('physical'),request('/skills',{target:'physical'})]);
    if(intent&&requested.current!==intent)return;
    if(recorder.state!=='armed'||recorder.id||recorder.task_id!==task.id||recorder.revision!==task.revision||
       (intent&&recorder.arm_id!==intent.id))
     throw new Error('The recorder selection changed. Check the active recording.');
    const blocked=runReason(fresh,task,catalog.tasks);
    if(blocked)throw new Error(blocked);
    const run=await api.start(task.id,task.revision,'planning','physical',undefined,callRevisions(task.root,catalog.tasks));
    setReceipt(run);
   }else if(mine)setReceipt(await api[action](active.id));
  }catch(e){setError(translate(e));}
  finally{if(intent&&requested.current===intent)clearRequest();setBusy(false);}
 }
 const url=new URL(editorUrl,location.href);
 if(current)url.searchParams.set('task',current.id);
 url.searchParams.set('target','physical');
 function choose(key,next){
  const storage='ax4lab.mtc.last_task.'+key;
  const candidates=inProject(key);
  if(next===undefined){
   let last;
   try{last=localStorage.getItem(storage);}catch{/* Private browsing. */}
   next=candidates.find(t=>t.id===last)?.id??candidates.find(t=>t.id===id)?.id??candidates[0]?.id??'';
  }
  const revision=candidates.find(t=>t.id===next)?.revision;
  if(next)try{localStorage.setItem(storage,next);}catch{/* Private browsing. */}
  setProject(key);setChosen(next);setExpected(null);setError('');
  remember?.({project:key,id:next,revision});
 }
 const selectionFields=<>
  <div className="skill-source">
   <Picker label="Project" value={filter} disabled={busy||locked} onChange={key=>choose(key)}
    options={[[ '*','All projects'],...folders.map(p=>[p.id,p.name]),
     ...(!inProject('').length?[]:[['','Unfiled']])]}/>
   <Picker label="Saved task" value={task.id} disabled={busy||locked} onChange={next=>choose(filter,next)}
    options={[[ '',rows.length?'Choose a task':'No saved tasks'],...rows.map(t=>[t.id,displayLabel(t.name)+' · r'+t.revision])]}/>
   <div className="skill-tools">
    <button type="button" title="Refresh tasks" aria-label="Refresh tasks" disabled={busy} onClick={()=>{setError('');setReload(n=>n+1);}}><RefreshCw size={15}/></button>
    <a className="btn" href={url.href} target="_blank" rel="noopener">MTC editor <ExternalLink size={14}/></a>
   </div>
  </div>
  {mismatch&&!locked&&current&&<button onClick={()=>choose(filter,id)}>Use latest · r{current.revision}</button>}
  {error&&<p role="alert">{error}</p>}
 </>;
 const controls=<>
  {!batch&&station.state==='armed'&&!station.id&&!starting&&!busy&&<div className="skill-tools">
   <button className="primary" disabled={!!reason||busy||!!active||unresolved(receipt)||!station.revision} onClick={()=>command('start')}>
    <Play size={15}/>Run robot</button>
   <span>{reason||'Physical execution · '+task.name+' · r'+task.revision}</span>
  </div>}
  {(mine||receipt&&!batch)&&<div className="skill-tools" role="status">
   <strong>{mine?active.status:receipt.status} · {mine?active.task_id:receipt.task_id}</strong>
   {mine&&<>
    {active.status==='RUNNING'&&['RUNNING','PAUSED'].includes(active.pause_state)&&<button disabled={busy}
     onClick={()=>command(active.pause_state==='PAUSED'?'resume':'pause')}>
     <Pause size={14}/>{active.pause_state==='PAUSED'?'Resume':'Pause'}</button>}
    <button disabled={busy} onClick={()=>command('cancel')}><Square size={14}/>Cancel run</button>
   </>}
  </div>}
 </>;
 return <>
  <style>{styles}</style>
  <PhysicalSkills task={task} revision={task.revision} physical={!reason} active={!!active}
   workspace={{visible,catalog,Picker,onStatus:setStation,hint:reason,selection:selectionFields,controls,handoff,projectId,episodeCount,onArm,starting,clearRequest}}/>
 </>;
}

// Mount once per workspace. Switching tabs preserves edits and stops preview polling.
export function mount(panel,{apiBase,editorUrl,summary,handoff,episodeCount,remember}){
 connectWorkspace(apiBase);
 const root=createRoot(panel);
 let selection={id:'',revision:null};
 return (visible,next)=>{
  if(next)selection=next;
  root.render(<BridgeSkills {...{visible,selection,editorUrl,summary,handoff,episodeCount,remember}}/>);
 };
}
