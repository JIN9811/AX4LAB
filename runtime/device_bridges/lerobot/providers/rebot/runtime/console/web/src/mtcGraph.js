import {FACE_GRASP_PROFILE,isMtcDraft,MTC_SOLVERS} from './mtcSpec';

export const MTC_STAGE_STATUS = {CONFIGURED:'구성',PLANNED:'계획됨'};

export function matchesTransfer(status, taskId, revision, params, nodeId) {
 return !!status?.job_id && revision != null && status.project_id === taskId && status.revision === revision
   && status.source === params.source && status.destination === params.destination
   && (status.side ?? status.arm) === params.arm && status.operation === params.operation
   && (status.node_id == null || status.node_id === nodeId);
}

const schema = 'rebot.mtc.transfer-graph.v1';
const parallel = new Set(['Fallbacks','Alternatives']);
const phases = {
 pregrasp:'PREGRASP',grasp:'APPROACH',close:'CLOSE',lift:'LIFT',carry:'CARRY',
 hover:'DESCEND',place:'DESCEND',open:'RELEASE',retreat:'RETREAT',home:'HOME',
 scale_front:'SCALE_FRONT',base_transit:'BASE_TRANSIT',home_transit:'HOME_TRANSIT',scale_carry:'SCALE_CARRY',scale_hover:'SCALE_HOVER',scale_place:'SCALE_PLACE',scale_open:'SCALE_RELEASE',
 scale_retreat:'SCALE_RETREAT',scale_regrasp:'SCALE_REGRASP',scale_close:'SCALE_CLOSE',scale_lift:'SCALE_LIFT',
};
const resultFields = ['solved','native_id','waypoints','duration_s','cost'];
const fixedStages = [
 {id:'task',parent:null,type:'Task',name:'Specimen transfer'},
 {id:'scene',parent:'task',type:'FixedState',name:'Measured scene and retained arm targets'},
 {id:'fallbacks',parent:'task',type:'Fallbacks',name:'Ranked grasp candidates'},
];
const indexStages = graph=>new Map(Array.isArray(graph?.stages)?graph.stages.map(stage=>[stage.id,stage]):[]);

export function authoredMtcGraph(spec, definition, solution) {
 if (!isMtcDraft(spec)) return null;
 const template = indexStages(definition);
 const report = indexStages(solution);
 const annotate = stage=>{
  const solved=report.get(stage.id);
  if(!solved || solved.type!==stage.type) return stage;
  return {...stage,...Object.fromEntries(resultFields.filter(key=>solved[key]!=null).map(key=>[key,solved[key]]))};
 };
 const stages = fixedStages.map(stage=>({...stage,...template.get(stage.id)}));
 const faceGrasp=spec.grasp_profile===FACE_GRASP_PROFILE;
 if (faceGrasp) {
  stages[0].name='UTM specimen transfer';
  stages[2].name='Specimen face candidates';
 }
 if (spec.strategy==='alternatives') {
  Object.assign(stages[2],{type:'Alternatives',name:'Transfer alternatives'});
 }
 for (const branch of spec.branches) {
  stages.push({id:branch.id,name:branch.name,type:'SerialContainer',parent:'fallbacks'});
  for (const stage of branch.stages) {
   const parent=branch.id;
   stages.push(stage.operation?{...stage,parent,type:'ReadMeasurement',execution:'external',phase:'WEIGH'}:stage.action
    ?{...stage,parent,type:'ModifyPlanningScene'}
    :{...stage,parent,type:'MoveTo',solver:MTC_SOLVERS[stage.solver],
     phase:faceGrasp&&stage.target==='place'?'TOUCHDOWN':phases[stage.target]});
  }
 }
 return {schema,stages:stages.map(annotate)};
}

export function layoutMtcGraph(graph) {
 if (graph?.schema !== schema || !Array.isArray(graph.stages)) return null;
 const indexed = new Map();
 let root;
 for (const stage of graph.stages) {
  if (typeof stage?.id !== 'string' || !stage.id || !stage.name || !stage.type || indexed.has(stage.id)) return null;
  const item = {stage, id:`mtc:${stage.id}`, children:[]};
  if (stage.parent === null) {
   if (root || stage.type !== 'Task') return null;
   root = item;
  } else {
   const parent = indexed.get(stage.parent);
   if (!parent) return null;
   parent.children.push(item);
  }
  indexed.set(stage.id,item);
 }
 if (!root) return null;

 // Serial containers advance one stage at a time. Parallel containers reserve adjacent tracks.
 function width(item) {
  const widths = item.children.map(width);
  item.width = parallel.has(item.stage.type) && widths.length ? widths.reduce((sum,value)=>sum+value,0) : Math.max(1,...widths);
  return item.width;
 }
 width(root);
 const nodes = [];
 const edges = [];
 const xStep = 240;
 const yStep = 108;
 function place(item, x, row, predecessor, index) {
  nodes.push({stage:item.stage, id:item.id, position:{x:(x+(item.width-1)/2)*xStep,y:row*yStep}, root:!predecessor});
  if (predecessor) edges.push({source:predecessor,target:item.id,label:String(index+1)});
  if (parallel.has(item.stage.type)) {
   let left = x;
   let nextRow = row+1;
   item.children.forEach((child,order)=>{
    nextRow = Math.max(nextRow,place(child,left,row+1,item.id,order));
    left += child.width;
   });
   return nextRow;
  }
  let nextRow = row+1;
  let previous = item.id;
  item.children.forEach((child,order)=>{
   nextRow = place(child,x+(item.width-child.width)/2,nextRow,previous,order);
   previous = child.id;
  });
  return nextRow;
 }
 place(root,0,0,null,0);
 const outputs = new Set(edges.map(edge=>edge.source));
 if (outputs.size === edges.length) {
  // Fold the same serial chain into rows so a complete route fits on screen.
  const columns = 4;
  nodes.forEach((node,index)=>{
   const row = Math.floor(index/columns);
   const column = index%columns;
   node.position = {x:(row%2 ? columns-1-column : column)*xStep, y:row*yStep};
  });
  for (let index = 1; index < nodes.length; index++) {
   const from = nodes[index-1];
   const to = nodes[index];
   if (from.position.y !== to.position.y) continue;
   const rightward = from.position.x < to.position.x;
   from.sourcePosition = rightward ? 'right' : 'left';
   to.targetPosition = rightward ? 'left' : 'right';
  }
 }
 return {nodes,edges,outputs};
}
