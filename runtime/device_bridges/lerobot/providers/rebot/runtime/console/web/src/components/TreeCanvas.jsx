import {treeClipboard,groupTree,pasteTree} from '../selection';
import {useSelection,SelectionBar} from './SelectionTools';
import {sameNodeView,edgeState} from '../canvasPresentation';
import {displayLabel} from '../locale';
import {memo,useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {ReactFlow,Background,BaseEdge,EdgeLabelRenderer,getSmoothStepPath,Handle,Position,Panel,useUpdateNodeInternals} from '@xyflow/react';
import {ArrowLeft,Pencil,Route} from 'lucide-react';
import NodeIcon from './NodeIcon';
import CanvasStatus from './CanvasStatus';
import CanvasControls from './CanvasControls';
import {executionLabel} from '../editorPresentation';
import {useLocale} from '../i18n';
import useCanvasFit from '../useCanvasFit';
import useTransferGraph from '../useTransferGraph';
import {MTC_STAGE_STATUS} from '../mtcGraph';
import {autoLayout,canReparent,capacity,flatten,isWorkerMtc,MTC_TRANSFER_ARMS,nodeSummary,STATUS} from '../model';
const emptyTrajectories=[];
// Render numbers above all wires, including branches sharing a segment.
const OrderedEdge=memo(function OrderedEdge({label,style,markerEnd,...points}) {
 const [path,x,y]=getSmoothStepPath(points);
 return <>
  <BaseEdge path={path} style={style} markerEnd={markerEnd}/>
  {label&&<EdgeLabelRenderer>
   <span className="edge-order" style={{transform:`translate(-50%, -50%) translate(${x}px, ${y}px)`}}>{label}</span>
  </EdgeLabelRenderer>}
 </>;
});
const edgeTypes={ordered:OrderedEdge};
const nativeEdgeStyle={type:'ordered',markerEnd:{type:'arrowclosed',width:12,height:12,color:'var(--wire)'}};
const TaskNode=memo(function TaskNode({data,selected}) {
 const {locale,t}=useLocale();const {node,status,root,error,trajectories,stage,targetPosition=Position.Top,sourcePosition=Position.Bottom}=data;
 const updateNodeInternals=useUpdateNodeInternals();
 const hasOutput=data.hasOutput??capacity(node)>0;
 useEffect(()=>{updateNodeInternals(node.id);},[node.id,node.type,root,hasOutput,targetPosition,sourcePosition,updateNodeInternals]);
 const summary=stage?[stage.type,stage.solver].filter(Boolean).join(' · '):nodeSummary(node,locale,trajectories);
 const state=t(MTC_STAGE_STATUS[status]||STATUS[status]||status);
 return <div className={`bt-node ${selected?'selected':''} status-${status.toLowerCase()} ${error?'invalid':''}`}>
  {!root&&<Handle type="target" position={targetPosition} isConnectable={!stage}/>}
  <div className="node-heading"><NodeIcon type={node.type}/><strong title={displayLabel(stage?.name||node.label)}>{displayLabel(node.label)}</strong><span className={`state-dot state-${status.toLowerCase()}`} title={state}/></div>
  <div className="node-detail" title={summary}>{summary}</div>
  <div className="node-status">{error?t('검증 오류'):state}</div>
  {(hasOutput||stage)&&<Handle type="source" position={sourcePosition} isConnectable={!stage} style={!hasOutput?{visibility:'hidden'}:undefined}/>}
 </div>;
},sameNodeView);
const nodeTypes={task:TaskNode};
export default function TreeCanvas({task,selected,onSelect,onInspectStage,onMtcEditor,onRevealMtcInspector,onEdit,run,activeRun,revision,dirty,errors,busy,onOpenMtc,trajectories=emptyTrajectories}) {
 const {locale,t,message}=useLocale();const containerRef=useRef(null);
 const [flow,setFlow]=useState(null);const [zoom,setZoom]=useState(1);const [dragPositions,setDragPositions]=useState({});const [measurements,setMeasurements]=useState({});
 const entries=useMemo(()=>flatten(task.root),[task.root]);const layout=useMemo(()=>autoLayout(task),[task]);
 const [nativeView,setNativeView]=useState(null);
 const [nativeSelection,setNativeSelection]=useState(null);
 const transfer=entries.find(({node})=>isWorkerMtc(node)&&(!onOpenMtc||node.type==='MtcPrinterPick')&&(node.id===selected||entries.length===1))?.node;
 const printerPick=transfer?.type==='MtcPrinterPick';
 const graphLabel=printerPick?'MTC 프린터 파지 단계':'MTC 이송 단계';
 const stagesVisible=!!transfer&&(nativeView===null?entries.length===1:nativeView===transfer.id);
 const graph=useTransferGraph({transfer:stagesVisible?transfer:null,taskId:task.id,revision,dirty,run:activeRun,selectedRun:run});
 const nativeLayout=stagesVisible?graph.layout:null;
 const transferId=transfer?.id;
 const selectNative=useCallback(id=>setNativeSelection(id==null?null:{transferId,id:`mtc:${id}`,focus:true}),[transferId]);
 const selectedItem=stagesVisible&&nativeSelection?.transferId===transfer.id
  ?nativeLayout?.nodes.find(item=>item.id===nativeSelection.id):null;
 const selectedStage=selectedItem?.stage??null;
 useEffect(()=>{onInspectStage?.(selectedStage);},[onInspectStage,selectedStage]);
 useEffect(()=>{
  onMtcEditor?.(stagesVisible&&graph.editable
   ?{transferId,defaultMtc:graph.defaultMtc,selectedId:selectedStage?.id,select:selectNative}
   :null);
 },[onMtcEditor,stagesVisible,graph.editable,graph.defaultMtc,selectedStage?.id,selectNative,transferId]);
 const fitPadding=stagesVisible?0.1:0.25;
 const focusPosition=nativeSelection?.focus&&selectedItem
  ?{x:selectedItem.position.x+104,y:selectedItem.position.y+36}:null;
 useCanvasFit(containerRef,flow,fitPadding,focusPosition);
 const nodes=useMemo(()=>{
  if(stagesVisible)return (nativeLayout?.nodes??[]).map(({id,stage,position,root,targetPosition,sourcePosition})=>{
   const current=graph.phase&&stage.phase?.toUpperCase()===graph.phase&&stage.solved===true;
   return {id,ariaLabel:`${displayLabel(stage.name)} · ${stage.type}`,type:'task',width:208,initialHeight:72,measured:measurements[id],position,
    selected:stage===selectedStage,data:{node:{id,type:stage.type,label:stage.name},stage,root,targetPosition,sourcePosition,hasOutput:nativeLayout.outputs.has(id),
     status:current?'RUNNING':stage.solved===true?'PLANNED':'CONFIGURED'}};
  });
  return entries.map(({node,parent})=>({id:node.id,ariaLabel:displayLabel(node.label),type:'task',width:208,initialHeight:72,measured:measurements[node.id],position:dragPositions[node.id]||task.layout[node.id]||layout[node.id],selected:node.id===selected,data:{node,trajectories,root:!parent,status:run?.node_states?.[node.id]||'IDLE',error:errors?.some(error=>error.node_id===node.id)}}));
 },[stagesVisible,nativeLayout,selectedStage,graph.phase,entries,task.layout,layout,selected,run,errors,dragPositions,trajectories,measurements]);
 const edges=useMemo(()=>{
  if(stagesVisible){
   const running=new Set(nodes.filter(node=>node.data.status==='RUNNING').map(node=>node.id));
   return (nativeLayout?.edges??[]).map(edge=>({...edge,...nativeEdgeStyle,className:running.has(edge.target)?'route-running':'',id:`${edge.source}-${edge.target}`}));
  }
  return entries.flatMap(({node})=>node.children.map((child,index)=>({id:`${node.id}-${child.id}`,source:node.id,target:child.id,type:'ordered',label:String(index+1),className:edgeState(run?.node_states?.[child.id]),zIndex:run?.node_states?.[child.id]==='RUNNING'?1:0})));
 },[stagesVisible,nativeLayout,entries,run?.node_states,nodes]);
 const multi=useSelection({nodes,selected,busy:busy||stagesVisible,kind:'tree',
  copy:ids=>treeClipboard(task,ids),
  paste:(clip,anchor)=>onEdit(pasteTree(task,anchor,clip)),
  group:ids=>onEdit(groupTree(task,ids)),
  align:positions=>onEdit({type:'layout',layout:{...task.layout,...positions}}),
 });
 const valid=useCallback(connection=>canReparent(task,connection.target,connection.source),[task]);
 const ariaLabelConfig=useMemo(()=>locale==='ko'?{'node.a11yDescription.default':'Enter 또는 Space로 노드를 선택합니다. Escape로 선택을 해제합니다.','node.a11yDescription.keyboardDisabled':'Enter 또는 Space로 노드를 선택합니다. 방향키로 이동하고 Escape로 선택을 해제합니다.','node.a11yDescription.ariaLiveMessage':({x,y})=>`노드 위치: x ${x}, y ${y}`,'controls.ariaLabel':'캔버스 보기','handle.ariaLabel':'연결점'}:{'node.a11yDescription.default':'Press Enter or Space to select a node. Press Escape to deselect.','node.a11yDescription.keyboardDisabled':'Press Enter or Space to select a node. Use arrow keys to move it or Escape to deselect.'},[locale]);
 const fit=()=>flow?.fitView({padding:fitPadding,maxZoom:0.8,duration:250});
 const graphCaption=graph.solution?'최근 MTC 계획':graph.stale?'최근 계획은 현재 작업과 일치하지 않습니다.':graph.statusUnavailable?'MTC 계획 상태를 확인할 수 없습니다.':'MTC 단계 구성';
 const printerStatus=graph.printerStatus;
 const planDetails=graph.solution&&[
  graph.solution.arm?t(MTC_TRANSFER_ARMS[graph.solution.arm]||graph.solution.arm):null,
  graph.solution.candidate!=null?t('후보 {index}',{index:graph.solution.candidate}):null,
  printerStatus?.bed_revision!=null?t('베드 리비전 {revision}',{revision:printerStatus.bed_revision}):null,
  printerStatus?.home_reached===true&&printerStatus.held===true?t('시편을 쥔 채 홈 도착'):null,
  printerStatus?.attachment_id?t('부착 ID {id}',{id:printerStatus.attachment_id}):null,
 ].filter(Boolean).join(' · ');
 return <section ref={containerRef} className="tree-canvas" aria-label={t(stagesVisible?graphLabel:'트리 편집 캔버스')}>
  {!task.root&&<div className="empty-tree"><strong>{t('빈 트리')}</strong><p>{t('라이브러리에서 노드를 추가해 새 트리를 시작하세요.')}</p></div>}
  {stagesVisible&&!nativeLayout&&<div className="empty-tree" role="status">
   {printerPick?<>
    {printerStatus?.phase==='PLANNED'&&printerStatus.plan_complete===false&&<strong>{t('외부 관측 경로만 계획됨')}</strong>}
    <p>{printerStatus?.message?message(printerStatus.message):t(graph.statusUnavailable?'MTC 계획 상태를 확인할 수 없습니다.':'이 작업을 계획하거나 실행하면 계산된 MTC 단계가 표시됩니다.')}</p>
   </>:t(graph.graphUnavailable?'MTC 이송 그래프를 불러올 수 없습니다.':'MTC 이송 그래프를 불러오는 중…')}
  </div>}
  <ReactFlow key={stagesVisible?`mtc:${transfer.id}:${!!nativeLayout}`:'bt'} ariaLabelConfig={ariaLabelConfig} nodes={multi.active?nodes.map(multi.decorate):nodes} edges={edges} edgeTypes={edgeTypes} nodeTypes={nodeTypes} onInit={setFlow} onMove={(_,viewport)=>setZoom(viewport.zoom)}
   onNodeClick={(event,node)=>{
    if(!stagesVisible&&multi.pick(event,node.id))return;
    if(stagesVisible){setNativeSelection({transferId,id:node.id});onSelect(transferId);onRevealMtcInspector?.();}
    else onSelect(node.id);
   }}
   onPaneClick={stagesVisible?()=>setNativeSelection(null):multi.clear}
   onNodesChange={changes=>{
    const measured=changes.filter(change=>change.type==='dimensions'&&change.dimensions);
    if(measured.length)setMeasurements(previous=>{const updated=measured.filter(change=>previous[change.id]?.width!==change.dimensions.width||previous[change.id]?.height!==change.dimensions.height);return updated.length?{...previous,...Object.fromEntries(updated.map(change=>[change.id,change.dimensions]))}:previous;});
    if(stagesVisible){for(const change of changes)if(change.type==='select')setNativeSelection(previous=>change.selected
     ?(previous?.id===change.id?previous:{transferId,id:change.id})
     :previous?.id===change.id?null:previous);return;}
    const moved=changes.filter(change=>change.type==='position'&&change.dragging&&change.position);
    if(moved.length)setDragPositions(Object.fromEntries(moved.map(change=>[change.id,change.position])));
   }}
   onNodeDragStop={stagesVisible?undefined:(_,node)=>{setDragPositions({});onEdit({type:'position',id:node.id,position:node.position});}}
   onConnect={stagesVisible?undefined:connection=>onEdit({type:'reparent',id:connection.target,parentId:connection.source})} isValidConnection={stagesVisible?undefined:valid}
   fitView fitViewOptions={{padding:fitPadding,maxZoom:0.8}} minZoom={stagesVisible?0.12:0.2} maxZoom={1.7} nodesDraggable={!busy&&!stagesVisible&&!multi.active} nodesConnectable={!busy&&!stagesVisible&&!multi.active}
   deleteKeyCode={null} selectionKeyCode={null} multiSelectionKeyCode={null} edgesFocusable={false} colorMode="dark">
   <Background color="var(--canvas-dot)" gap={18} size={1}/>
   <Panel position="top-left" className={stagesVisible?'canvas-caption native-canvas-caption':'canvas-caption'}>
    {stagesVisible?<><strong>{t(graphLabel)}</strong>{nativeLayout&&<small>{t(graphCaption)}{planDetails?` · ${planDetails}`:''}</small>}</>:<span>{t('{count}개 노드',{count:entries.length})}</span>}
   </Panel>
   {transfer&&<Panel position="top-right" className="mtc-canvas-tools">
    {stagesVisible&&graph.editable&&<button type="button" onClick={()=>{
     selectNative(null);onSelect(transferId);onRevealMtcInspector?.();
    }}><Pencil size={15}/>{t('단계 편집')}</button>}
    <button type="button" onClick={()=>{setNativeSelection(null);setNativeView(stagesVisible?false:transfer.id);}}>{stagesVisible?<ArrowLeft size={15}/>:<Route size={15}/>} {t(stagesVisible?'작업 트리':graphLabel)}</button>
   </Panel>}
   <CanvasControls selection={stagesVisible?null:multi} flow={flow} fit={fit} disabled={busy||stagesVisible&&!nativeLayout} onArrange={()=>{if(stagesVisible)fit();else{onEdit({type:'layout'});setTimeout(fit,80);}}}/>
   <CanvasStatus structure={stagesVisible?(graph.editable?'노드 구성':'계산 결과 · 읽기 전용'):task.root?'노드 구성':'빈 작업'} mode={executionLabel(task.root)} busy={busy}
    hint={stagesVisible?(graph.editable?'노드를 선택해 속성과 순서를 편집하세요.':'작업 트리에서 실행 정의를 편집하세요.'):'노드를 선택해 속성을 편집하고 연결점으로 실행 순서를 바꾸세요.'}/>

   <Panel position="bottom-left" className="zoom-label">{Math.round(zoom*100)}%</Panel>
  </ReactFlow>
  {!stagesVisible&&<SelectionBar selection={multi}/>}
 </section>;
}
