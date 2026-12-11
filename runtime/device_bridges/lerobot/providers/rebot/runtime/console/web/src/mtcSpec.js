export const MTC_MAX_BRANCHES = 4;
export const MTC_MAX_STAGES = 14;
export const HELD_HOME_PROFILE = 'held_home';
export const WEIGH_TRANSFER_PROFILE = 'weigh_transfer';
export const WEIGH_WAYPOINTS = {scale_front:['scale_carry'],base_transit:['home_transit','carry'],home_transit:['carry']};
export const waypointFields = target => target==='retreat'?{offset_m:[0,0,0]}:Object.hasOwn(WEIGH_WAYPOINTS,target)&&target!=='home_transit'?{offset_m:[-.15,0,0]}:{};
const validWaypoint = stage => stage.target==='home_transit'?!Object.hasOwn(stage,'offset_m'):Array.isArray(stage.offset_m)&&stage.offset_m.length===3&&stage.offset_m.every(x=>Number.isFinite(x)&&Math.abs(x)<=1);
export const WEIGH_TRANSFER_ROUTE = {source:'held',destination:'utm_platen'};
export const mtcStageLimit = profile => profile===WEIGH_TRANSFER_PROFILE?24:MTC_MAX_STAGES;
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
const weighActions={scale_detach:'저울에 시편 분리',scale_allow_contact:'재파지 접촉 허용',scale_attach:'저울 시편 장착',restore_scale_collision:'저울 충돌 검사 복원',detach:MTC_ACTIONS.detach};
export const mtcActions = profile => profile===WEIGH_TRANSFER_PROFILE?weighActions:MTC_ACTIONS;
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

export const mtcTargets = profile => profile===WEIGH_TRANSFER_PROFILE?weighTargets:profile===HELD_HOME_PROFILE?heldTargets:profile===FACE_GRASP_PROFILE?faceTargets:MTC_TARGETS;

export function targetSolvers(target,profile) {
 if (!Object.hasOwn(mtcTargets(profile),target)) return [];
 if (profile===WEIGH_TRANSFER_PROFILE&&Object.hasOwn(WEIGH_WAYPOINTS,target)) return target==='base_transit'?['cartesian','seeded_ompl']:[target==='home_transit'?'ompl':'seeded_ompl'];
 if (profile===WEIGH_TRANSFER_PROFILE) return [legacyWeighSteps.find(step=>Array.isArray(step)&&step[0]===target)[1]];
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

export function createWeighTransferSpec(t=label=>label) {
 return {grasp_profile:WEIGH_TRANSFER_PROFILE,strategy:'fallbacks',branches:[{id:'weigh-route',name:t('계량 후 UTM 이송'),stages:weighSteps.map(step=>{
  const key=typeof step==='string'?step:step[0];
  const fields=typeof step==='string'?{action:step}:step[1]==='external'?{operation:key,timeout_s:12}:{target:key,solver:step[1]};
  return {id:`weigh-${key}`,name:t(weighActions[key]??weighTargets[key]??MTC_OPERATIONS[key]),...fields};
 })}]};
}

export function isMtcDraft(spec) {
 return !!spec && (!Object.hasOwn(spec,'grasp_profile')||[FACE_GRASP_PROFILE,HELD_HOME_PROFILE,WEIGH_TRANSFER_PROFILE].includes(spec.grasp_profile))
  && Object.hasOwn(MTC_STRATEGIES,spec.strategy) && Array.isArray(spec.branches)
  && spec.branches.every(branch=>branch?.id && branch.name && Array.isArray(branch.stages)
   && branch.stages.every(stage=>stage?.id && stage.name
    && (!Object.hasOwn(WEIGH_WAYPOINTS,stage.target)||validWaypoint(stage))
    && (stage.target!=='retreat'||!Object.hasOwn(stage,'offset_m')||validWaypoint(stage))
    && (Object.hasOwn(mtcActions(spec.grasp_profile),stage.action) || targetSolvers(stage.target,spec.grasp_profile).includes(stage.solver)
     || spec.grasp_profile===WEIGH_TRANSFER_PROFILE&&stage.operation==='read_weight'&&Number.isFinite(stage.timeout_s)&&stage.timeout_s>0&&stage.timeout_s<=120)));
}

export function isMtcSpec(spec) {
 return isMtcDraft(spec) && spec.branches.length>0 && spec.branches.every(branch=>branch.stages.length>0);
}

export function supportsMtcExecution(spec) {
 if (spec==null) return true;
 if (!isMtcSpec(spec)) return false;
 if ([FACE_GRASP_PROFILE,HELD_HOME_PROFILE,WEIGH_TRANSFER_PROFILE].includes(spec.grasp_profile)) {
  const steps=spec.grasp_profile===WEIGH_TRANSFER_PROFILE?weighSteps:spec.grasp_profile===HELD_HOME_PROFILE?heldSteps:faceSteps;
  return spec.branches.every(({stages})=>{
   if(spec.grasp_profile===WEIGH_TRANSFER_PROFILE){
    if(stages.some((s,i)=>Object.hasOwn(WEIGH_WAYPOINTS,s.target)&&!WEIGH_WAYPOINTS[s.target].includes(stages[i+1]?.target)))return false;
    stages=stages.filter(s=>!Object.hasOwn(WEIGH_WAYPOINTS,s.target));
   }
   const observed=spec.grasp_profile===HELD_HOME_PROFILE&&stages.some(stage=>stage.target==='observation');
   const observationSteps=[...heldSteps.slice(0,-1),['observation','ompl'],...(stages.at(-1)?.target==='home'?[['home','ompl']]:[])];
   const route=observed?observationSteps:spec.grasp_profile===WEIGH_TRANSFER_PROFILE&&stages.length===legacyWeighSteps.length?legacyWeighSteps:spec.grasp_profile===HELD_HOME_PROFILE&&stages.length===steps.length-1?steps.slice(0,-1):steps;
   return stages.length===route.length && route.every((step,index)=>{
   const stage=stages[index];
   return typeof step==='string'?stage.action===step:step[1]==='external'?stage.operation===step[0]:stage.target===step[0]&&stage.solver===step[1];
   });
  });
 }
 return spec.branches.every(({stages})=>stages.length===transferOrder.length
  && stages.every((stage,index)=>(stage.action??stage.target)===transferOrder[index]));
}
