import {capacity,createNode,findNode,flatten,uid} from './model';
import {mtcTaskEntries,mtcTaskPath,mtcTaskPosition,mtcTaskIsSerial,mtcTaskAddProblem,MTC_TASK_MAX_STAGES,MTC_TASK_MAX_DEPTH} from './mtcTask';

// Prepare an explicit edit before dispatch. History can replay it without
// generating new identifiers or changing the user's execution order.
export function treeClipboard(task,ids){
 const covered=new Set();
 const roots=[];
 for(const {node,parent} of flatten(task.root)){
  if(covered.has(parent?.id))covered.add(node.id);
  else if(ids.includes(node.id)){roots.push(node);covered.add(node.id);}
 }
 return {kind:'tree',roots:structuredClone(roots)};
}
export function pasteTree(task,anchor,clip){
 if(clip.kind!=='tree')throw new Error('Copy task nodes first.');
 const entry=findNode(task,anchor);
 const parent=entry&&capacity(entry.node)>entry.node.children.length?entry.node:entry?.parent;
 if(!parent&&task.root)throw new Error('Select a parent with room for the copied nodes.');
 const children=structuredClone(clip.roots);
 for(const child of children)for(const item of flatten(child))item.node.id=uid();
 if(!parent){
  const root=children.length===1?children[0]:{...createNode('Sequence'),children};
  return {type:'add',node:root};
 }
 const index=parent.id===anchor?parent.children.length:parent.children.findIndex(n=>n.id===anchor)+1;
 return {type:'spliceChildren',id:parent.id,index,count:0,children};
}
export function groupTree(task,ids){
 const parent=findNode(task,ids[0])?.parent;
 const indexes=parent?.children.flatMap((n,i)=>ids.includes(n.id)?[i]:[])??[];
 if(ids.length<2||indexes.length!==ids.length||indexes.at(-1)-indexes[0]+1!==ids.length)
  throw new Error('Group adjacent children of the same Sequence or Fallback.');
 const group=createNode(parent.type);
 group.children=parent.children.slice(indexes[0],indexes.at(-1)+1);
 return {type:'spliceChildren',id:parent.id,index:indexes[0],count:ids.length,children:[group]};
}

function subgraph(graph,ids){
 const nodes=graph.nodes.filter(n=>ids.includes(n.id));
 const edges=graph.edges.filter(e=>ids.includes(e.from)&&ids.includes(e.to));
 return {nodes,edges,layout:Object.fromEntries(nodes.map((n,i)=>[n.id,mtcTaskPosition(i)]))};
}
export function stageClipboard(graph,ids){
 return {kind:'stages',graph:structuredClone(subgraph(graph,ids))};
}
function checkSize(root,level,path,extra){
 if(mtcTaskEntries(root).length+extra>MTC_TASK_MAX_STAGES)throw new Error('The maximum is 48 MTC stages.');
 if(mtcTaskEntries(level).some(item=>path.length+item.path.length+(item.node.children?1:0)>=MTC_TASK_MAX_DEPTH))
  throw new Error('The maximum is eight MTC levels.');
}
export function pasteStages(root,graph,owner,path,clip){
 if(clip.kind!=='stages')throw new Error('Copy MTC stages first.');
 const added=structuredClone(clip.graph);
 const entries=mtcTaskEntries(added);
 checkSize(root,added,path,entries.length);
 const problem=mtcTaskAddProblem(root,path,added.nodes[0].type);
 if(problem)throw new Error(problem);
 if(owner?.type==='ComputeIK'&&added.nodes.length!==1)throw new Error('ComputeIK accepts one generator.');
 if(!mtcTaskIsSerial(owner?.type)&&added.edges.length)throw new Error('Connected stages need a serial container.');
 const map=new Map(entries.map(({node})=>[node.id,uid('stage')]));
 const existing=new Set(mtcTaskEntries(root).map(({node})=>node.id));
 function rename(level){
  for(const n of level.nodes){
   n.id=map.get(n.id);
   const monitor=n.params?.monitor;
   if(monitor&&map.has(monitor))n.params.monitor=map.get(monitor);
   else if(monitor&&!existing.has(monitor))throw new Error('Include the monitored stage in your selection.');
   if(n.children)rename(n.children);
  }
  level.edges=level.edges.map(e=>({from:map.get(e.from),to:map.get(e.to)}));
  level.layout=Object.fromEntries(Object.entries(level.layout??{}).filter(([id])=>map.has(id)).map(([id,pos])=>[map.get(id),pos]));
 }
 rename(added);
 const layout={...graph.layout};
 const start=graph.nodes.reduce((max,n,i)=>Math.max(max,(layout[n.id]??mtcTaskPosition(i)).y+130),0);
 added.nodes.forEach((n,i)=>{layout[n.id]={x:0,y:start+i*130};});
 return {type:'editLevel',nodes:[...graph.nodes,...added.nodes],edges:[...graph.edges,...added.edges],layout};
}
export function groupStages(root,graph,owner,path,ids){
 const children=subgraph(graph,ids);
 const order=mtcTaskPath(children);
 if(ids.length<2||!mtcTaskIsSerial(owner?.type)||!order)throw new Error('Select one connected chain in a serial graph.');
 const id=uid('stage');
 const group={id,type:'SerialContainer',name:'Sequence',params:{},children};
 checkSize(root,{nodes:[group]},path,1);
 const edges=graph.edges.filter(e=>!ids.includes(e.from)||!ids.includes(e.to))
  .map(e=>({from:ids.includes(e.from)?id:e.from,to:ids.includes(e.to)?id:e.to}));
 const nodes=graph.nodes.flatMap(n=>n.id===order[0]?[group]:ids.includes(n.id)?[]:[n]);
 const layout={};
 for(const [i,n] of graph.nodes.entries()){
  if(!ids.includes(n.id)||n.id===order[0])layout[n.id===order[0]?id:n.id]=graph.layout?.[n.id]??mtcTaskPosition(i);
 }
 children.layout=Object.fromEntries(order.map((key,i)=>[key,mtcTaskPosition(i)]));
 return {type:'editLevel',nodes,edges,layout};
}

export function alignPositions(nodes,ids,axis){
 const sorted=nodes.filter(n=>ids.includes(n.id)).sort((a,b)=>a.position[axis]-b.position[axis]);
 const first={...sorted[0].position};
 let offset=0;
 return Object.fromEntries(sorted.map(node=>{
  const position={...first,[axis]:first[axis]+offset};
  offset+=axis==='x'?(node.measured?.width??208)+42:(node.measured?.height??72)+62;
  return [node.id,position];
 }));
}
