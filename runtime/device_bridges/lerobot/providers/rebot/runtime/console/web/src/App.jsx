import brandArtwork from './assets/ax4lab-logo-transparent.png';
import {LiveInstruction} from './components/VlaFields';
import {useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {AlertCircle,CheckCircle2,X,Pencil,WifiOff,Wifi,Download,Copy,Archive,RotateCcw,Eraser} from 'lucide-react';
import useConsole from './useConsole';
import useTransferGraph from './useTransferGraph';
import {authoredMtcGraph} from './mtcGraph';
import {transferGraph,transferDefaultPath,transferAddProblem,transferCanConnect,transferDetail} from './transferEditor';
import {capacity,createNode,findNode,flatten,LABELS,runDisplayState,STATUS,uid} from './model';
import {MTC_TASK_DEFAULT,MTC_TASK_VISION_BACKENDS,MTC_TASK_VISION_REQUIREMENTS,mtcTaskScope,editMtcTask} from './mtcTask';
import {LocaleProvider,LocaleSwitch,useLocale} from './i18n';
import {SelectionClipboard} from './components/SelectionTools';
import EditorPanels from './components/EditorPanels';
import ServiceStatus from './components/ServiceStatus';
import Toolbar from './components/Toolbar';
import Library from './components/Library';
import TreeCanvas from './components/TreeCanvas';
import TaskFlowCanvas from './components/TaskFlowCanvas';
import {hasSubgraphs,insertRow,stageEdit} from './taskNodes';
import {CanvasMode} from './components/CanvasControls';
import AddTaskRow from './components/AddTaskRow';
import Inspector from './components/Inspector';
import MtcTaskCanvas from './components/MtcTaskCanvas';
import MtcTaskInspector from './components/MtcTaskInspector';
import PhysicalSkills from './components/PhysicalSkills';
import './components/physicalSkills.css';
import ExecutionDock from './components/ExecutionDock';
import ExecutionTargets from './components/ExecutionTargets';
import Modal from './components/Modal';
import ConnectorModal from './components/ConnectorModal';
import GraspModels from './components/GraspModels';
import GraspStls from './components/GraspStls';
import GraspCameras from './components/GraspCameras';
import graspExample from '../../examples/grasp-candidate.json';
import printerPickExample from '../../examples/printer-pick.json';
const noErrors=[];
const taskExamples = [
 [graspExample,'파지 접근 예제 열기'],
 [printerPickExample,'프린터 스캔 자세 예제 열기'],
];
function download(name,content,type) {const url=URL.createObjectURL(new Blob([content],{type}));const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
export default function App() {return <LocaleProvider><SelectionClipboard><ConsoleApp/></SelectionClipboard></LocaleProvider>;}
function ConsoleApp() {
 const {t,message,displayLabel}=useLocale();const c=useConsole();const [modal,setModal]=useState(null);const [name,setName]=useState('');const [format,setFormat]=useState('json');const [content,setContent]=useState('');const [mobilePanel,setMobilePanel]=useState('canvas');const [historyRun,setHistoryRun]=useState(null);
 const [mtcPreset,setMtcPreset]=useState('blank');
 const [folder,setFolder]=useState('');
 const [mtcStage,setMtcStage]=useState(null);
 const [mtcEditor,setMtcEditor]=useState(null);
 const [openMtcNode,setOpenMtcNode]=useState(null);
 const [graphSelection,setGraphSelection]=useState(null);
 const [nativeLocation,setNativeLocation]=useState(null);
 const [layoutEpoch,setLayoutEpoch]=useState(0);
 const [simple,setSimple]=useState(false);
 const close=()=>{if(!c.busy)setModal(null);};
 const [dockTab,setDockTab]=useState("events");
 const [page,setPage]=useState(()=>window.location.hash);
 const managementPage=['#grasp-models','#grasp-stls','#grasp-cameras','#vision'].includes(page);
 const [link]=useState(()=>new URLSearchParams(window.location.search));
 const linkedTask=link.get('task');
 const linkedMtc=link.get('new')==='mtc';
 const [linkedView,setLinkedView]=useState(()=>linkedTask&&!linkedMtc&&!c.dirty?'loading':null);
 const openedLink=useRef(false);
 const openLinkedTask=async()=>{
  setLinkedView('loading');
  const loaded=await c.load(linkedTask,{force:true});
  setLinkedView(loaded?null:'error');
 };
 useEffect(()=>{
  if((!linkedTask&&!linkedMtc)||openedLink.current||managementPage)return;
  openedLink.current=true;
  if(linkedMtc){
   const nextUrl=new URL(window.location.href);
   nextUrl.searchParams.delete('new');
   window.history.replaceState(window.history.state,'',nextUrl);
   const open=()=>{c.newTask(t('새 MTC 작업'),'blank');setMobilePanel('canvas');setHistoryRun(null);};
   if(c.dirty)setModal({type:'discard',action:open});
   else open();
   return;
  }
  if(c.dirty){
   if(linkedTask!==c.task.id)setModal({type:'discard',action:openLinkedTask});
  }else openLinkedTask();
 },[linkedTask,linkedMtc,managementPage,c.task.id,c.dirty,c.revision,c.load,c.newTask,t]);
 useEffect(()=>{
  const onHash=()=>{setPage(window.location.hash);setModal(null);};
  window.addEventListener('hashchange',onHash);
  return ()=>window.removeEventListener('hashchange',onHash);
 },[]);
 const guarded=action=>c.dirty?setModal({type:'discard',action}):action();
 const names={new:'새 작업',newMtc:'새 MTC 작업',duplicate:'작업 복제',rename:'작업 이름 변경'};
 const openNaming=type=>{
  c.clearNotice();
  setFolder(c.projectId||'');
  setName(type==='duplicate'?t('{name} 복사본',{name:displayLabel(c.task.name)}):type==='rename'?displayLabel(c.task.name):t(names[type]));
  if(type==='newMtc')setMtcPreset('blank');
  setModal({type});
 };
 const dialogError=c.notice?.kind==='error'?<div role="alert" className="field-error">{message(c.notice.message)}</div>:null;
 const validationCurrent=c.validation?.serial===c.serial;
 const errors=validationCurrent?c.validation.errors:noErrors;
 const {planOnly,nativePlanOnly,transferPlanOnly,mtcTaskProblem}=c;
 const savedTask=c.tasks.find(row=>row.id===c.task.id&&row.revision===c.revision);
 const pickArm=savedTask?.pick_arm;
 const autoReset=!c.dirty&&!planOnly&&!c.archived&&(savedTask?.resets_specimen||pickArm);
 const emptySide=(!c.activeRun&&!c.dirty&&!planOnly&&c.backend.environment!=='isaac_sim')
  ?c.backend.attachment?.split('_')[0]:null;
 const planning=planOnly&&(c.backend.mode==='planning'||c.backend.mode==='simulation'&&nativePlanOnly&&!transferPlanOnly);
 const nativeReady=!nativePlanOnly||c.backend.native_plan_ready;
 const transferReady=!transferPlanOnly||c.backend.plan_ready;
 const connectionLabel=c.reconnecting?'재연결 중…':c.backend.connected?(planning&&nativeReady&&transferReady?'계획 준비됨':c.backend.ready?'연결됨':'준비 대기'):'연결 끊김';
 const plannerMessage=!nativeReady?c.backend.native_plan_message:!transferReady?c.backend.plan_message:'';
 const connectionMessage=c.backend.connected&&planning?plannerMessage||connectionLabel:c.backend.message;
 const executionRecovery=c.backend.execution_recovery;
 const missingPoses=useMemo(()=>{
  if(!c.backend.connected||!c.states.available)return [];
  const saved=new Set(c.states.states);
  const missing=new Set();
  for(const {node:{type,params}} of flatten(c.task.root)){
   const poses=type==='MoveTo'?[params.state]:type==='MtcMerge'?[params.left_state,params.right_state]:
    type==='MtcTransfer'&&params.through_home_to?[params.through_home_to]:[];
   for(const pose of poses)if(pose&&!saved.has(pose))missing.add(pose);
  }
  return [...missing];
 },[c.task.root,c.states,c.backend.connected]);
 const normalRunBusy=executionRecovery?.state==='busy'&&['STARTING','RUNNING','CANCELING'].includes(c.activeRun?.status);
 const executionBlocked=c.backend.mode==='planning'&&executionRecovery&&executionRecovery.state!=='ready'&&!normalRunBusy;
 const recoveryAllowed=c.backend.connected&&c.backend.recovery_supported&&(!executionRecovery||executionRecovery.recoverable===true);
 const recoveryMessage=c.backend.connected?(c.recoveryError||executionRecovery?.message||c.backend.message):c.backend.message;
 const recoveryTitle=c.recovering?'복구 중…':recoveryAllowed?'복구 필요':'실행 준비 필요';
 const pathType=node=>['MtcTask','MtcTransfer'].includes(node?.type);
 const nativeRoot=pathType(c.task.root)?c.task.root:null;
 const nativeNode=simple?null:openMtcNode?.taskId===c.task.id
  ?(pathType(c.selectedNode)&&openMtcNode.nodeId===c.selected?c.selectedNode:null)
  :nativeRoot;
 const focused=nativeNode&&openMtcNode?.taskId===c.task.id&&openMtcNode.focus;
 const expanded=!simple&&!focused&&(hasSubgraphs(c.task)||!!nativeRoot&&!nativeNode);
 const transferNode=nativeNode?.type==='MtcTransfer'?nativeNode:null;
 const includeDefinition=expanded&&flatten(c.task.root).some(({node})=>node.type==='MtcTransfer'&&!node.params.mtc);
 const viewedRun=historyRun?(c.activeRun?.id===historyRun.id?c.activeRun:c.runs.find(run=>run.id===historyRun.id)||historyRun):c.activeRun||c.lastRun;
 const matchingRun=viewedRun?.task_id===c.task.id&&viewedRun.revision===c.revision&&!c.dirty?viewedRun:null;
 // Follow the executing owner even when the inspector is closed or editing a different path.
 const liveTransfer=useMemo(()=>matchingRun?.status==='RUNNING'&&matchingRun.id===c.activeRun?.id
  ?flatten(c.task.root).find(({node})=>node.type==='MtcTransfer'&&matchingRun.node_states?.[node.id]==='RUNNING')?.node:null,
  [matchingRun,c.activeRun?.id,c.task.root]);
 const transferReport=useTransferGraph({includeDefinition,liveTransfer,transfer:transferNode,taskId:c.task.id,revision:c.revision,dirty:c.dirty,run:c.activeRun,selectedRun:historyRun});
 const progress=transferReport.progress;
 const liveLabel=progress?.stages.length
  ?progress.stages.map(stage=>stage.position+'/'+stage.total+' · '+displayLabel(stage.name)).join(' / ')
  :progress?.phase.replaceAll('_',' ');
 const transferSpec=transferNode?(transferNode.params.mtc??transferReport.defaultMtc):null;
 const nativeSpec=useMemo(()=>transferNode?transferGraph(transferSpec):nativeNode?(nativeNode.params.mtc_task??MTC_TASK_DEFAULT):null,[transferSpec,transferNode,nativeNode]);
 const nativeKey=nativeNode?`${c.task.id}:${nativeNode.id}`:null;
 const nativeScope=nativeSpec?mtcTaskScope(nativeSpec,nativeLocation?.key===nativeKey?nativeLocation.path:transferNode?transferDefaultPath(transferSpec):[]):null;
 const nativePath=nativeScope?.path??[];
 const graphKey=nativeKey?`${nativeKey}:${nativePath.join('/')}`:null;
 const navigateNative=path=>{setNativeLocation({key:nativeKey,path});setMobilePanel('canvas');};
 const openNativeChildren=useCallback(id=>navigateNative([...nativePath,id]),[graphKey]);
 const storedSelection=graphSelection?.key===graphKey?graphSelection.value:null;
 const nativeSelection=storedSelection?.kind==='stage'
  ?(nativeScope?.graph.nodes.some(node=>node.id===storedSelection.id)?storedSelection:null)
  :storedSelection?.kind==='edge'
   ?(nativeScope?.graph.edges.some(edge=>edge.from===storedSelection.from&&edge.to===storedSelection.to)?storedSelection:null):null;
 const selectNative=value=>setGraphSelection({key:graphKey,value});
 const editNative=change=>{
  try {return c.edit(stageEdit({owner:nativeNode,path:nativePath,transfer:transferSpec},change,t));}
  catch(error){c.notify({kind:'error',message:error.message});return false;}
 };
 const selectTransfer=(id,updatedSpec)=>{
  const spec=updatedSpec??findNode(c.task,transferNode.id)?.node.params.mtc??transferSpec;
  const branch=spec?.branches.find(b=>b.id===id||b.stages.some(s=>s.id===id));
  const path=branch?[branch.id]:[];
  setNativeLocation({key:nativeKey,path});
  setGraphSelection({key:`${nativeKey}:${path.join('/')}`,value:branch?.id!==id&&id?{kind:'stage',id}:null});
 };
 const selectedTransferId=nativeSelection?.kind==='stage'?nativeSelection.id:nativeScope?.owner?.id;
 const transferInspector=transferNode?{inline:expanded,onShowOwner:()=>showMtcNode(null),transferId:transferNode.id,defaultMtc:transferReport.defaultMtc,selectedId:selectedTransferId,select:selectTransfer,compact:true,
  graph:nativeScope.graph,onGraphEdit:editNative,inside:!!nativePath.length,onOpenChildren:openNativeChildren}:null;
 const transferStages=useMemo(()=>authoredMtcGraph(transferSpec,null,transferReport.solution)?.stages,[transferSpec,transferReport.solution]);
 const transferDescription=useCallback(stage=>transferDetail(transferSpec,stage,t),[transferSpec,t]);
 const transferAdapter=useMemo(()=>transferNode?{ordered:true,localLayout:true,rootLabel:displayLabel(transferNode.label),
  copy:(ids,owner)=>{
   const items=owner?.id?transferSpec.branches.find(b=>b.id===owner.id)?.stages:transferSpec.branches;
   return {kind:'transfer',branch:!!owner?.id,profile:transferSpec.grasp_profile,items:structuredClone(items.filter(item=>ids.includes(item.id)))};
  },
  problem:!transferSpec?(transferReport.graphUnavailable?'MTC 이송 그래프를 불러올 수 없습니다.':'이송 정의를 불러오는 중입니다.'):!transferSpec.branches.length?'저장하려면 브랜치를 하나 이상 추가하세요.':transferSpec.branches.some(b=>!b.stages.length)?'저장하려면 각 브랜치에 단계를 하나 이상 추가하세요.':'',
  caption:transferReport.solution?'최근 MTC 계획':transferReport.stale?'최근 계획은 현재 작업과 일치하지 않습니다.':transferReport.statusUnavailable?'MTC 계획 상태를 확인할 수 없습니다.':'MTC 단계 구성',
  canConnect:transferCanConnect,describe:transferDescription,reports:transferStages,
  running:progress?.ownerId===transferNode.id?progress.stages:null}:null,[transferNode,transferSpec,transferReport.solution,transferReport.graphUnavailable,transferReport.stale,transferReport.statusUnavailable,progress,transferStages,transferDescription,displayLabel]);

 const showMtcNode=(id,focus=false)=>{if(id)setSimple(false);setOpenMtcNode({taskId:c.task.id,nodeId:id,focus});setMobilePanel('canvas');};
 const openRow=useCallback(anchorId=>{c.notify(null);setModal({type:'addRow',anchorId});},[c.notify]);
 const addRow=(anchor,row,where)=>{
  if(!c.edit(insertRow(c.task,anchor,row,where)))return;
  c.select(row.id);
  setGraphSelection(null);
  setOpenMtcNode({taskId:c.task.id,nodeId:pathType(row)?row.id:null});
  setMobilePanel('canvas');
  close();
 };
 const selectItem=(item,edge)=>{
  const {owner,node,scope}=item;
  c.select(owner.id);
  showMtcNode(scope?owner.id:null);
  if(scope){
   const key=c.task.id+':'+owner.id;
   setNativeLocation({key,path:scope.path});
   const value=edge&&!scope.transfer?{kind:'edge',from:edge.source.split('/').at(-1),to:node.id}:{kind:'stage',id:node.id};
   setGraphSelection({key:key+':'+scope.path.join('/'),value});
  }
  setMobilePanel('inspector');
 };
 useEffect(()=>{
  const handle=event=>{if(!(event.ctrlKey||event.metaKey)||modal||managementPage||event.target.closest?.('[role="dialog"]'))return;
   if(event.key.toLowerCase()==='s'){event.preventDefault();if(!c.busy&&!c.archived)c.save();return;}
   if(['INPUT','TEXTAREA','SELECT'].includes(event.target.tagName))return;
   if(event.key.toLowerCase()==='z'){event.preventDefault();if(!c.busy)event.shiftKey?c.redo():c.undo();}
  };window.addEventListener('keydown',handle);return()=>window.removeEventListener('keydown',handle);
 },[c,modal,managementPage]);
 const add=(item,preparedNode)=>{
  let parent=c.selectedNode;
  if(parent&&capacity(parent)===0){
   const container=findNode(c.task,parent.id)?.parent;
   if(container&&capacity(container)>1)parent=container;
  }
  const node=preparedNode??createNode(item.type,item.defaults,t(LABELS[item.type]));
  const wrapper=parent&&capacity(parent)===0?createNode('Sequence',undefined,t(LABELS.Sequence)):undefined;
  if(c.edit({type:'add',id:parent?.id,node,wrapper})){
   c.select(node.id);
   if(pathType(node))showMtcNode(node.id);
   else {setOpenMtcNode(null);setMobilePanel('inspector');}
   return true;
  }
  return false;
 };
 const addStage=stageType=>{
  const id=uid('stage');
  if(!nativeNode&&(expanded||simple)&&c.selectedNode?.type==='MtcTask'){
   const owner=c.selectedNode.id,key=c.task.id+':'+owner;
   if(c.edit({type:'editMtcTask',id:owner,change:{type:'add',id,stageType,path:[]}})){
    showMtcNode(owner);
    setNativeLocation({key,path:[]});
    setGraphSelection({key:key+':',value:{kind:'stage',id}});
   }
   return;
  }
  if(!nativeNode){
   const node=createNode('MtcTask',undefined,t(LABELS.MtcTask));
   node.params.mtc_task=editMtcTask(node.params.mtc_task,{type:'add',id,stageType});
   if(add({type:'MtcTask'},node)){
    setNativeLocation({key:`${c.task.id}:${node.id}`,path:[]});
    setGraphSelection({key:`${c.task.id}:${node.id}:`,value:{kind:'stage',id}});
   }
   return;
  }
  if(editNative({type:'add',id,stageType,after:nativeSelection?.kind==='stage'?nativeSelection.id:null})){selectNative({kind:'stage',id});setMobilePanel('canvas');}
 };
 const exportXml=async()=>{const xml=await c.exportXml();if(xml){download(`${c.task.id}.xml`,xml,'application/xml');close();}};
 if(linkedView&&!managementPage){
  const failed=linkedView==='error';
  return <main className="app-shell"><div className={failed?'notice error':'notice'} role={failed?'alert':'status'}>
   <span>{t(failed?'작업 “{id}”을 열 수 없습니다.':'작업 “{id}”을 불러오는 중…',{id:linkedTask})}
    {failed&&c.notice?.message&&` ${message(c.notice.message)}`}</span>
   {failed&&<><button onClick={openLinkedTask}>{t('다시 시도')}</button><button onClick={()=>{
    const url=new URL(window.location.href);url.searchParams.delete('task');
    window.history.replaceState(window.history.state,'',url);c.clearNotice();setLinkedView(null);
   }}>{t('편집기로 돌아가기')}</button></>}
  </div></main>;
 }
 return <div className="app-shell">
  <header className="app-header"><h1 className="brand">
   <img className="brand-logo" src={brandArtwork} alt="" width="38" height="38" />
   <span className="brand-name">AX4LAB Motion</span></h1><div className="current-task"><button className="task-title" aria-label={t('작업 이름 변경')} title={displayLabel(c.task.name)} disabled={c.busy||c.archived} onClick={()=>openNaming('rename')}><span>{displayLabel(c.task.name)}</span><Pencil size={13}/></button><span className={`save-status ${c.dirty?'dirty':''}`}>{c.archived?t('보관됨'):c.revision===null?t('초안 · 저장 안 됨'):c.dirty?t('수정됨'):`r${c.revision}`}</span></div>{c.targets?<ExecutionTargets targets={c.targets} target={c.target} onSelect={c.chooseTarget} onReconnect={c.reconnectTarget} busy={c.busy} reconnecting={c.reconnecting} activeRun={c.activeRun}/>:<button type="button" aria-label={t('연결')} onClick={()=>setModal({type:'connector'})} className={`connection ${c.backend.connected?'connected':''}`} title={message(connectionMessage)}>{c.backend.connected?<Wifi size={16}/>:<WifiOff size={16}/>}<span>{t(connectionLabel)}</span></button>}
  {(c.backend.recovery_required||executionBlocked||c.recovering||c.recoveryError)&&<div className="mtc-recovery" role="alert" aria-label={t('MTC 복구 상태')}>
   <AlertCircle size={16}/><div className="mtc-recovery-text"><strong>{t(recoveryTitle)}</strong><span title={message(recoveryMessage)}>{message(recoveryMessage)}{!c.backend.connected&&<> {t('Retry reconnects the selected target.')}</>}</span></div>
   {c.backend.connected&&!recoveryAllowed&&globalThis.__REBOT_CONSOLE__?.managedSession&&c.target!=='isaac'&&
    <a className="service-link" href={"/lerobot#service-"+(/camera|vision|grasp/i.test(recoveryMessage)?"vision":/motor|controller|torque/i.test(recoveryMessage)?"controller":"planning")} target="_blank" rel="noopener">{t('Services')} ↗</a>}
   <button type="button" onClick={c.recover} disabled={c.busy||!!c.activeRun||!recoveryAllowed} aria-label={t('MTC 복구')} title={recoveryAllowed?t('현재 자세와 시편을 유지하고 중단 상태를 해제합니다.'):message(recoveryMessage)}><RotateCcw size={14}/>{t(c.recovering?'복구 중…':'복구')}</button>
  </div>}
  {!c.targets&&c.backend.reconnect_supported&&<button type="button" className="connection" aria-label={t('MTC 재연결')} title={t('MTC 재연결')} onClick={c.reconnect} disabled={c.busy||!!c.activeRun}><RotateCcw size={16}/><span>{t('재연결')}</span></button>}
  <LocaleSwitch/>
  </header>
  {c.reconnectError&&<div className="notice error" role="alert"><AlertCircle size={17}/><span>{message(c.reconnectError)}</span></div>}
  {page==='#grasp-models'?<GraspModels target={c.target} activeRun={c.activeRun}/>:page==='#grasp-stls'?<GraspStls activeRun={c.activeRun} task={linkedView?null:c.task}/>:['#vision','#grasp-cameras'].includes(page)?<GraspCameras target={c.target} activeRun={c.activeRun}/>:<>
  <Toolbar pickArm={pickArm} targets={c.targets} busy={c.busy} archived={c.archived} dirty={c.dirty} taskId={c.task.id} planOnly={planOnly} nativePlanOnly={nativePlanOnly} transferPlanOnly={transferPlanOnly} mtcTaskProblem={mtcTaskProblem} revision={c.revision} backend={c.backend} activeRun={c.activeRun} validated={c.validated} canUndo={!!c.history.past.length} canRedo={!!c.history.future.length}
   onNew={()=>guarded(()=>openNaming('new'))} onNewMtc={()=>guarded(()=>openNaming('newMtc'))} onSave={c.save} onImport={()=>guarded(()=>{c.clearNotice();setContent('');setModal({type:'import'});})} onExport={()=>setModal({type:'export'})} onValidate={c.validate} onRun={(target,emptyPick)=>{setHistoryRun(null);c.run(target,emptyPick);}} onPause={c.pause} onResume={c.resume} onCancel={c.cancel} onUndo={c.undo} onRedo={c.redo} onLayout={()=>expanded||transferNode?setLayoutEpoch(x=>x+1):nativeNode?editNative({type:'arrange'}):c.edit({type:'layout'})}/>
  {c.remoteRevision&&!c.notice?.conflict&&<div className="notice" role="status"><span>{t('서버에 새 리비전 r{remote}가 있습니다. 현재 화면은 r{local}입니다.',{remote:c.remoteRevision,local:c.revision})}</span><button disabled={c.busy} onClick={()=>guarded(()=>c.load(c.task.id,{force:true}))}>{t('서버 버전 열기')}</button></div>}
  {c.notice&&<div className={`notice ${c.notice.kind}`} role={c.notice.kind==='error'?'alert':'status'}>{c.notice.kind==='error'?<AlertCircle size={17}/>:<CheckCircle2 size={17}/>}<span>{message(c.notice.message)}</span>{c.notice.conflict&&<><button onClick={()=>guarded(()=>c.load(c.task.id,{force:true}))}>{t('서버 버전 열기')}</button><button onClick={()=>openNaming('duplicate')}>{t('복사본 만들기')}</button></>}<button onClick={c.clearNotice} aria-label={t('알림 닫기')}><X size={16}/></button></div>}
  {c.archived&&<div className="archive-notice" role="status"><Archive size={15}/><span>{t('보관된 작업은 읽기 전용입니다. 편집하거나 실행하려면 복원하세요.')}</span></div>}
  {missingPoses.length>0&&<div className="notice" role="status"><AlertCircle size={16}/><span>{t('저장 자세 없음: {poses}',{poses:missingPoses.join(', ')})}</span></div>}
  <nav className="mobile-panels" aria-label={t('편집 패널')}>{[['library',nativeNode?'작업 · 단계 · 노드':'작업 · 노드'],['canvas',nativeNode?'MTC 그래프':'트리'],['inspector','속성']].map(([key,label])=><button key={key} className={mobilePanel===key?'active':''} onClick={()=>setMobilePanel(key)}>{t(label)}</button>)}</nav>
  {c.activeRun?.vla&&c.activeRun.status==='RUNNING'&&
   <LiveInstruction key={c.activeRun.vla.play_id} run={c.activeRun}/>}
  <CanvasMode.Provider value={{simple,change:value=>{setSimple(value);setMobilePanel('canvas');}}}>
  <EditorPanels panel={mobilePanel}>
   <Library onAddRow={()=>openRow(c.selected)} projects={c.projects} projectId={c.projectId} onEditProjects={c.editProjects}
            tasksAvailable={c.tasksAvailable} tasks={c.tasks} task={c.task} revision={c.revision} dirty={c.dirty} archived={c.archived} catalog={c.catalog} busy={c.busy} onLoad={id=>{if(id!==c.task.id)guarded(async()=>{const loaded=await c.load(id);setHistoryRun(null);if(loaded){setOpenMtcNode(null);if(loaded.task.root?.type==='MtcTask')setMobilePanel('canvas');}});}} onDuplicate={()=>openNaming('duplicate')} onArchive={()=>guarded(()=>{c.clearNotice();setModal({type:'archive'});})} onRestore={c.restore} onDelete={()=>{c.clearNotice();setModal({type:'delete'});}} onAdd={add} inlineTransfer={expanded?transferSpec:null} nativeMtc={nativeSpec} nativePath={nativePath} variantProblem={transferNode?variant=>transferAddProblem(transferSpec,nativePath,variant):undefined} onAddStage={addStage}/>
   {expanded?<TaskFlowCanvas key={c.task.id} progress={progress} liveLabel={liveLabel} trajectories={c.trajectories.trajectories} onAddRow={openRow} task={c.task} tasks={c.tasks} run={matchingRun} errors={errors} selected={c.selected}
    native={nativeNode?{id:nativeNode.id,label:nativeNode.label,selection:nativeSelection,path:nativePath,crumbs:nativeScope.breadcrumbs,navigate:navigateNative,
     status:Object.fromEntries((transferStages??[]).filter(s=>s.solved).map(s=>[s.id,'PLANNED']))}:null}
    defaultMtc={transferReport.defaultMtc} onItem={selectItem} onEdit={c.edit} onError={message=>c.notify({kind:'error',message})}
    onFocus={()=>showMtcNode(nativeNode.id,true)} onBack={()=>showMtcNode(null)} arrange={layoutEpoch} blocked={c.busy||c.archived}/>
    :nativeNode?
    <MtcTaskCanvas key={`${graphKey}:canvas:${layoutEpoch}`} adapter={transferAdapter} spec={nativeScope.graph} rootSpec={nativeSpec} path={nativePath} owner={nativeScope.owner??(transferNode?{type:transferSpec?.strategy==='alternatives'?'Alternatives':'Fallbacks'}:null)} breadcrumbs={nativeScope.breadcrumbs} onNavigate={navigateNative} onOpenChildren={openNativeChildren} operation={nativeNode.params.operation??'plan'} selection={nativeSelection} onSelect={selectNative} onEdit={editNative} onRevealInspector={()=>setMobilePanel('inspector')} onBack={()=>showMtcNode(null)} busy={c.busy||c.archived}/>
    :
    <TreeCanvas key={c.task.id} progress={progress} liveLabel={liveLabel} tasks={c.tasks} task={c.task} selected={c.selected} onAddRow={openRow}
     onSelect={simple?id=>{c.select(id);showMtcNode(null);setMobilePanel('inspector');}:c.select} onInspectStage={setMtcStage} onMtcEditor={setMtcEditor} onRevealMtcInspector={()=>setMobilePanel('inspector')} onEdit={c.edit} run={matchingRun} activeRun={c.activeRun} revision={c.revision} dirty={c.dirty} errors={errors} busy={c.busy||c.archived} trajectories={c.trajectories.trajectories} onOpenMtc={showMtcNode}/>
   }
   {nativeNode?
transferNode?<Inspector key={`${graphKey}:inspector`} tasks={c.tasks} task={c.task} node={transferNode} mtcEditor={transferInspector} mtcStage={transferReport.solution?.stages?.find(s=>s.id===selectedTransferId)} catalog={c.catalog} states={c.states} trajectories={c.trajectories} errors={errors} onEdit={c.edit} onSelect={c.select} busy={c.busy||c.archived}/>:<MtcTaskInspector key={`${graphKey}:inspector`} task={c.task} node={nativeNode} spec={nativeScope.graph} rootSpec={nativeSpec} owner={nativeScope.owner} onOpenChildren={openNativeChildren} selection={nativeSelection} onEdit={editNative} onEditTask={c.edit} errors={errors} busy={c.busy||c.archived}/>
    :
    <Inspector tasks={c.tasks} task={c.task} node={c.selectedNode} mtcStage={mtcStage} mtcEditor={mtcEditor} catalog={c.catalog} states={c.states} trajectories={c.trajectories} errors={errors} onEdit={c.edit} onSelect={c.select} onOpenMtc={showMtcNode} busy={c.busy||c.archived}/>
   }
  </EditorPanels>
  </CanvasMode.Provider>
  <div className="execution-context"><span className={`mode-dot ${c.backend.mode==='planning'&&c.backend.environment!=='isaac_sim'&&!planOnly?'physical':''}`}/><span>{t(planning?'MTC 경로 계획 · 로봇 이동 없음':c.backend.environment==='isaac_sim'?'Isaac Sim · MTC 계획 및 물리 실행':c.backend.mode==='planning'?'실제 로봇 · MTC 계획 및 실행':c.backend.mode==='simulation'?'동작 모의 · 로봇 이동 없음':'실행기 연결을 기다리는 중')}</span>{emptySide&&[emptySide,'auto'].includes(pickArm)&&<span role="status">{t(emptySide==='left'?'왼손이 비어 있을 때만 실행':'오른손이 비어 있을 때만 실행')}</span>}{liveLabel&&<span className="live-phase" role="status" aria-live="polite" title={liveLabel}>{liveLabel}</span>}
   {c.backend.mode==='planning'&&<>
    {!c.activeRun&&autoReset&&<span className="reset-hint">{t('Auto reset on pickup')}</span>}
    <button type="button" className="specimen-reset" onClick={c.resetSpecimen} disabled={c.busy||!!c.activeRun||!c.backend.connected}
      title={t('Clear the task point cloud and collision object after retrieving the specimen. No robot motion.')}>
     <Eraser size={14}/>{t('Reset specimen')}
    </button>
   </>}
   {c.activeRun&&<span className="context-run">{t(STATUS[runDisplayState(c.activeRun)])} · {c.activeRun.id}</span>}<ServiceStatus backend={c.backend} target={c.target}/></div>
  <ExecutionDock skills={<PhysicalSkills task={c.task} revision={c.revision} dirty={c.dirty} physical={c.target==='physical'&&c.backend.mode==='planning'&&!planOnly} active={!!c.activeRun}/>} initialTab={dockTab} onTabChange={setDockTab} environment={c.backend.environment} localEvents={c.localEvents} run={viewedRun} runs={c.runs} validation={c.validation} validationCurrent={validationCurrent} onValidate={c.validate} onSelectNode={c.select} onInspectRun={async id=>setHistoryRun(await c.inspectRun(id))} busy={c.busy}/>
  </>}
  {modal?.type==='addRow'&&<AddTaskRow catalog={c.catalog} task={c.task} anchorId={modal.anchorId}
   onClose={close} onAdd={addRow} busy={c.busy||c.archived} error={dialogError}/>}
  {modal?.type==='connector'&&<ConnectorModal onClose={close}/>}
  {Object.hasOwn(names,modal?.type)&&<Modal title={t(names[modal.type])} onClose={close}><form onSubmit={event=>{
   event.preventDefault();if(!name.trim()||c.busy)return;
   if(modal.type==='rename')c.edit({type:'meta',values:{name:name.trim()}});
   else if(modal.type==='duplicate'){c.duplicate(name.trim(),folder);setHistoryRun(null);}
   else {c.newTask(name.trim(),modal.type==='newMtc'?mtcPreset:undefined,folder);setHistoryRun(null);setMobilePanel('canvas');}
   close();
  }}>
   <label className="modal-field">{t('작업 이름')}<input value={name} onChange={e=>setName(e.target.value)} autoFocus required maxLength={160}/></label>
   {modal.type!=='rename'&&c.projects?.folders.length>0&&<label className="modal-field">Project
    <select value={folder} onChange={e=>setFolder(e.target.value)}>
     <option value="">Unfiled</option>
     {c.projects.folders.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
    </select>
   </label>}
   {modal.type==='newMtc'&&<>
    <label className="modal-field">{t('작업 템플릿')}
     <select value={mtcPreset} onChange={event=>setMtcPreset(event.target.value)} aria-describedby="mtc-preset-hint">
      <option value="blank">{t('빈 작업')}</option>
      {Object.entries(MTC_TASK_VISION_BACKENDS).map(([backend,label])=><option value={backend} key={backend}>{label}</option>)}
     </select>
    </label>
    <p className="muted" id="mtc-preset-hint">{t(mtcPreset==='blank'?'빈 MTC 그래프를 엽니다. 라이브러리에서 단계를 추가하고 순서대로 연결하세요.':MTC_TASK_VISION_REQUIREMENTS[mtcPreset])}</p>
   </>}
   {modal.type==='new'&&<p className="muted">{t('새 초안을 엽니다. 노드를 추가한 뒤 저장하면 작업 목록에 보관됩니다.')}</p>}
   {modal.type==='duplicate'&&<p className="muted">{t('현재 내용을 별도의 초안으로 복사합니다. 저장하면 작업 목록에 추가됩니다.')}</p>}
   <footer><button type="button" onClick={close}>{t('닫기')}</button><button className="primary" type="submit" disabled={!name.trim()||c.busy}>{t(modal.type==='rename'?'변경':'초안 만들기')}</button></footer>
  </form></Modal>}
  {modal?.type==='discard'&&<Modal title={t('저장하지 않은 변경사항')} onClose={close}><p>{t('현재 초안을 저장하거나 변경사항을 버린 뒤 이동할 수 있습니다.')}</p>{dialogError}<footer><button disabled={c.busy} onClick={close}>{t('계속 편집')}</button><button disabled={c.busy} onClick={()=>{const action=modal.action;close();action();}}>{t('변경사항 버리고 이동')}</button><button className="primary" disabled={c.busy||c.archived} onClick={async()=>{const action=modal.action;if(await c.save()){setModal(null);action();}}}>{t('저장 후 이동')}</button></footer></Modal>}
  {modal?.type==='archive'&&<Modal title={t('작업 보관')} onClose={close}><p>{t('“{name}” 작업을 보관할까요? 보관함에서 언제든 복원할 수 있습니다.',{name:displayLabel(c.task.name)})}</p>{dialogError}<footer><button disabled={c.busy} onClick={close}>{t('닫기')}</button><button className="primary" disabled={c.busy} onClick={async()=>{if(await c.archive())setModal(null);}}>{t('보관')}</button></footer></Modal>}
  {modal?.type==='delete'&&<Modal title={t('작업 영구 삭제')} onClose={close}><p>{t('“{name}” 작업을 영구 삭제합니다. 이 작업은 되돌릴 수 없습니다. 실행 기록은 유지됩니다.',{name:displayLabel(c.task.name)})}</p>{dialogError}<footer><button disabled={c.busy} onClick={close}>{t('닫기')}</button><button className="danger-button" disabled={c.busy} onClick={async()=>{if(await c.remove()){setHistoryRun(null);setModal(null);}}}>{t('영구 삭제')}</button></footer></Modal>}
  {modal?.type==='import'&&<Modal title={t('작업 가져오기')} onClose={close}>
   <div className="example-import">{taskExamples.map(([example,label])=><button key={example.id} disabled={c.busy} onClick={async()=>{
    if(await c.importTask('json',JSON.stringify(example))){setHistoryRun(null);close();}
   }}>{t(label)}</button>)}</div>
   <label className="modal-field">{t('형식')}<select value={format} onChange={e=>setFormat(e.target.value)}><option value="json">{t('작업 JSON')}</option><option value="xml">BehaviorTree XML</option></select></label><label className="file-input">{t('파일 선택')}<input type="file" accept=".json,.xml,application/json,application/xml,text/xml" onChange={async e=>{const file=e.target.files?.[0];if(!file)return;if(file.size>1048576){c.notify({kind:'error',message:'1 MiB 이하 파일을 선택하세요.'});return;}setFormat(file.name.endsWith('.xml')?'xml':'json');setContent(await file.text());}}/></label><label className="modal-field">{t('또는 붙여넣기')}<textarea className="code-input" rows={10} value={content} onChange={e=>setContent(e.target.value)} placeholder={t(format==='json'?'작업 JSON을 붙여넣으세요.':'지원되는 BT XML을 붙여넣으세요.')}/></label>{c.notice?.kind==='error'&&<div role="status" className="field-error">{message(c.notice.message)}</div>}<footer><button onClick={close}>{t('닫기')}</button><button className="primary" disabled={!content.trim()||c.busy} onClick={async()=>{if(await c.importTask(format,content)){setHistoryRun(null);close();}}}>{t('가져오기')}</button></footer></Modal>}
  {modal?.type==='export'&&<Modal title={t('작업 내보내기')} onClose={close}>{dialogError}<div className="export-options"><button onClick={()=>{download(`${c.task.id}.json`,JSON.stringify(c.task,null,2),'application/json');close();}}><Download size={19}/><strong>{t('작업 JSON')}</strong></button><button onClick={exportXml} disabled={c.busy}><Download size={19}/><strong>BehaviorTree XML</strong></button><button onClick={async()=>{try{await navigator.clipboard.writeText(JSON.stringify(c.task,null,2));c.notify({kind:'success',message:'작업 JSON을 복사했습니다.'});close();}catch{c.notify({kind:'error',message:'클립보드를 사용할 수 없습니다. JSON 파일로 내보내세요.'});}}}><Copy size={19}/><strong>{t('JSON 복사')}</strong></button></div></Modal>}
 </div>;
}
