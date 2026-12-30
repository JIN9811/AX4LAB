import {translate} from './locale';
import {editMtcTask,MTC_TASK_DEFAULT,MTC_TASK_VISION_BACKENDS,MTC_TASK_VISION_TARGETS,mtcTaskPlanProblem,mtcTaskPosition,mtcTaskCount} from './mtcTask';
const contact={arm:'right',operation:'plan',frame:'world',x_mm:0,y_mm:0,z_offset_mm:0,pitch_deg:45,width_mm:0,travel_mm:5,seek_mm_s:2,contact_n:1.5,limit_n:6};
export const LABELS = {MoveUntilContact:'MoveUntilContact',ForceControlledMove:'ForceControlledMove',CallTask:'Call Task',Sequence:'순서 실행',Fallback:'대안 실행',Repeat:'반복',Retry:'재시도',MoveTo:'저장 자세 이동',Gripper:'그리퍼',Wait:'대기',ReplayTrajectory:'기록 궤적 재생',
  VLA:'VLA',GraspModel:'파지 모델 관리',GraspDetect:'파지 후보 검출',GraspCandidate:'파지 후보에 접근',MtcMerge:'양팔 경로 병합 계획',MtcTransfer:'MTC 시편 이송',MtcPrinterPick:'MTC 프린터 시편 파지',MtcTask:'MTC 작업'};
export const VLA_OPERATIONS={load:'Load',play:'Play loaded',load_play:'Load & play',unload:'Unload'};
export const DEFAULTS = {MoveUntilContact:contact,ForceControlledMove:{...contact,target_n:2,stroke_mm:10,direction_deg:0,speed_mm_s:6,gain_mm_s_n:1},CallTask:{task_id:''},Sequence:{},Fallback:{},ReplayTrajectory:{trajectory:'',speed:1.0},Repeat:{mode:'count',count:1,duration_s:10},Retry:{attempts:3},Wait:{seconds:1},MoveTo:{group:'left_arm',state:'',velocity:0.3,acceleration:0.3,gripper_mode:'preserve'},Gripper:{arm:'left',command:'open'},
  VLA:{operation:'load',target:'local',model:'',task_instruction:'',duration_s:30},
  GraspModel:{operation:'load'},GraspDetect:{group:'left_arm'},GraspCandidate:{group:'left_arm',mode:'plan',strategy:'selected',velocity:0.1,acceleration:0.1},
  MtcMerge:{left_state:'',right_state:'',velocity:0.1,acceleration:0.1},
  MtcTransfer:{arm:'auto',source:'table',destination:'utm_platen',operation:'plan'},
  MtcPrinterPick:{arm:'right',printer:'printer_right',operation:'plan',vision_backend:'graspnet'},MtcTask:{mtc_task:MTC_TASK_DEFAULT,operation:'plan',velocity:0.1,acceleration:0.1}};
export const MTC_TRANSFER_ZONES = {table:'작업대',utm_platen:'UTM 압반',scale_pan:'저울 팬',printer_left:'왼쪽 프린터 베드',printer_right:'오른쪽 프린터 베드'};
export const MTC_TRANSFER_DESTINATIONS = {...MTC_TRANSFER_ZONES,held_home:'파지 경로 끝점 · 후퇴점 / HOME'};
export const MTC_PRINTERS = {printer_left:MTC_TRANSFER_ZONES.printer_left,printer_right:MTC_TRANSFER_ZONES.printer_right};
export const MTC_HELD_SOURCES = {...MTC_PRINTERS,utm_platen:MTC_TRANSFER_ZONES.utm_platen};
export const MTC_PRINTER_VISION_BACKENDS = {graspnet:'GraspNet',yolo_foundationpose:MTC_TASK_VISION_BACKENDS.yolo_foundationpose};
export const MTC_TRANSFER_ARMS = {left:'왼팔',right:'오른팔',auto:'자동 배정'};
export const MTC_TRANSFER_OPERATIONS = {plan:'경로 계획만',run:'계획 후 이송'};
export const MTC_PRINTER_PICK_OPERATIONS = {plan:'경로 계획만',run:'계획 후 파지'};
export const isWorkerMtc = node => ['MoveUntilContact','ForceControlledMove','MtcTransfer','MtcPrinterPick'].includes(node.type);
export const STATUS = {IDLE:'상태:대기',RUNNING:'실행 중',PAUSING:'현재 동작을 마치는 중',PAUSED:'일시정지됨',SUCCESS:'성공',FAILURE:'실패',SKIPPED:'건너뜀',STARTING:'시작 중',CANCELING:'취소 확인 중',SUCCEEDED:'완료',FAILED:'실패',CANCELED:'취소 완료',UNKNOWN:'상태 확인 필요'};
export const unresolved = run => !!run && !['SUCCEEDED','FAILED','CANCELED'].includes(run.status);
export const runDisplayState = run => run.status==='RUNNING'&&['PAUSING','PAUSED'].includes(run.pause_state)?run.pause_state:run.status;
export const uid = (prefix='node') => `${prefix}-${crypto.randomUUID().slice(0,8)}`;
export const createNode = (type,defaults,label) => ({id:uid(),type,label:label||translate('en',LABELS[type]||type),params:structuredClone(defaults||DEFAULTS[type]||{}),children:[]});
export function createTask(name='New task',rootLabel='Workflow') {
  const root=createNode('Sequence'); root.label=rootLabel;
  return {schema_version:1,id:uid('task'),name,description:'',root,layout:{}};
}
export function createMtcTask(name,rootLabel,preset='blank',t=label=>label) {
  const root=createNode('MtcTask',undefined,rootLabel);
  if(Object.hasOwn(MTC_TASK_VISION_BACKENDS,preset)){
    const nodes=[
      {id:uid('stage'),type:'FixedState',name:t('현재 자세'),params:{state:'current'}},
      ...[['pregrasp','ompl'],['grasp','cartesian']].map(([target,solver])=>({
        id:uid('stage'),type:'MoveTo',name:t(MTC_TASK_VISION_TARGETS[target]),params:{backend:preset,target,solver},
      })),
    ];
    root.params.mtc_task={
      ...MTC_TASK_DEFAULT,nodes,edges:nodes.slice(1).map(({id},index)=>({from:nodes[index].id,to:id})),
      layout:Object.fromEntries(nodes.map(({id},index)=>[id,mtcTaskPosition(index)])),
    };
  }
  return {schema_version:1,id:uid('task'),name,description:'',root,layout:{}};
}
export function flatten(root,parent=null,depth=0) {
  if(!root) return [];
  return [{node:root,parent,depth},...root.children.flatMap(child=>flatten(child,root,depth+1))];
}
export const findNode = (task,id) => flatten(task.root).find(entry=>entry.node.id===id);
export const capacity = node => ['Sequence','Fallback'].includes(node.type)?256:['Repeat','Retry'].includes(node.type)?1:0;
// A saved task advertises its distinct action modes without sending its full tree.
export function callTarget(node,tasks) {
  return tasks.find(item=>item.id===(node.params.task_id??node.params.mtc?.during_grasp)&&!item.archived_at);
}
export function callRevisions(root,tasks) {
  const calls=flatten(root).filter(({node})=>node.type==='CallTask'||node.params.mtc?.during_grasp);
  if(!calls.length)return undefined;
  const revisions=Object.create(null);
  for(const {node} of calls){
    const item=callTarget(node,tasks);
    if(item)Object.assign(revisions,item.calls,{[item.id]:item.revision});
  }
  return revisions;
}
export function mtcRunRequirements(root,tasks=[]) {
  const entries=flatten(root);
  const nodes=entries.flatMap(entry=>{
    if(entry.node.type!=='CallTask')return [entry];
    const steps=callTarget(entry.node,tasks)?.call_profile;
    return steps?.length?steps.map(step=>({node:{...step,children:[]}})):[entry];
  });
  const native=nodes.filter(({node})=>node.type==='MtcTask');
  const transfer=nodes.some(({node})=>isWorkerMtc(node));
  const planOnly=(native.length>0||transfer)&&nodes.every(({node})=>{
    const maxChildren=capacity(node);
    if(maxChildren) return node.children.length>0&&node.children.length<=maxChildren;
    return node.children.length===0&&(node.type==='Wait'||node.type==='MtcTask'&&(node.params.operation??'plan')==='plan'||isWorkerMtc(node)&&node.params?.operation==='plan');
  });
  return {planOnly,nativePlanOnly:planOnly&&native.length>0,transferPlanOnly:planOnly&&transfer,
    mtcTaskProblem:entries.filter(({node})=>node.type==='MtcTask').map(({node})=>mtcTaskPlanProblem(node.params.mtc_task)).find(Boolean)};
}
export function canReparent(task,id,parentId) {
  const source=findNode(task,id); const target=findNode(task,parentId);
  if(!source?.parent || !target || id===parentId || source.parent.id===parentId) return false;
  if(flatten(source.node).some(entry=>entry.node.id===parentId)) return false;
  if(target.node.children.length>=capacity(target.node)) return false;
  return target.depth+1+Math.max(...flatten(source.node).map(entry=>entry.depth))<24;
}
export function autoLayout(task) {
  const positions={}; let cursor=0;
  function place(node,depth) {
    const children=node.children.map(child=>place(child,depth+1));
    const x=children.length?(children[0]+children[children.length-1])/2:cursor++*232;
    positions[node.id]={x,y:depth*148}; return x;
  }
  if(task.root) place(task.root,0); return positions;
}
export function editTree(task,op) {
  const next=structuredClone(task); const entry=op.id?findNode(next,op.id):null;
  if(op.type==='meta') return {...next,...op.values};
  if(op.type==='layout') return {...next,layout:op.layout||autoLayout(next)};
  if(op.type==='position') { next.layout={...next.layout,[op.id]:op.position}; return next; }
  if(op.type==='add'&&!next.root) { next.root=structuredClone(op.node);next.layout=autoLayout(next);return next; }
  if(!entry) throw new Error('노드를 찾을 수 없습니다.');
  const {node,parent}=entry;
  if(op.type==='spliceChildren') {
    node.children.splice(op.index,op.count,...structuredClone(op.children));
    const entries=flatten(next.root);
    if(entries.length>256||entries.some(item=>item.depth>=24||item.node.children.length>capacity(item.node)))
      throw new Error('The selection exceeds the child count or depth limit.');
    next.layout=autoLayout(next);
    return next;
  }
  if(op.type==='update') { if(op.label!==undefined) node.label=op.label; if(op.params) node.params={...node.params,...op.params}; }
  if(op.type==='update'&&node.type==='ForceControlledMove'&&(node.params.displacement_mm===undefined||!node.params.frame?.startsWith('printer_')||node.params.contact_surface!=='body_edge')){
    delete node.params.displacement_mm;
    delete node.params.roll_deg;
    delete node.params.yaw_deg;
  }
  if(op.type==='update'&&node.type==='ForceControlledMove'&&Object.hasOwn(op.params??{},'touchdown_mm_s')&&op.params.touchdown_mm_s===undefined)
    delete node.params.touchdown_mm_s;
  if(op.type==='update'&&node.type==='ForceControlledMove'&&(!node.params.frame?.startsWith('printer_')||!node.params.level_sweep||node.params.touchdown_mm_s===undefined))
    delete node.params.tracking_mm;
  if(op.type==='update'&&node.type==='MoveUntilContact'&&(!node.params.frame?.startsWith('printer_')||node.params.contact_surface!=='body_edge'))
    delete node.params.tracking_mm;
  if(op.type==='update'&&node.type==='ForceControlledMove'&&(!node.params.tracking_mm||node.params.contact_surface!=='body_edge')){
    delete node.params.press_mm;
    delete node.params.float_wrist;
  }
  if(op.type==='update'&&node.type==='ForceControlledMove'&&!node.params.press_mm)
    delete node.params.press_during_pull;
  if(op.type==='update'&&node.type==='ForceControlledMove'&&node.params.end_target_n===undefined)
    delete node.params.end_target_n;
  if(op.type==='update'&&['MoveUntilContact','ForceControlledMove'].includes(node.type)&&!node.params.frame?.startsWith('printer_'))
    delete node.params.contact_surface;
  if(op.type==='update'&&['MoveUntilContact','ForceControlledMove'].includes(node.type)&&Object.hasOwn(op.params??{},'velocity')){
    if(op.params.velocity===undefined){
      delete node.params.velocity;
      node.params.seek_mm_s=DEFAULTS[node.type].seek_mm_s;
      if(node.type==='ForceControlledMove')node.params.speed_mm_s=DEFAULTS[node.type].speed_mm_s;
    }else{
      delete node.params.seek_mm_s;
      delete node.params.speed_mm_s;
    }
  }
  if(node.params.mtc?.during_grasp&&op.type==='update'&&op.params&&
      (op.params.arm||op.params.source||op.params.destination||op.params.vision_backend))
    delete node.params.mtc.during_grasp;
  if(op.type==='setMtc'&&node.type==='MtcTransfer') {
    if(op.params)node.params={...node.params,...op.params};
    if(op.params?.destination&&op.params.destination!=='held_home')delete node.params.vision_backend;
    if(op.spec===null)delete node.params.mtc;
    else node.params.mtc=op.spec;
  }
  if(node.type==='MtcTransfer'&&(!node.params.through_home_to||node.params.source!=='utm_platen'||node.params.destination!=='held_home'))
    delete node.params.through_home_to;
  if(node.type==='MtcTransfer'&&node.params.mtc?.start_from_home&&
     (!Object.hasOwn(MTC_PRINTERS,node.params.source)||node.params.destination!=='held_home'))
    delete node.params.mtc.start_from_home;
  if(op.type==='editMtcTask'&&node.type==='MtcTask') {
    node.params.mtc_task=editMtcTask(node.params.mtc_task??MTC_TASK_DEFAULT,op.change);
  }
  if(op.type==='changeType') {
    if(!Object.hasOwn(DEFAULTS,op.nodeType)) throw new Error('지원되지 않는 노드입니다.');
    if(node.children.length>capacity({type:op.nodeType})) throw new Error('하위 노드를 유지할 수 없는 유형입니다. 부모로 감싸기를 사용하세요.');
    if(node.type!==op.nodeType) { node.type=op.nodeType;node.params=structuredClone(op.defaults||DEFAULTS[op.nodeType]); }
  }
  if(op.type==='wrap') {
    if(!op.node||capacity(op.node)<1||op.node.children.length) throw new Error('자식을 가질 수 있는 빈 노드로 감싸세요.');
    if(flatten(next.root).length>=256||entry.depth+1+Math.max(...flatten(node).map(child=>child.depth))>=24) throw new Error('트리는 256개 노드, 깊이 24까지 지원합니다.');
    const wrapper={...structuredClone(op.node),children:[node]};
    if(parent) parent.children[parent.children.findIndex(child=>child.id===node.id)]=wrapper;
    else next.root=wrapper;
    next.layout=autoLayout(next);
  }
  if(op.type==='unwrap') {
    if(node.children.length!==1) throw new Error('자식이 하나일 때만 노드만 삭제할 수 있습니다.');
    if(parent) parent.children[parent.children.findIndex(child=>child.id===node.id)]=node.children[0];
    else next.root=node.children[0];
    delete next.layout[node.id];
  }
  if(op.type==='add') {
    if(op.wrapper&&capacity(node)===0&&(!parent||capacity(parent)===1)) {
      const wrapped=editTree(next,{type:'wrap',id:node.id,node:op.wrapper});
      return editTree(wrapped,{type:'add',id:op.wrapper.id,node:op.node});
    }
    if(node.children.length>=capacity(node)) throw new Error('이 노드에는 자식을 더 추가할 수 없습니다. 부모 노드를 선택하세요.');
    if(flatten(next.root).length>=256 || entry.depth>=23) throw new Error('트리는 256개 노드, 깊이 24까지 지원합니다.');
    node.children.push(op.node); next.layout=autoLayout(next);
  }
  if(op.type==='remove') {
    if(parent) parent.children=parent.children.filter(child=>child.id!==node.id);
    else next.root=null;
    flatten(node).forEach(({node:child})=>delete next.layout[child.id]);
  }
  if(op.type==='move' && parent) {
    const i=parent.children.findIndex(child=>child.id===node.id); const j=i+op.delta;
    if(j>=0 && j<parent.children.length) [parent.children[i],parent.children[j]]=[parent.children[j],parent.children[i]];
  }
  if(op.type==='reparent') {
    if(!canReparent(next,op.id,op.parentId)) throw new Error('연결할 수 없습니다. 순환, 자식 수, 시작 노드를 확인하세요.');
    parent.children=parent.children.filter(child=>child.id!==node.id);
    findNode(next,op.parentId).node.children.push(node);
  }
  if(op.type==='clone') {
    if(!parent || parent.children.length>=capacity(parent)) throw new Error('이 위치에는 복제할 수 없습니다.');
    if(flatten(next.root).length+flatten(node).length>256) throw new Error('최대 256개 노드를 지원합니다.');
    const cloned=structuredClone(node); flatten(cloned).forEach(({node:child})=>{child.id=uid();});
    parent.children.splice(parent.children.findIndex(child=>child.id===node.id)+1,0,cloned); next.layout=autoLayout(next);
  }
  return next;
}
export function historyReducer(state,action) {
  if(action.type==='reset') return {past:[],present:action.task,future:[]};
  if(action.type==='undo' && state.past.length) return {past:state.past.slice(0,-1),present:state.past.at(-1),future:[state.present,...state.future]};
  if(action.type==='redo' && state.future.length) return {past:[...state.past,state.present],present:state.future[0],future:state.future.slice(1)};
  if(action.type==='edit') {
    const present=editTree(state.present,action.operation);
    if(JSON.stringify(present)===JSON.stringify(state.present)) return state;
    return {past:[...state.past.slice(-99),state.present],present,future:[]};
  }
  return state;
}
export function runBlockReason({backend,dirty,revision,validated,activeRun,archived,planOnly,nativePlanOnly,transferPlanOnly=planOnly&&!nativePlanOnly,mtcTaskProblem}) {
  if(archived) return '보관된 작업은 복원한 뒤 편집하거나 실행하세요.';
  if(unresolved(activeRun)) return activeRun.status==='UNKNOWN'?'이전 실행 상태를 확인해야 합니다.':'진행 중인 실행이 있습니다.';
  if(!backend?.connected) return '실행기에 연결되지 않았습니다.';
  if(!['simulation','planning'].includes(backend.mode)) return '실행 모드를 확인할 수 없습니다.';
  const nativePlanner=nativePlanOnly&&(backend.mode==='planning'||!transferPlanOnly);
  const transferPlanner=transferPlanOnly&&backend.mode==='planning';
  if(nativePlanner&&!backend.native_plan_ready) return backend.native_plan_message||'MTC 계획을 시작할 준비가 되지 않았습니다.';
  if(transferPlanner&&!backend.plan_ready) return backend.plan_message||'MTC 계획을 시작할 준비가 되지 않았습니다.';
  if(!nativePlanner&&!transferPlanner&&!backend.ready) return backend.message||'실행기가 준비되지 않았습니다.';
  if(revision===null || revision===undefined || dirty) return '변경사항을 먼저 저장하세요.';
  if(mtcTaskProblem) return mtcTaskProblem;
  if(!validated) return '현재 작업을 먼저 검증하세요.';
  return '';
}
export function nodeSummary(node,locale='en',trajectories=[]) {
  const p=node.params; const t=(key,values)=>translate(locale,key,values);
  if(node.type==='Repeat') return p.mode==='duration'?t('{seconds}초 동안',{seconds:p.duration_s}):t('{count}회 반복',{count:p.count});
  if(node.type==='Retry') return t('최대 {count}회',{count:p.attempts});
  if(node.type==='MoveUntilContact'||node.type==='ForceControlledMove')return [p.arm,p.frame,p.operation,p.displacement_mm?'Press '+p.displacement_mm+' mm':(p.target_n??p.contact_n)+' N',p.stroke_mm&&p.stroke_mm+' mm',p.velocity&&'×'+p.velocity].filter(Boolean).join(' · ');
  if(node.type==='MtcTransfer'&&p.mtc?.during_grasp)return p.source+' · GraspNet + '+p.mtc.during_grasp+' · '+p.operation;
  if(node.type==='MtcTransfer'&&p.mtc?.start_from_home)return `HOME → ${t(MTC_TRANSFER_ZONES[p.source])} · ${t(MTC_TRANSFER_OPERATIONS[p.operation])} · ${t(MTC_TRANSFER_ARMS[p.arm])}`;
  if(node.type==='CallTask') return p.task_id||t('Choose a saved task');
  if(node.type==='VLA')return [t(VLA_OPERATIONS[p.operation]),p.operation.includes('play')?p.task_instruction:p.model.split('/').slice(-3).join('/')].filter(Boolean).join(' · ');
  if(node.type==='Wait') return t('{seconds}초',{seconds:p.seconds});
  if(node.type==='MoveTo') return `${t(p.gripper_mode==='saved'?'저장 그리퍼 적용':'그리퍼 유지')} · ${t({left_arm:'왼팔',right_arm:'오른팔',both_arms:'양팔'}[p.group]||p.group)} · ${p.state||t('자세 선택 필요')}`;
  if(node.type==='ReplayTrajectory') return `${trajectories.find(item=>item.id===p.trajectory)?.name||p.trajectory||t('기록 선택 필요')} · ${t('{speed}배속',{speed:p.speed})}`;
  if(node.type==='Gripper') return `${t(p.arm==='left'?'왼쪽':'오른쪽')} · ${t(p.command==='open'?'열기':'닫기')}`;
  if(node.type==='GraspModel') return t(p.operation==='load'?'모델 로드':'모델 해제');
  if(node.type==='GraspDetect') return `${t(p.group==='left_arm'?'왼팔':'오른팔')} · ${t('손목 촬영')}`;
  if(node.type==='MtcMerge') return `${t('경로 계획만')} · ${p.left_state||t('자세 선택 필요')} + ${p.right_state||t('자세 선택 필요')}`;
  if(node.type==='MtcTransfer'&&p.mtc?.table_regrasp) return `${t(MTC_TRANSFER_ZONES.scale_pan)} → ${t(MTC_TRANSFER_ZONES.table)} (${p.mtc.table_regrasp.axis.toUpperCase()}) → UTM · ${t(MTC_TRANSFER_OPERATIONS[p.operation])} · ${t(MTC_TRANSFER_ARMS[p.arm])}`;
  if(node.type==='MtcTransfer') return `${t(p.source==='held'?'현재 팔에 장착된 시편':MTC_TRANSFER_ZONES[p.source])} → ${p.through_home_to?'HOME → '+p.through_home_to:t(MTC_TRANSFER_DESTINATIONS[p.destination])} · ${t(MTC_TRANSFER_OPERATIONS[p.operation])} · ${t(MTC_TRANSFER_ARMS[p.arm])}`;
  if(node.type==='MtcPrinterPick') return `${t(MTC_PRINTERS[p.printer])} → ${t('시편을 쥔 채 홈')} · ${t(MTC_PRINTER_PICK_OPERATIONS[p.operation])} · ${t(MTC_TRANSFER_ARMS[p.arm])} · ${MTC_PRINTER_VISION_BACKENDS[p.vision_backend??DEFAULTS.MtcPrinterPick.vision_backend]}`;
  if(node.type==='MtcTask') return `${t(p.operation==='run'?'계획 후 실행':'경로 계획만')} · ${t('{count}개 단계',{count:mtcTaskCount(p.mtc_task)})}`;
  if(node.type==='GraspCandidate') return `${t(p.mode==='execute'?'계획 후 팔 이동':'경로 계획만')} · ${t(p.group==='left_arm'?'왼팔':'오른팔')}`;
  const count=node.children.length;
  return `${t(LABELS[node.type])} · ${locale==='en'&&count===1?'1 child':t('자식 {count}개',{count})}`;
}
