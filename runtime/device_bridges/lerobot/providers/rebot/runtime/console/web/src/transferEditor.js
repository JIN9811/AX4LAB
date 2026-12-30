import {isMtcDraft,mtcActions,MTC_OPERATIONS,MTC_MAX_BRANCHES,mtcStageLimit,MTC_SOLVERS,mtcTargets,targetSolvers,waypointFields,WEIGH_TRANSFER_PROFILE} from './mtcSpec';

// A view/edit adapter for the existing worker schema, not a replacement planner.
const chain=nodes=>nodes.slice(1).map((node,index)=>({from:nodes[index].id,to:node.id}));
export function transferGraph(spec) {
 const graph={nodes:[],edges:[],layout:{}};
 if(!isMtcDraft(spec))return graph;
 graph.nodes=spec.branches.map(branch=>({id:branch.id,name:branch.name,type:'SerialContainer',params:{},children:{
  nodes:branch.stages.map(({id,name,...params})=>({id,name,type:params.operation?'ReadMeasurement':params.action?'ModifyPlanningScene':spec.grasp_profile==='held_home'&&['lift','exit'].includes(params.target)?'MoveRelative':'MoveTo',params})),
  edges:chain(branch.stages),layout:Object.fromEntries(branch.stages.map((stage,index)=>{
   const row=Math.floor(index/4),column=index%4;
   return [stage.id,{x:(row%2?3-column:column)*250,y:row*120}];
  })),
 }}));
 graph.layout=Object.fromEntries(graph.nodes.map((node,index)=>[node.id,{x:index*250,y:0}]));
 return graph;
}
export function transferDefaultPath(spec) {return spec?.branches?.length===1?[spec.branches[0].id]:[];}
export function supportsTransferStage(spec,variant){
 return variant.kind==='stage'&&(['MoveTo','ModifyPlanningScene'].includes(variant.type)||
  variant.type==='MoveRelative'&&spec?.grasp_profile==='held_home'||
  variant.type==='ReadMeasurement'&&spec?.grasp_profile===WEIGH_TRANSFER_PROFILE);
}
export function transferAddProblem(spec,path,variant) {
 if(!isMtcDraft(spec))return '이송 정의를 불러오는 중입니다.';
 if(variant.kind!=='stage')return '작업 형식의 노드는 작업 트리에서 추가하세요.';
 const branch=spec.branches.find(branch=>branch.id===path[0]);
 if(!path.length)return variant.type!=='SerialContainer'?'후보 루트에는 SerialContainer를 추가하고 하위 단계를 여세요.':spec.branches.length>=MTC_MAX_BRANCHES?'최대 4개 브랜치를 추가할 수 있습니다.':'';
 if(!branch||path.length!==1)return '하위 MTC 그래프를 찾을 수 없습니다.';
 if(!supportsTransferStage(spec,variant))return '이송 브랜치는 MoveTo와 ModifyPlanningScene을 지원합니다. 다른 형식은 작업 트리에서 구성하세요.';
 const limit=mtcStageLimit(spec.grasp_profile,spec.table_regrasp);
 return branch.stages.length>=limit?`A branch supports up to ${limit} stages.`:'';
}
export const transferCanConnect=(graph,from,to)=>from!==to&&graph.nodes.some(n=>n.id===from)&&graph.nodes.some(n=>n.id===to)&&!graph.edges.some(e=>e.from===from&&e.to===to);
export function transferDetail(spec,stage,t) {
 if(stage.type==='SerialContainer')return t('{count}개 단계',{count:stage.children.nodes.length});
 const p=stage.params;
 return p.operation?`${t(MTC_OPERATIONS[p.operation])} · ${p.timeout_s}s`:p.action?t(mtcActions(spec.grasp_profile,spec.table_regrasp)[p.action]):`${t(mtcTargets(spec.grasp_profile,spec.table_regrasp)[p.target])} · ${MTC_SOLVERS[p.solver]}`;
}
export function editTransfer(spec,path,change,t=x=>x) {
 if(!isMtcDraft(spec))throw new Error('이송 정의를 불러오는 중입니다.');
 const next=structuredClone(spec),branch=next.branches.find(branch=>branch.id===path[0]);
 const list=path.length?branch?.stages:next.branches;
 if(!list)throw new Error('하위 MTC 그래프를 찾을 수 없습니다.');
 const index=list.findIndex(item=>item.id===change.id);
 if(change.type==='paste'){
  const {clip}=change;
  if(clip.kind!=='transfer'||clip.profile!==spec.grasp_profile||clip.branch!==!!branch)
   throw new Error('Copy items from the same transfer profile and level.');
  const limit=branch?mtcStageLimit(spec.grasp_profile,spec.table_regrasp):MTC_MAX_BRANCHES;
  if(list.length+clip.items.length>limit)throw new Error('The selection exceeds the transfer limit.');
  const items=structuredClone(clip.items);
  const fresh=()=>`copy-${crypto.randomUUID().slice(0,8)}`;
  for(const item of items){
   item.id=fresh();
   for(const stage of item.stages??[])stage.id=fresh();
  }
  list.splice(index<0?list.length:index+1,0,...items);
  if(!isMtcDraft(next))throw new Error('The copied stages are incompatible with this branch.');
 }else if(change.type==='add'){
  const problem=transferAddProblem(spec,path,{kind:'stage',type:change.stageType});if(problem)throw new Error(problem);
  const ids=spec.branches.flatMap(b=>[b.id,...b.stages.map(s=>s.id)]);
  if(ids.includes(change.id)||['task','scene','fallbacks'].includes(change.id))throw new Error('MTC 단계 ID는 전체 계층에서 고유해야 합니다.');
  const actions=mtcActions(spec.grasp_profile),action=Object.keys(actions)[0],target=Object.keys(mtcTargets(spec.grasp_profile))[0];
  const item=branch?(change.stageType==='ReadMeasurement'?{id:change.id,name:t(MTC_OPERATIONS.read_weight),operation:'read_weight',timeout_s:12}:change.stageType==='ModifyPlanningScene'?{id:change.id,name:t(actions[action]),action}:
   {id:change.id,name:t(mtcTargets(spec.grasp_profile)[target]),target,solver:targetSolvers(target,spec.grasp_profile)[0],...waypointFields(target)}):{id:change.id,name:t('새 브랜치'),stages:[]};
  const after=list.findIndex(item=>item.id===change.after);
  if(branch&&change.stageType==='MoveRelative')Object.assign(item,{name:t(mtcTargets(spec.grasp_profile).lift),target:'lift',solver:'cartesian'});
  list.splice(after<0?list.length:after+1,0,item);
 }else if(change.type==='remove'){
  if(index<0)throw new Error('노드를 찾을 수 없습니다.');list.splice(index,1);
 }else if(change.type==='connect'){
  if(!branch||!transferCanConnect({nodes:list,edges:chain(list)},change.from,change.to))throw new Error('연결할 두 노드를 확인하세요.');
  const [target]=list.splice(list.findIndex(item=>item.id===change.to),1);
  list.splice(list.findIndex(item=>item.id===change.from)+1,0,target);
 }else throw new Error('지원되지 않는 편집입니다.');
 return next;
}
