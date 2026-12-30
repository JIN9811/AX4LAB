// The editor and recorder use the same node addresses. IDs are local to the
// saved path, so the two arms may each have e.g. "connect" or "held-close".
import {capacity,createNode,findNode,flatten} from './model';
import {mtcTaskPath,mtcTaskIsSerial,canConnectMtcStages} from './mtcTask';
import {transferGraph,transferCanConnect,editTransfer} from './transferEditor';

export const nodeAddress=(owner,path=[],id)=>[owner,...path,...(id?[id]:[])].join('/');
export function hasSubgraphs(task) {
 const root=task.root;
 if(!root)return false;
 // Flat native paths and ordinary trees already show all their nodes.
 if(root.type==='MtcTask')return root.params?.mtc_task?.nodes?.some(n=>n.children?.nodes?.length)??false;
 if(root.type==='MtcTransfer')return (root.params?.mtc?.branches?.length??0)>1;
 return flatten(root).some(({node})=>['MtcTransfer','MtcTask'].includes(node.type));
}

// A row is a real task node. Insert it with the existing edit operations
// so a single Undo restores the original tree, even for a one-node task.
export function insertRow(task,anchor,row,where){
 if(!anchor||where==='child')return {type:'add',id:anchor?.id,node:row};
 if(where==='insideSequence')return {type:'spliceChildren',id:anchor.id,index:0,count:1,
  children:[{...createNode('Sequence'),children:[...anchor.children,row]}]};
 const {parent}=findNode(task,anchor.id);
 if(!parent||capacity(parent)===1)
  return {type:'add',id:anchor.id,node:row,wrapper:createNode('Sequence')};
 const index=parent.children.findIndex(n=>n.id===anchor.id)+(where==='after'?1:0);
 return {type:'spliceChildren',id:parent.id,index,count:0,children:[row]};
}

export function taskNodes(root,defaultMtc,simple=false) {
 const rows=[],entries=new Map();
 function append(row){
  if(!row.items.length)return;
  rows.push(row);
  if(row.anchor)entries.get(row.anchor).hasPath=true;
  for(const item of row.items)entries.set(item.key,item);
 }
 for(const {node:owner,parent,depth} of flatten(root)){
  const key=owner.id;
  append({depth,items:[{key,owner,parent,node:owner}]});
  if(simple)continue;
  const transfer=owner.type==='MtcTransfer'?(owner.params?.mtc??defaultMtc):null;
  const native=owner.type==='MtcTask'?owner.params?.mtc_task:null;
  const spec=transfer?transferGraph(transfer):native;
  if(!spec)continue;
  function visit(graph,path,container,anchor){
   const scope={owner,path,graph,container,transfer,serial:mtcTaskIsSerial(container?.type)};
   if(transfer&&path.length&&transfer.branches.length>1){
    scope.branchNumber=transfer.branches.findIndex(b=>b.id===path[0])+1;
    scope.otherNames=new Set(transfer.branches.filter(b=>b.id!==path[0]).flatMap(b=>b.stages.map(s=>s.name)));
   }
   const order=mtcTaskPath(graph);
   const byId=new Map(graph.nodes.map(n=>[n.id,n]));
   const items=(order?order.map(id=>byId.get(id)):graph.nodes).map((node,index)=>({
    key:nodeAddress(key,path,node.id),node,owner,scope,index,anchor,
   }));
   append({depth:depth+1+path.length,items,scope,anchor});
   for(const item of items){
    if(item.node.children)visit(item.node.children,[...path,item.node.id],item.node,item.key);
   }
  }
  // A single worker branch has no alternative, and its stages already have
  // the branch ID in their addresses. Keep its settings in the inspector.
  if(transfer&&spec.nodes.length===1&&spec.nodes[0].children.nodes.length){
   const branch=spec.nodes[0];
   visit(branch.children,[branch.id],branch,key);
  }else visit(spec,[],transfer?{type:transfer.strategy==='alternatives'?'Alternatives':'Fallbacks'}:null,key);
 }
 return {rows,entries};
}

export function canLinkStages(from,to){
 if(!from?.scope?.serial||from.scope!==to?.scope)return false;
 const {graph,transfer}=from.scope;
 return (transfer?transferCanConnect:canConnectMtcStages)(graph,from.node.id,to.node.id);
}

export function stageEdit(scope,change,t){
 const {path,owner,transfer}=scope;
 return transfer
  ?{type:'setMtc',id:owner.id,spec:editTransfer(transfer,path,change,t)}
  :{type:'editMtcTask',id:owner.id,change:{...change,path}};
}
