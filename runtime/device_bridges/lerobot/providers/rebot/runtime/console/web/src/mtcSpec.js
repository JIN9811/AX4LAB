export const MTC_MAX_BRANCHES = 4;
export const MTC_MAX_STAGES = 14;
export const HELD_HOME_PROFILE = 'held_home';
export const HELD_PLACE_PROFILE = 'held_place';
const bedSteps=[['carry','ompl'],['hover','cartesian'],['place','cartesian'],['open','joint'],'detach',['retreat','cartesian'],['exit','cartesian'],['home','ompl']];
const bedTargets={carry:'Line up outside the door',hover:'Enter horizontally over the bed',place:'Set down on the bed',open:'Open the gripper',retreat:'Lift above the specimen',exit:'Exit straight through the door',home:'Return HOME'};
export function createHeldPlaceSpec(radius=30) {
 return {grasp_profile:HELD_PLACE_PROFILE,placement_radius_mm:radius,strategy:'fallbacks',branches:[
  {id:'bed-route',name:'Place on the printer bed',stages:bedSteps.map(step=>typeof step==='string'
   ?{id:'bed-'+step,name:'Detach specimen',action:step}
   :{id:'bed-'+step[0],name:bedTargets[step[0]],target:step[0],solver:step[1]})}
 ]};
}
export const WEIGH_TRANSFER_PROFILE = 'weigh_transfer';
export const WEIGH_WAYPOINTS = {scale_front:['scale_carry'],base_transit:['home_transit','carry'],home_transit:['carry']};
export const waypointFields = target => target==='retreat'?{offset_m:[0,0,0]}:Object.hasOwn(WEIGH_WAYPOINTS,target)&&target!=='home_transit'?{offset_m:[-.15,0,0]}:{};
const validWaypoint = stage => stage.target==='home_transit'?!Object.hasOwn(stage,'offset_m'):Array.isArray(stage.offset_m)&&stage.offset_m.length===3&&stage.offset_m.every(x=>Number.isFinite(x)&&Math.abs(x)<=1);
export const WEIGH_TRANSFER_ROUTE = {source:'held',destination:'utm_platen'};
export const mtcStageLimit = (profile,regrasp) => profile===WEIGH_TRANSFER_PROFILE?24+(regrasp?tableSteps.length:0):MTC_MAX_STAGES;
export const FACE_GRASP_PROFILE = 'specimen_faces';
export const FACE_TRANSFER_ROUTE = {source:'table',destination:'utm_platen'};
export const MTC_STRATEGIES = {
 fallbacks:'순서대로 시도 · Fallbacks',
 alternatives:'경로 비용 비교 · Alternatives',
};
export const MTC_TARGETS = {
 pregrasp:'접근 준비',grasp:'파지 자세',close:'그리퍼 닫기',lift:'들어 올리기',
 carry:'운반 자세',place:'놓기 자세',open:'그리퍼 열기',retreat:'후퇴 자세',
};
const heldTargets = {pregrasp:'접근 준비',grasp:'파지 자세',close:'그리퍼 닫기',lift:'들어 올리기',exit:'프린터 밖으로 후퇴',observation:'시편을 쥔 채 카메라 관측 자세로 복귀',home:'시편을 쥔 채 홈 복귀'};
const heldSteps = [['pregrasp','ompl'],['grasp','cartesian'],['close','joint'],'attach',['lift','cartesian'],'restore_source_collision',['exit','cartesian'],['home','ompl']];
const faceTargets = {...MTC_TARGETS,hover:'UTM 위 대기',place:'UTM 안착',home:'홈 복귀'};
export const MTC_ACTIONS = {
 attach:'시편 장착',restore_source_collision:'출발 지지면 충돌 검사 복원',detach:'시편 분리',
};
const tableActions={
 table_detach:'Detach specimen at table',table_allow_contact:'Allow contact for table regrasp',
 table_attach:'Attach specimen at table',restore_table_collision:'Restore table collision checks',
};
const tableTargets={
 table_carry:'Carry to table',table_place:'Place on table',table_open:'Open gripper at table',
 table_retreat:'Retreat from table',table_pregrasp:'Approach table regrasp',table_grasp:'Grasp pose at table',
 table_close:'Close gripper at table',table_lift:'Lift from table',
 table_home_transit:'Pass HOME toward UTM',
};
const tableHome=['table_home_transit','ompl'];
const tableSteps=[
 ['table_carry','seeded_ompl'],['table_place','cartesian'],['table_open','joint'],'table_detach',
 ['table_retreat','cartesian'],['table_pregrasp','seeded_ompl'],'table_allow_contact',['table_grasp','cartesian'],
 ['table_close','joint'],'table_attach',['table_lift','cartesian'],'restore_table_collision',
];
const weighActions={scale_detach:'저울에 시편 분리',scale_allow_contact:'재파지 접촉 허용',scale_attach:'저울 시편 장착',restore_scale_collision:'저울 충돌 검사 복원',detach:MTC_ACTIONS.detach};
const regraspActions={...weighActions,...tableActions};
export const mtcActions = (profile,table) => profile===HELD_PLACE_PROFILE?{detach:'Detach specimen'}:profile===WEIGH_TRANSFER_PROFILE?(table?regraspActions:weighActions):MTC_ACTIONS;
export const MTC_OPERATIONS = {read_weight:'계량 시도 · 실패해도 이송 계속'};
const weighTargets={scale_front:'저울 앞 경유 · 진입 전',base_transit:'베이스 방향 경유 · UTM 이동',home_transit:'HOME 통과 · UTM 이동',scale_carry:'저울로 운반',scale_hover:'저울 위 대기',scale_place:'저울에 안착',scale_open:'저울에서 그리퍼 열기',scale_retreat:'저울에서 후퇴',scale_regrasp:'저울 시편 재파지 자세',scale_close:'재파지 그리퍼 닫기',scale_lift:'저울에서 들어 올리기',carry:'UTM으로 운반',hover:'UTM 위 대기',place:'UTM 안착',open:'UTM에서 그리퍼 열기',retreat:'UTM에서 후퇴',home:'홈 복귀'};
const legacyWeighSteps=[['scale_carry','seeded_ompl'],['scale_hover','cartesian'],['scale_place','cartesian'],['scale_open','joint'],'scale_detach',['scale_retreat','cartesian'],['read_weight','external'],'scale_allow_contact',['scale_regrasp','cartesian'],['scale_close','joint'],'scale_attach',['scale_lift','cartesian'],'restore_scale_collision',['carry','seeded_ompl'],['hover','cartesian'],['place','cartesian'],['open','joint'],'detach',['retreat','cartesian'],['home','ompl']];
const weighSteps=legacyWeighSteps.filter(step=>!Array.isArray(step)||!['scale_retreat','scale_regrasp'].includes(step[0]));
export const MTC_SOLVERS = {
 ompl:'PipelinePlanner (ompl/RRTConnect)',cartesian:'CartesianPath',joint:'JointInterpolationPlanner',
 seeded_ompl:'PipelinePlanner (ompl/RRTConnect + IK seed)',
};
const transferOrder = ['pregrasp','grasp','close','attach','lift','restore_source_collision','carry','place','open','detach','retreat'];
const faceSteps = [
 ['pregrasp','seeded_ompl'],['grasp','cartesian'],['close','joint'],'attach',
 ['lift','cartesian'],'restore_source_collision',['carry','seeded_ompl'],['hover','cartesian'],
 ['place','cartesian'],['open','joint'],'detach',['retreat','cartesian'],['home','ompl'],
];

const regraspTargets={...weighTargets,...tableTargets};
export const mtcTargets = (profile,table) => profile===HELD_PLACE_PROFILE?bedTargets:profile===WEIGH_TRANSFER_PROFILE?(table?regraspTargets:weighTargets):profile===HELD_HOME_PROFILE?heldTargets:profile===FACE_GRASP_PROFILE?faceTargets:MTC_TARGETS;

export function targetSolvers(target,profile) {
 if (!Object.hasOwn(mtcTargets(profile,true),target)) return [];
 if (profile===WEIGH_TRANSFER_PROFILE&&Object.hasOwn(WEIGH_WAYPOINTS,target)) return target==='base_transit'?['cartesian','seeded_ompl']:[target==='home_transit'?'ompl':'seeded_ompl'];
 if (profile===WEIGH_TRANSFER_PROFILE) {
  if (target===tableHome[0])return [tableHome[1]];
  const steps=Object.hasOwn(tableTargets,target)?tableSteps:legacyWeighSteps;
  return [steps.find(step=>Array.isArray(step)&&step[0]===target)[1]];
 }
 if (profile===HELD_PLACE_PROFILE) return [bedSteps.find(step=>Array.isArray(step)&&step[0]===target)[1]];
 if (profile===HELD_HOME_PROFILE) return target==='observation'?['ompl']:[heldSteps.find(step=>Array.isArray(step)&&step[0]===target)[1]];
 if (target==='close'||target==='open') return ['joint'];
 if (target==='home') return ['ompl'];
 if (target==='hover') return ['cartesian'];
 if (profile!==FACE_GRASP_PROFILE) return ['ompl','cartesian'];
 if (target==='pregrasp'||target==='carry') return ['seeded_ompl','ompl','cartesian'];
 return ['cartesian','ompl'];
}

export function createFaceTransferSpec(t=label=>label) {
 const stages=faceSteps.map(step=>{
  if (typeof step==='string') return {id:`utm-${step}`,name:t(MTC_ACTIONS[step]),action:step};
  const [target,solver]=step;
  return {id:`utm-${target}`,name:t(faceTargets[target]),target,solver};
 });
 return {grasp_profile:FACE_GRASP_PROFILE,strategy:'fallbacks',branches:[
  {id:'utm-specimen',name:t('UTM 시편 이송'),stages},
 ]};
}

export function createHeldHomeSpec(t=label=>label) {
 return {grasp_profile:HELD_HOME_PROFILE,strategy:'fallbacks',branches:[{id:'held-route',name:t('파지 후 홈 복귀'),stages:heldSteps.map(step=>typeof step==='string'?{id:`held-${step}`,name:t(MTC_ACTIONS[step]),action:step}:{id:`held-${step[0]}`,name:t(heldTargets[step[0]]),target:step[0],solver:step[1]})}]};
}

function weighStage(step,t) {
 const key=typeof step==='string'?step:step[0];
 const fields=typeof step==='string'?{action:step}:step[1]==='external'?{operation:key,timeout_s:12}:{target:key,solver:step[1]};
 return {id:`weigh-${key}`,name:t(regraspActions[key]??regraspTargets[key]??MTC_OPERATIONS[key]),...fields};
}

export function createWeighTransferSpec(t=label=>label) {
 return {grasp_profile:WEIGH_TRANSFER_PROFILE,strategy:'fallbacks',branches:[
  {id:'weigh-route',name:t('계량 후 UTM 이송'),stages:weighSteps.map(step=>weighStage(step,t))},
 ]};
}

const isTableStage=stage=>Object.hasOwn(tableTargets,stage.target)||Object.hasOwn(tableActions,stage.action);
const validRegrasp=options=>['x','y'].includes(options?.axis)
 && Array.isArray(options.point_xy_m)&&options.point_xy_m.length===2&&options.point_xy_m.every(Number.isFinite)
 && Number.isFinite(options.print_yaw_deg);

// Keep stage identities, edits and waypoint order when changing the compression axis.
export function setCompressionAxis(spec,arm,axis,t=label=>label) {
 if(spec.grasp_profile!==WEIGH_TRANSFER_PROFILE||axis===(spec.table_regrasp?.axis??'z'))return spec;
 const next=structuredClone(spec);
 if(axis==='z'){
  delete next.table_regrasp;
  for(const branch of next.branches)branch.stages=branch.stages.filter(stage=>!isTableStage(stage));
 }else if(next.table_regrasp){
  next.table_regrasp.axis=axis;
 }else{
  next.table_regrasp={axis,point_xy_m:[.345,arm==='left' ? .085 : -.085],print_yaw_deg:0};
  const used=new Set(next.branches.flatMap(b=>[b.id,...b.stages.map(s=>s.id)]));
  for(const {stages} of next.branches){
   if(stages.some(isTableStage))continue;
   const carry=stages.findIndex(stage=>stage.target==='carry');
   const additions=[...tableSteps,tableHome].map(step=>{
    const stage=weighStage(step,t),base=stage.id;
    for(let i=2;used.has(stage.id);i++)stage.id=base+'-'+i;
    used.add(stage.id);
    return stage;
   });
   stages.splice(carry<0?stages.length:carry,0,...additions);
  }
 }
 return next;
}

export function isMtcDraft(spec) {
 return !!spec && (!Object.hasOwn(spec,'grasp_profile')||[FACE_GRASP_PROFILE,HELD_HOME_PROFILE,HELD_PLACE_PROFILE,WEIGH_TRANSFER_PROFILE].includes(spec.grasp_profile))
  && (!Object.hasOwn(spec,'placement_radius_mm')||spec.grasp_profile===HELD_PLACE_PROFILE&&Number.isFinite(spec.placement_radius_mm)&&spec.placement_radius_mm>=0)
  && (!Object.hasOwn(spec,'start_from_home')||spec.start_from_home===true&&spec.grasp_profile===HELD_HOME_PROFILE&&!Object.hasOwn(spec,'during_grasp'))
  && (!Object.hasOwn(spec,'table_regrasp')||spec.grasp_profile===WEIGH_TRANSFER_PROFILE&&validRegrasp(spec.table_regrasp))
  && Object.hasOwn(MTC_STRATEGIES,spec.strategy) && Array.isArray(spec.branches)
  && spec.branches.every(branch=>branch?.id && branch.name && Array.isArray(branch.stages)
   && branch.stages.every(stage=>stage?.id && stage.name
    && (!Object.hasOwn(WEIGH_WAYPOINTS,stage.target)||validWaypoint(stage))
    && (stage.target!=='retreat'||!Object.hasOwn(stage,'offset_m')||validWaypoint(stage))
    && (spec.table_regrasp||!isTableStage(stage))
    && (Object.hasOwn(mtcActions(spec.grasp_profile,spec.table_regrasp),stage.action) || targetSolvers(stage.target,spec.grasp_profile).includes(stage.solver)
     || spec.grasp_profile===WEIGH_TRANSFER_PROFILE&&stage.operation==='read_weight'&&Number.isFinite(stage.timeout_s)&&stage.timeout_s>0&&stage.timeout_s<=120)));
}

export function isMtcSpec(spec) {
 return isMtcDraft(spec) && spec.branches.length>0 && spec.branches.every(branch=>branch.stages.length>0);
}

export function supportsMtcExecution(spec) {
 if (spec==null) return true;
 if (!isMtcSpec(spec)) return false;
 if ([FACE_GRASP_PROFILE,HELD_HOME_PROFILE,HELD_PLACE_PROFILE,WEIGH_TRANSFER_PROFILE].includes(spec.grasp_profile)) {
  return spec.branches.every(({stages})=>{
   let route;
   if(spec.grasp_profile===WEIGH_TRANSFER_PROFILE){
    if(stages.some((s,i)=>Object.hasOwn(WEIGH_WAYPOINTS,s.target)&&!WEIGH_WAYPOINTS[s.target].some(target=>
     (spec.table_regrasp&&target==='carry'?'table_carry':target)===stages[i+1]?.target)))return false;
    stages=stages.filter(s=>!Object.hasOwn(WEIGH_WAYPOINTS,s.target));
    route=stages.some(stage=>stage.target==='scale_retreat')?legacyWeighSteps:weighSteps;
    if(spec.table_regrasp){
     const viaHome=stages.some(s=>s.target===tableHome[0]);
     route=route.flatMap(step=>step[0]==='carry'?[...tableSteps,...(viaHome?[tableHome]:[]),step]:[step]);
    }
   }else if(spec.grasp_profile===HELD_PLACE_PROFILE){
    route=stages.some(s=>s.target==='exit')?bedSteps:bedSteps.filter(s=>s[0]!=='exit');
   }else if(spec.grasp_profile===HELD_HOME_PROFILE){
    const observed=stages.some(stage=>stage.target==='observation');
    route=[...heldSteps.slice(0,-1),...(observed?[['observation','ompl']]:[]),...(stages.at(-1)?.target==='home'?[['home','ompl']]:[])];
   }else{
    route=faceSteps;
   }
   return stages.length===route.length && route.every((step,index)=>{
   const stage=stages[index];
   return typeof step==='string'?stage.action===step:step[1]==='external'?stage.operation===step[0]:stage.target===step[0]&&stage.solver===step[1];
   });
  });
 }
 return spec.branches.every(({stages})=>stages.length===transferOrder.length
  && stages.every((stage,index)=>(stage.action??stage.target)===transferOrder[index]));
}
