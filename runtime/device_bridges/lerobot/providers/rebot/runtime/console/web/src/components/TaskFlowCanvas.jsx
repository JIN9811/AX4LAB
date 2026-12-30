import {createContext,memo,useContext,useEffect,useMemo,useRef,useState} from 'react';
import {Background,Handle,Position,ReactFlow,useUpdateNodeInternals} from '@xyflow/react';
import {ArrowLeft,Scan,LocateFixed} from 'lucide-react';
import {useLocale} from '../i18n';
import {executionLabel} from '../editorPresentation';
import {callTarget,canReparent,capacity} from '../model';
import {canLinkStages,nodeAddress,stageEdit,taskNodes} from '../taskNodes';
import {edgeState} from '../canvasPresentation';
import {stageClipboard,pasteStages,treeClipboard,pasteTree} from '../selection';
import {SelectionBar,useSelection} from './SelectionTools';
import CanvasControls from './CanvasControls';
import CanvasStatus from './CanvasStatus';
import NodeIcon from './NodeIcon';
import TaskCard from './TaskCard';
import './taskFlow.css';

const {Left,Right,Top,Bottom}=Position;
const cardWidth=204,stepX=242,stepY=106;
// React Flow mirrors node props in its own store after render. Read the
// running stage in the same render as the header and the jump control.
const RunningStages=createContext(null);
const FlowItem=memo(function FlowItem({id,selected,data}){
 const {item,title,detail,order,from,to,member,invalid}=data;
 const status=useContext(RunningStages)?.has(id)?'RUNNING':data.status;
 const {node,scope}=item;
 const refresh=useUpdateNodeInternals();
 useEffect(()=>refresh(id),[id,from,to,member,refresh]);
 const scene=node.type==='ModifyPlanningScene';
 const color=scene?'scene':node.type==='ReadMeasurement'?'measurement':node.params?.solver==='joint'||node.type==='Gripper'?'joint':'motion';
 return <div className={['bt-node','flow-item',color,selected?'selected':'',invalid?'invalid':'','status-'+status.toLowerCase()].join(' ')}
  data-node-path={id} title={title+' · '+detail+'\n'+id}>
  {scope.serial&&<>
   <Handle id="in" position={to} type="target" isConnectableStart={false}/>
   <Handle id="out" position={from} type="source" isConnectableEnd={false}/>
  </>}
  <Handle type="target" id="member" position={member} className="flow-member" isConnectable={false}/>
  {item.hasPath&&<Handle type="source" id="children" position={Bottom} className="flow-member" isConnectable={false}/>}
  <div className="flow-type"><NodeIcon type={node.type} size={15}/><span>{detail}</span>
   <small>{order}</small>{status!=='IDLE'&&<i title={status} className={'state-dot state-'+status.toLowerCase()}/>}
  </div>
  <strong>{title}</strong>
 </div>;
});
const nodeTypes={task:TaskCard,item:FlowItem};

// Task ancestry and graph membership are not motion edges. Only actual
// edges in the selected graph may be edited as stage connections.
function layout(index,columns,measurements){
 const cells=new Map(),edges=[];
 let y=0;
 for(const {items,scope,anchor,depth} of index.rows){
  const nested=!!scope?.path.length&&anchor!==scope.owner.id;
  const inset=Math.min(4,depth)*14;
  const left=nested&&items.length===1?cells.get(anchor).position.x:inset;
  const count=scope?columns:1;
  items.forEach((item,i)=>{
   const row=Math.floor(i/count),col=row%2?count-1-i%count:i%count;
   const position={x:left+col*stepX,y:y+row*stepY};
   cells.set(item.key,{position,member:nested?Top:Left,from:row%2?Left:Right,to:row%2?Right:Left,
    width:scope?cardWidth:208});
  });
  const parent=anchor||items[0].parent?.id;
  if(parent){
   edges.push({id:'member:'+items[0].key,source:parent,target:items[0].key,
    sourceHandle:'children',targetHandle:'member',type:'smoothstep',selectable:false,focusable:false,
    style:{stroke:'var(--node-line)',strokeDasharray:'4 4',strokeWidth:1.5}});
  }
  if(scope)for(const edge of scope.graph.edges){
   const source=nodeAddress(scope.owner.id,scope.path,edge.from),target=nodeAddress(scope.owner.id,scope.path,edge.to);
   const a=cells.get(source),b=cells.get(target);
   if(!a||!b)continue;
   if(a.position.y!==b.position.y){
    a.from=a.position.y<b.position.y?Bottom:Top;
    b.to=a.from===Bottom?Top:Bottom;
   }
   edges.push({id:'link:'+source+'>'+target,source,target,sourceHandle:'out',targetHandle:'in',type:'smoothstep',
    markerEnd:{type:'arrowclosed',width:12,height:12,color:'var(--wire)'},interactionWidth:18});
  }
  y+=scope?Math.ceil(items.length/count)*stepY+10:(measurements[items[0].key]?.height??88)+30;
 }
 return {cells,edges};
}

export default function TaskFlowCanvas({task,tasks,run,progress,liveLabel,errors,blocked,selected,native,defaultMtc,trajectories,onAddRow,onItem,onEdit,onError,onFocus,onBack,arrange}){
 const {displayLabel,t}=useLocale();
 const viewport=useRef(null);
 const [flow,setFlow]=useState(null),[width,setWidth]=useState(960),[positions,setPositions]=useState({});
 const [measurements,setMeasurements]=useState({});
 const index=useMemo(()=>taskNodes(task.root,defaultMtc),[task.root,defaultMtc]);
 const running=useMemo(()=>new Set(progress?.stages.map(stage=>nodeAddress(progress.ownerId,[stage.branch],stage.id))),[progress]);
 const current=index.entries.get(running.values().next().value);
 const columns=Math.max(2,Math.min(6,Math.floor((width-46)/193)));
 const {cells,edges}=useMemo(()=>layout(index,columns,measurements),[index,columns,measurements]);
 const selectedStage=native?.selection?.kind==='stage'?nodeAddress(native.id,native.path,native.selection.id):null;
 const active=index.entries.get(selectedStage)||index.entries.get(selected);
 const size=columns*stepX+62;
 useEffect(()=>{
  const observer=new ResizeObserver(([entry])=>{if(entry.contentRect.width)setWidth(entry.contentRect.width);});
  observer.observe(viewport.current);
  return ()=>observer.disconnect();
 },[]);
 const zoom=Math.min(1,width/size);
 const originX=(width-size*zoom)/2+28*zoom;
 const reset=()=>flow?.setViewport({x:originX,y:26,zoom});
 useEffect(()=>{setPositions({});reset();},[arrange,columns,flow,width]);
 const nodes=useMemo(()=>Array.from(index.entries.values(),item=>{
  const {node,owner,scope,key}=item;
  const cell=cells.get(key);
  const label=displayLabel(node.name||node.label||node.type);
  const duplicate=scope?.otherNames?.has(node.name)&&native?.path[0]!==scope.path[0];
  const title=duplicate?'B'+scope.branchNumber+' · '+label:label;
  const context=scope?[owner.params.arm??owner.params.mtc_task?.group?.replace('_arm',''),scope.branchNumber?'B'+scope.branchNumber:null].filter(Boolean).join(' · '):'';
  const status=scope?native?.id===owner.id&&native.status?.[node.id]||'IDLE':run?.node_states?.[node.id]||'IDLE';
  const order=scope?String(item.index+1).padStart(2,'0'):item.parent?String(item.parent.children.indexOf(node)+1):'';
  const props={id:key,position:positions[key]??cell.position,width:cell.width,selected:active===item,ariaLabel:title+' · '+node.type};
  const invalid=errors.some(e=>e.node_id===owner.id);
  if(!scope)return {...props,type:'task',initialHeight:88,measured:measurements[key],
   data:{item,node,label,status,order,inline:true,root:!item.parent,error:invalid,trajectories,addRow:blocked?null:onAddRow,
    liveLabel:progress?.ownerId===owner.id?liveLabel:null,hasOutput:item.hasPath||capacity(node)>0,
    calledTask:node.type==='CallTask'?(run?.calls?.find(c=>c.node_id===node.id)??callTarget(node,tasks)):null}};
  return {...props,type:'item',height:76,
   data:{item,title,detail:node.type,context,label,status,order,member:cell.member,from:cell.from,to:cell.to,invalid}};
 }),[index,cells,active,positions,errors,run?.node_states,run?.calls,native,displayLabel,blocked,onAddRow,trajectories,tasks,measurements,progress,liveLabel]);
 const shown=useRef(null);
 useEffect(()=>{
  if(!flow)return;
  const next=!shown.current?.has(active?.key);
  shown.current=index.entries;
  if(!active||!next)return;
  const pos=cells.get(active.key)?.position;
  if(pos)flow.setViewport({x:originX,y:Math.min(26,viewport.current.clientHeight*.32-pos.y*zoom),zoom});
 },[flow,index,active,originX,cells,zoom]);
 const jump=item=>{
  if(!item)return;
  const {position}=nodes.find(n=>n.id===item.key);
  flow?.setViewport({x:originX,y:viewport.current.clientHeight/2-(position.y+36)*zoom,zoom},{duration:140});
  onItem(item);
 };
 const valid=({source,target})=>{
  const a=index.entries.get(source),b=index.entries.get(target);
  return !blocked&&a&&b&&(a.scope||b.scope?canLinkStages(a,b):canReparent(task,target,source));
 };
 const connect=link=>{
  if(!valid(link))return;
  const a=index.entries.get(link.source),b=index.entries.get(link.target);
  try {
   const edit=a.scope?stageEdit(a.scope,{type:'connect',from:a.node.id,to:b.node.id},t):
    {type:'reparent',id:b.key,parentId:a.key};
   if(onEdit(edit))onItem(b);
  }catch(error){onError(error.message);}
 };
 const scope=active?.scope;
 const multi=useSelection({nodes,selected:active?.key,busy:blocked,kind:scope?(scope.transfer?'transfer':'stages'):'tree',
  copy:ids=>{
   const items=ids.map(id=>index.entries.get(id));
   if(items.some(x=>x.scope!==scope))throw new Error('Select nodes from one path to copy.');
   if(!scope)return treeClipboard(task,ids);
   const keys=items.map(x=>x.node.id);
   if(!scope.transfer)return stageClipboard(scope.graph,keys);
   const branches=scope.transfer.branches;
   const stages=scope.path.length?branches.find(b=>b.id===scope.path[0]).stages:branches;
   return {kind:'transfer',branch:!!scope.path.length,profile:scope.transfer.grasp_profile,items:structuredClone(stages.filter(x=>keys.includes(x.id)))};
  },
  paste:(clip,key)=>{
   const anchor=index.entries.get(key);
   if(!scope)return onEdit(pasteTree(task,anchor?.owner.id,clip));
   const change=scope.transfer?{type:'paste',id:anchor?.node.id,clip}:pasteStages(scope.owner.params.mtc_task,scope.graph,scope.container,scope.path,clip);
   return onEdit(stageEdit(scope,change,t));
  },
  align:changes=>setPositions(prev=>({...prev,...changes})),
 });
 const edgeList=edges.map(edge=>({...edge,className:edgeState(running.has(edge.target)?'RUNNING':run?.node_states?.[edge.target])}));
 return <section className="tree-canvas mtc-task-canvas task-flow" aria-label={t(native?'MTC 단계 캔버스':'트리 편집 캔버스')}>
  <header className="graph-heading">
   <span className="flow-total">{index.entries.size} nodes</span>
   {current&&<button type="button" className="live-jump" title={liveLabel} aria-label="Go to running stage" onClick={()=>jump(current)}><LocateFixed size={15}/>{t('실행 중')}</button>}
   <select aria-label="Go to node" value={active?.key??''} onChange={e=>jump(index.entries.get(e.target.value))}>
    {nodes.map(({id,data})=><option key={id} value={id}>{data.item.scope?'　'+data.order+'　':''}{data.label}{data.context?' · '+data.context:''}</option>)}
   </select>
   {native&&<><nav className="mtc-breadcrumbs" aria-label={t('MTC 계층')}>
    <button type="button" onClick={()=>native.navigate([])} aria-label={t('MTC 루트')}>{displayLabel(native.label)}</button>
    {native.crumbs.map((item,i)=><button type="button" key={item.id} onClick={()=>native.navigate(native.path.slice(0,i+1))}>{displayLabel(item.name)}</button>)}
   </nav>
   <button type="button" onClick={onBack}><ArrowLeft size={14}/>{t('작업 트리')}</button>
   <button type="button" onClick={onFocus} title="Focus on this path" aria-label="Focus on this path"><LocateFixed size={16}/></button></>}
   <button type="button" title="Fit width" aria-label="Fit width" onClick={reset}><Scan size={15}/></button>
  </header>
  <div ref={viewport} className="graph-viewport">
   <RunningStages.Provider value={running}>
   <ReactFlow nodes={multi.active?nodes.map(multi.decorate):nodes} edges={edgeList} nodeTypes={nodeTypes}
    onInit={setFlow} onNodeClick={(event,n)=>{if(!multi.pick(event,n.id))onItem(index.entries.get(n.id));}}
    onEdgeClick={(_,edge)=>{if(edge.sourceHandle==='out')onItem(index.entries.get(edge.target),edge);}}
    onPaneClick={multi.clear} nodesConnectable={!blocked&&!multi.active} nodesDraggable={!blocked&&!multi.active}
    onNodesChange={changes=>{
     const measured=changes.filter(c=>c.type==='dimensions'&&c.dimensions&&!index.entries.get(c.id)?.scope);
     if(measured.length)setMeasurements(prev=>{
      const updated=measured.filter(c=>prev[c.id]?.height!==c.dimensions.height);
      return updated.length?{...prev,...Object.fromEntries(updated.map(c=>[c.id,c.dimensions]))}:prev;
     });
     const moved=changes.filter(c=>c.type==='position'&&c.position);
     if(moved.length&&!blocked)setPositions(old=>({...old,...Object.fromEntries(moved.map(c=>[c.id,c.position]))}));
    }}
    isValidConnection={valid} onConnect={connect} deleteKeyCode={null} selectionKeyCode={null} multiSelectionKeyCode={null}
    panOnScroll zoomOnScroll={false} zoomActivationKeyCode="Control" minZoom={.08} maxZoom={1.7} colorMode="dark">
    <Background color="var(--canvas-dot)" gap={18} size={1}/>
    <CanvasControls selection={multi} flow={flow} disabled={blocked} fit={()=>flow?.fitView({padding:.08,maxZoom:1})}
     onArrange={()=>{setPositions({});reset();}}/>
   </ReactFlow>
   </RunningStages.Provider>
   <SelectionBar selection={multi}/>
  </div>
  <CanvasStatus inline structure="All nodes" mode={executionLabel(task.root,tasks)} busy={blocked}/>
 </section>;
}
