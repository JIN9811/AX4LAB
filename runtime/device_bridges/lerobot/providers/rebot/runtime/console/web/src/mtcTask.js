export const MTC_TASK_MAX_STAGES=48;
export const MTC_TASK_MAX_DISTANCE_M=10;
export const MTC_TASK_MAX_DEPTH=8;
export const MTC_TASK_CONTAINERS=['SerialContainer','Alternatives','Fallbacks','Merger','ComputeIK'];
export const MTC_TASK_GENERATORS=['GeneratePose','GenerateGraspPose','GeneratePlacePose'];
export const mtcTaskHasChildren=type=>MTC_TASK_CONTAINERS.includes(type);
export const mtcTaskIsSerial=type=>!type||type==='SerialContainer';
export const MTC_TASK_STAGES={
 FixedState:{description:'현재 또는 SRDF 자세에서 시작',params:{state:'current'}},
 MoveTo:{description:'저장 자세, 장면 객체 또는 비전 목표로 이동',params:{pose:'home',solver:'joint'}},
 MoveRelative:{description:'축 방향으로 상대 이동',params:{frame:'world',axis:'z',distance_m:0.03}},
 Connect:{description:'두 상태 사이의 경로 계획',params:{solver:'joint'}},
 CurrentState:{description:'계획 시점의 현재 로봇 상태 생성',params:{}},
 GeneratePose:{description:'좌표계 기준 목표 자세 생성',params:{frame:'world',xyz_m:[0,0,0],quaternion_xyzw:[0,0,0,1],monitor:''}},
 GenerateGraspPose:{description:'물체 주위의 파지 자세 생성',params:{object:'',eef:'right_gripper',pregrasp:'open',grasp:'closed',angle_delta:Math.PI/6,monitor:''}},
 GeneratePlacePose:{description:'물체를 놓을 목표 자세 생성',params:{object:'',frame:'world',xyz_m:[0,0,0],quaternion_xyzw:[0,0,0,1],monitor:''}},
 ComputeIK:{description:'하나의 자세 생성기를 역기구학으로 계산',params:{group:'right_arm',eef:'right_gripper',ik_frame:'right_tcp',max_solutions:8,min_solution_distance:0,timeout:1}},
 ModifyPlanningScene:{description:'물체 부착·분리 및 명시적 충돌 허용',params:{operation:'attach',object:'',link:'right_tcp',links:[]}},
 SerialContainer:{description:'연결 순서대로 하위 단계 수행',params:{}},
 Alternatives:{description:'독립적인 대안 분기들의 해 탐색',params:{}},
 Fallbacks:{description:'우선순위 순서대로 대체 분기 시도',params:{}},
 Merger:{description:'독립적인 병렬 운동을 하나로 병합',params:{}},
};
export const MTC_TASK_GROUPS={left_arm:'왼팔',right_arm:'오른팔',both_arms:'양팔'};
export const MTC_STAGE_GROUPS={...MTC_TASK_GROUPS,left_gripper:'왼쪽 그리퍼',right_gripper:'오른쪽 그리퍼'};
export const MTC_TASK_POSES=['home','seeed_demo'];
export const MTC_TASK_SOLVERS={joint:'JointInterpolationPlanner',ompl:'PipelinePlanner (OMPL)'};
export const MTC_TASK_VISION_BACKENDS={graspnet:'GraspNet',yolo_obb:'YOLO OBB',yolo_foundationpose:'YOLO + FoundationPose'};
export const MTC_TASK_VISION_TARGETS={pregrasp:'접근 준비',grasp:'파지 자세'};
export const MTC_TASK_VISION_SOLVERS={ompl:MTC_TASK_SOLVERS.ompl,cartesian:'CartesianPath'};
export const MTC_TASK_VISION_REQUIREMENTS={
 graspnet:'파지 모델 관리에서 GraspNet을 로드하세요.',
 yolo_obb:'파지 모델 관리에서 YOLO를 로드하세요.',
 yolo_foundationpose:'파지 모델 관리에서 YOLO와 FoundationPose를 로드하고, STL 파일 관리에서 등록한 STL을 적용하세요.',
};
export const MTC_TASK_DEFAULT={group:'right_arm',nodes:[],edges:[],layout:{}};

export function mtcTaskPosition(index) {
 return {x:0,y:index*118};
}

export function mtcTaskPath(spec) {
 if(!spec?.nodes?.length||spec.edges?.length!==spec.nodes.length-1)return null;
 const ids=new Set(spec.nodes.map(node=>node.id));
 const outgoing=new Map();
 const incoming=new Set();
 for(const {from,to} of spec.edges){
  if(!ids.has(from)||!ids.has(to)||outgoing.has(from)||incoming.has(to))return null;
  outgoing.set(from,to);
  incoming.add(to);
 }
 const head=spec.nodes.find(node=>!incoming.has(node.id));
 const path=[];
 for(let id=head?.id;id!==undefined;id=outgoing.get(id)){if(path.includes(id))return null;path.push(id);}
 return path.length===spec.nodes.length?path:null;
}

const objectId=value=>typeof value==='string'&&/^[A-Za-z0-9_][A-Za-z0-9_.-]{0,159}$/.test(value);
const metricVector=(v,size=false)=>Array.isArray(v)&&v.length===3&&v.every(x=>Number.isFinite(x)&&Math.abs(x)<=10&&(!size||x>0));
const validKeepout=box=>box&&Object.keys(box).length===3&&objectId(box.object)&&metricVector(box.xyz_m)&&metricVector(box.size_m,true);
function sceneGoalValid(p) {
 const q=p.quaternion_xyzw;
 return Object.keys(p).length===5&&objectId(p.object)&&metricVector(p.xyz_m)&&p.solver==='ompl'
  &&Array.isArray(q)&&q.length===4&&q.every(Number.isFinite)&&Math.abs(q.reduce((sum,x)=>sum+x*x,0)-1)<=1e-5
  &&Array.isArray(p.keepouts)&&p.keepouts.length<=16&&p.keepouts.every(validKeepout);
}

export function mtcTaskEntries(spec,path=[],ancestors=[]) {
 return (spec?.nodes??[]).flatMap(node=>[
  {node,path,ancestors},...(node.children?mtcTaskEntries(node.children,[...path,node.id],[...ancestors,node.id]):[]),
 ]);
}
export const mtcTaskCount=spec=>mtcTaskEntries(spec).length;
export function mtcTaskScope(spec,path=[]) {
 let graph=spec,owner=null;const breadcrumbs=[];
 for(const id of path){
  const found=graph?.nodes?.find(node=>node.id===id&&node.children);
  if(!found)break;
  owner=found;graph=found.children;breadcrumbs.push(found);
 }
 return {graph,owner,path:breadcrumbs.map(node=>node.id),breadcrumbs};
}
export function mtcTaskConstructionOrder(spec) {
 const ordered=mtcTaskPath(spec)??(spec?.nodes??[]).map(node=>node.id);
 return ordered.flatMap(id=>{
  const node=spec.nodes.find(node=>node.id===id);
  return [...(node.children?mtcTaskConstructionOrder(node.children):[]),node];
 });
}
export function mtcTaskMonitorOptions(spec,stageId) {
 const order=mtcTaskConstructionOrder(spec),index=order.findIndex(node=>node.id===stageId);
 return index<0?[]:order.slice(0,index);
}
export function mtcTaskAddProblem(spec,path,type) {
 if(type==='ReadMeasurement')return 'ReadMeasurement는 센서 읽기를 실행하는 이송 어댑터 안에서 추가하세요.';
 const scope=mtcTaskScope(spec,path);
 if(scope.path.length!==path.length)return '하위 MTC 그래프를 찾을 수 없습니다.';
 if(mtcTaskCount(spec)>=MTC_TASK_MAX_STAGES)return '최대 48개 MTC 단계를 추가할 수 있습니다.';
 if(path.length>=MTC_TASK_MAX_DEPTH||mtcTaskHasChildren(type)&&path.length>=MTC_TASK_MAX_DEPTH-1)return 'MTC 계층은 최대 8단계입니다.';
 if(scope.owner?.type==='ComputeIK'&&(scope.graph.nodes.length||!MTC_TASK_GENERATORS.includes(type)))return 'ComputeIK에는 자세 생성기 하나만 추가할 수 있습니다.';
 return '';
}
const validFrame=value=>typeof value==='string'&&/^[A-Za-z0-9_/][A-Za-z0-9_./-]{0,159}$/.test(value);
const quaternion=value=>Array.isArray(value)&&value.length===4&&value.every(Number.isFinite)&&Math.abs(value.reduce((sum,x)=>sum+x*x,0)-1)<=1e-5;
const bounded=(value,min,max)=>Number.isFinite(value)&&value>=min&&value<=max;
export function mtcTaskPlanProblem(spec) {
 if(!spec||!Object.hasOwn(MTC_TASK_GROUPS,spec.group))return '계획할 팔을 선택하세요.';
 const entries=mtcTaskEntries(spec),ids=entries.map(({node})=>node.id);
 if(entries.length>MTC_TASK_MAX_STAGES)return '최대 48개 MTC 단계를 추가할 수 있습니다.';
 if(new Set(ids).size!==ids.length)return 'MTC 단계 ID는 전체 계층에서 고유해야 합니다.';
 if(entries.some(({path,node})=>path.length>=MTC_TASK_MAX_DEPTH||node.children&&path.length>=MTC_TASK_MAX_DEPTH-1))return 'MTC 계층은 최대 8단계입니다.';
 const backends=new Set();
 function validateLevel(level,owner=null) {
  const serial=mtcTaskIsSerial(owner?.type),path=serial?mtcTaskPath(level):level.nodes.map(node=>node.id);
  if(!path||!level.nodes.length)return owner?.type==='ComputeIK'?'ComputeIK에는 자세 생성기 하나가 필요합니다.':'계획하려면 모든 MTC 단계를 하나의 방향 경로로 연결하세요.';
  if(!serial&&level.edges.length)return '병렬 분기와 ComputeIK 하위 단계에는 연결을 만들 수 없습니다.';
  if(owner?.type==='ComputeIK'&&(level.nodes.length!==1||!MTC_TASK_GENERATORS.includes(level.nodes[0].type)))return 'ComputeIK에는 자세 생성기 하나가 필요합니다.';
  if(!owner&&level.nodes.every(node=>['FixedState','MoveTo','MoveRelative','Connect'].includes(node.type))){
   const kinds=new Map(level.nodes.map(({id,type})=>[id,type]));
   const boundary=path.map(id=>kinds.get(id)).filter(kind=>kind==='FixedState'||kind==='Connect');
   if(boundary.length%2!==1||boundary.some((kind,index)=>kind!==(index%2?'Connect':'FixedState')))return 'FixedState를 추가하고, 각 FixedState 사이에 Connect를 하나씩 넣으세요.';
  }
  for(const node of level.nodes){
   const {type,params:p}=node;
   if(!Object.hasOwn(MTC_TASK_STAGES,type)||!p)return 'MTC 단계 유형과 속성을 확인하세요.';
   if(p.group!==undefined&&!Object.hasOwn(MTC_STAGE_GROUPS,p.group))return '단계의 계획 그룹을 확인하세요.';
   if(type==='FixedState'&&!objectId(p.state))return '시작 자세 이름을 입력하세요.';
   if(type==='MoveTo'){
    const {group,...goal}=p;
    if('object' in p){if(!sceneGoalValid(goal))return '장면 객체 ID, 위치, 단위 쿼터니언과 접근 금지 상자 값을 확인하세요.';}
    else if('backend' in p||'target' in p){
     if(Object.keys(goal).length!==3||!Object.hasOwn(MTC_TASK_VISION_BACKENDS,p.backend)||!Object.hasOwn(MTC_TASK_VISION_TARGETS,p.target)||!Object.hasOwn(MTC_TASK_VISION_SOLVERS,p.solver))return 'MoveTo의 비전 인식 백엔드, 목표 및 솔버를 확인하세요.';
     backends.add(p.backend);
    }else if(!objectId(p.pose)||!Object.hasOwn(MTC_TASK_SOLVERS,p.solver))return '목표 자세와 솔버를 확인하세요.';
   }
   if(type==='Connect'&&!Object.hasOwn(MTC_TASK_SOLVERS,p.solver))return '솔버를 확인하세요.';
   if(type==='MoveRelative'&&(!['world','tool'].includes(p.frame)||!['x','y','z'].includes(p.axis)||!Number.isFinite(p.distance_m)||p.distance_m===0||Math.abs(p.distance_m)>10))return '상대 이동의 좌표계, 축과 거리를 확인하세요.';
   if(MTC_TASK_GENERATORS.includes(type)){
    if(!mtcTaskMonitorOptions(spec,node.id).some(candidate=>candidate.id===p.monitor))return '모니터 단계는 전체 계층에서 먼저 생성되는 유효한 단계여야 합니다.';
    if(type!=='GenerateGraspPose'&&(!validFrame(p.frame)||!metricVector(p.xyz_m)||!quaternion(p.quaternion_xyzw)))return '목표 좌표계, 위치와 단위 쿼터니언을 확인하세요.';
    if(type!=='GeneratePose'&&!objectId(p.object))return '충돌 객체 ID를 입력하세요.';
    if(type==='GenerateGraspPose'&&(!objectId(p.eef)||!objectId(p.pregrasp)||!objectId(p.grasp)||!bounded(p.angle_delta,Number.MIN_VALUE,2*Math.PI)))return '파지 생성기의 엔드 이펙터, 자세와 각도 간격을 확인하세요.';
   }
   if(type==='ComputeIK'&&(!Object.hasOwn(MTC_TASK_GROUPS,p.group)||!objectId(p.eef)||!objectId(p.ik_frame)||!Number.isInteger(p.max_solutions)||!bounded(p.max_solutions,1,100)||!bounded(p.min_solution_distance,0,10)||!bounded(p.timeout,Number.MIN_VALUE,30)))return 'ComputeIK의 그룹, 프레임과 수치 속성을 확인하세요.';
   if(type==='ModifyPlanningScene'){
    if(!['attach','detach','allow_collision','forbid_collision'].includes(p.operation)||!objectId(p.object))return '장면 변경의 작업과 충돌 객체 ID를 확인하세요.';
    if(['attach','detach'].includes(p.operation)?!objectId(p.link):!Array.isArray(p.links)||!p.links.length||!p.links.every(objectId))return '장면 변경에 필요한 링크를 명시하세요.';
   }
   if(mtcTaskHasChildren(type)){
    if(!node.children)return '컨테이너의 하위 그래프가 필요합니다.';
    const problem=validateLevel(node.children,node);if(problem)return problem;
   }
  }
  return '';
 }
 const problem=validateLevel(spec);
 return problem||(backends.size>1?'MTC 그래프에서는 비전 인식 백엔드를 하나만 사용하세요.':'');
}


export function canConnectMtcStages(spec,from,to) {
 if(!from||!to||from===to||!spec.nodes.some(node=>node.id===from)||!spec.nodes.some(node=>node.id===to))return false;
 if(spec.edges.some(edge=>edge.from===from||edge.to===to))return false;
 const outgoing=new Map(spec.edges.map(edge=>[edge.from,edge.to]));
 const visited=new Set([from]);
 for(let id=to;id!==undefined;id=outgoing.get(id)){
  if(visited.has(id))return false;
  visited.add(id);
 }
 return true;
}

export function editMtcTask(spec,change) {
 if(change.type==='group')return {...spec,group:change.group};
 const path=change.path??[];
 if(change.type==='add'){
  const problem=mtcTaskAddProblem(spec,path,change.stageType);
  if(problem)throw new Error(problem);
  if(!Object.hasOwn(MTC_TASK_STAGES,change.stageType)||mtcTaskEntries(spec).some(({node})=>node.id===change.id))throw new Error('MTC 단계를 추가할 수 없습니다.');
 }
 function apply(graph,index,owner){
  if(index===path.length)return editLevel(graph,change,owner);
  const child=graph.nodes.find(node=>node.id===path[index]&&node.children);
  if(!child)throw new Error('하위 MTC 그래프를 찾을 수 없습니다.');
  return {...graph,nodes:graph.nodes.map(node=>node===child?{...node,children:apply(node.children,index+1,node)}:node)};
 }
 return apply(spec,0,null);
}
function editLevel(spec,change,owner) {
 if(change.type==='editLevel')return {...spec,nodes:change.nodes,edges:change.edges,layout:change.layout};
 if(change.type==='positions')return {...spec,layout:{...spec.layout,...change.positions}};
 if(change.type==='reorder'){
  if(!owner||mtcTaskIsSerial(owner.type)||owner.type==='ComputeIK')return spec;
  const index=spec.nodes.findIndex(node=>node.id===change.id),target=index+change.direction;
  if(index<0||target<0||target>=spec.nodes.length)return spec;
  const nodes=[...spec.nodes];[nodes[index],nodes[target]]=[nodes[target],nodes[index]];
  return {...spec,nodes,layout:Object.fromEntries(nodes.map((node,index)=>[node.id,mtcTaskPosition(index)]))};
 }
 if(change.type==='arrange'){
  const ordered=mtcTaskPath(spec)??spec.nodes.map(node=>node.id);
  return {...spec,layout:Object.fromEntries(ordered.map((id,index)=>[id,mtcTaskPosition(index)]))};
 }
 if(change.type==='add'){
  if(spec.nodes.length>=MTC_TASK_MAX_STAGES)throw new Error('최대 48개 MTC 단계를 추가할 수 있습니다.');
  const {id,stageType}=change;
  if(!Object.hasOwn(MTC_TASK_STAGES,stageType)||spec.nodes.some(node=>node.id===id))throw new Error('MTC 단계를 추가할 수 없습니다.');
  const stage={id,type:stageType,name:stageType,params:structuredClone(MTC_TASK_STAGES[stageType].params),...(mtcTaskHasChildren(stageType)?{children:{nodes:[],edges:[],layout:{}}}:{})};
  const lastY=spec.nodes.reduce((max,node,index)=>Math.max(max,(spec.layout?.[node.id]??mtcTaskPosition(index)).y),-118);
  return {...spec,nodes:[...spec.nodes,stage],layout:{...spec.layout,[id]:{x:0,y:lastY+118}}};
 }
 if(change.type==='connect'){
  if(!mtcTaskIsSerial(owner?.type))throw new Error('병렬 분기와 ComputeIK 하위 단계에는 연결을 만들 수 없습니다.');
  const {from,to}=change;
  if(!canConnectMtcStages(spec,from,to))throw new Error('단계당 들어오는 연결과 나가는 연결은 하나씩 허용됩니다. 순환 연결은 만들 수 없습니다.');
  return {...spec,edges:[...spec.edges,{from,to}]};
 }
 if(change.type==='disconnect')return {...spec,edges:spec.edges.filter(({from,to})=>from!==change.from||to!==change.to)};
 if(change.type==='remove'){
  const layout={...spec.layout};
  delete layout[change.id];
  return {...spec,layout,nodes:spec.nodes.filter(node=>node.id!==change.id),edges:spec.edges.filter(({from,to})=>from!==change.id&&to!==change.id)};
 }
 if(!spec.nodes.some(node=>node.id===change.id))return spec;
 if(change.type==='position')return {...spec,layout:{...spec.layout,[change.id]:change.position}};
 if(change.type==='moveToSource'){
  const {id,source}=change;
  const node=spec.nodes.find(node=>node.id===id);
  if(node.type!=='MoveTo'||source!=='srdf'&&source!=='scene'&&!Object.hasOwn(MTC_TASK_VISION_BACKENDS,source))return spec;
  const {pose,solver,target}=node.params;
  let params;
  if(source==='scene'){
   params='object' in node.params?node.params:{object:'',xyz_m:[0,0,0],quaternion_xyzw:[0,0,0,1],solver:'ompl',keepouts:[]};
  }else params=source==='srdf'
   ?{pose:pose??MTC_TASK_STAGES.MoveTo.params.pose,solver:Object.hasOwn(MTC_TASK_SOLVERS,solver)?solver:'joint'}
   :{backend:source,target:target??'pregrasp',solver:Object.hasOwn(MTC_TASK_VISION_SOLVERS,solver)?solver:'ompl'};
  if(node.params.group!==undefined)params={...params,group:node.params.group};
  return {...spec,nodes:spec.nodes.map(stage=>stage.id===id?{...stage,params}:stage)};
 }
 if(change.type==='stage')return {...spec,nodes:spec.nodes.map(node=>{
  if(node.id!==change.id)return node;
  const params={...node.params,...change.params};
  if(params.group==='')delete params.group;
  return {...node,name:change.name??node.name,params};
 })};
 return spec;
}
