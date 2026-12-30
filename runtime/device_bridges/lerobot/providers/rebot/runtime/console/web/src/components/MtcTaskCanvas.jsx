import {stageClipboard,pasteStages} from '../selection';
import {useSelection,SelectionBar} from './SelectionTools';
import {sameNodeView,edgeState} from '../canvasPresentation';
import {memo,useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {Background,Handle,Position,ReactFlow,useUpdateNodeInternals} from '@xyflow/react';
import {ArrowLeft,FolderOpen} from 'lucide-react';
import {canConnectMtcStages,MTC_TASK_VISION_BACKENDS,MTC_TASK_VISION_TARGETS,mtcTaskPlanProblem,mtcTaskPosition,mtcTaskCount,mtcTaskIsSerial} from '../mtcTask';
import {useLocale} from '../i18n';
import useCanvasFit from '../useCanvasFit';
import NodeIcon from './NodeIcon';
import CanvasStatus from './CanvasStatus';
import CanvasControls from './CanvasControls';
import {MTC_STAGE_STATUS} from '../mtcGraph';

const StageNode=memo(function StageNode({data,selected,isConnectable}) {
 const {t,displayLabel}=useLocale();
 const {stage,hasInput,hasOutput,serial,onOpenChildren,busy,branchIndex,describe,ordered,sourcePosition=Position.Bottom,targetPosition=Position.Top,report,status}=data;
 const updateNodeInternals=useUpdateNodeInternals();
 useEffect(()=>{updateNodeInternals(stage.id);},[stage.id,serial,sourcePosition,targetPosition,updateNodeInternals]);
 const p=stage.params;
 const detail=describe?describe(stage):{FixedState:p.state==='current'?t('현재 자세'):p.state,
  MoveTo:p.backend?`${MTC_TASK_VISION_BACKENDS[p.backend]??p.backend} · ${t(MTC_TASK_VISION_TARGETS[p.target]??p.target)}`:'object' in p?p.object||t('장면 객체'):p.pose,
  MoveRelative:p.axis&&`${p.axis.toUpperCase()} ${p.distance_m} m`,Connect:p.solver==='ompl'?'OMPL':t('관절 보간'),
  CurrentState:t('현재 자세'),GeneratePose:p.frame,GenerateGraspPose:p.object,GeneratePlacePose:p.object,ComputeIK:p.group,ModifyPlanningScene:`${p.operation} · ${p.object}`,
  SerialContainer:t('{count}개 단계',{count:mtcTaskCount(stage.children)}),Alternatives:t('{count}개 분기',{count:stage.children?.nodes.length??0}),Fallbacks:t('{count}개 분기',{count:stage.children?.nodes.length??0}),Merger:t('{count}개 분기',{count:stage.children?.nodes.length??0})}[stage.type];
 const stageDetail=(stage.name&&stage.name!==stage.type?`${stage.type} · `:'')+(detail??'');
 return <div className={`bt-node mtc-task-node ${selected?'selected':''} ${status?'status-'+status.toLowerCase():''}`}>
  {serial&&<Handle type="target" position={targetPosition} id="in" isConnectable={isConnectable&&(ordered||!hasInput)} isConnectableStart={false} title={t('입력 연결점')}/>}
  <div className="node-heading">{!serial&&<small className="mtc-branch-number">{branchIndex+1}</small>}<NodeIcon type={stage.type}/><strong title={displayLabel(stage.name)}>{displayLabel(stage.name||stage.type)}</strong></div>
  <div className="node-detail" title={stageDetail}>{stageDetail}</div>
  {report&&<div className="node-status">{t(status==='RUNNING'?'실행 중':MTC_STAGE_STATUS[status])}</div>}
  {stage.children&&<button type="button" className="nodrag nopan mtc-open-child" onClick={event=>{event.stopPropagation();onOpenChildren?.(stage.id);}}><FolderOpen size={13}/>{t('하위 단계 열기')}</button>}
  {serial&&<Handle type="source" position={sourcePosition} id="out" isConnectable={isConnectable&&(ordered||!hasOutput)} isConnectableEnd={false} title={t('출력 연결점')}/>}
 </div>;
},sameNodeView);

const nodeTypes={stage:StageNode};
const fitViewOptions={padding:0.13,maxZoom:0.8};
const deleteKeys=['Delete','Backspace'];
const edgeId=(from,to)=>`${from}:${to}`;

export default function MtcTaskCanvas({spec,rootSpec=spec,path=[],owner=null,breadcrumbs=[],onNavigate,onOpenChildren,operation='plan',selection,onSelect,onEdit,onRevealInspector,onBack,busy,adapter=null}) {
 const {t,displayLabel}=useLocale();
 const container=useRef(null);
 const [connecting,setConnecting]=useState(false);
 const [flow,setFlow]=useState(null);
 const [measurements,setMeasurements]=useState({});
 const [dragPositions,setDragPositions]=useState({});
 const stageCount=spec.nodes.length;
 const serial=mtcTaskIsSerial(owner?.type);
 useCanvasFit(container,flow,fitViewOptions.padding);
 useEffect(()=>{if(flow&&stageCount&&container.current?.offsetWidth)flow.fitView(fitViewOptions);},[flow,stageCount]);

 const [nodes,edges]=useMemo(()=>{
  const names=new Map(spec.nodes.map(({id,name})=>[id,displayLabel(name)]));
  const inputs=new Set(spec.edges.map(edge=>edge.to));
  const outputs=new Set(spec.edges.map(edge=>edge.from));
  const reportById=new Map((adapter?.reports??[]).map(stage=>[stage.id,stage]));
  const statusOf=id=>{
   const report=reportById.get(id);
   if(adapter?.running?.some(stage=>stage.id===id&&stage.branch===report?.parent))return 'RUNNING';
   if(report?.solved!==true)return 'CONFIGURED';
   return adapter?.phase&&report.phase?.toUpperCase()===adapter.phase?'RUNNING':'PLANNED';
  };
  const ports={};
  if(adapter?.ordered)for(const edge of spec.edges){
   const from=dragPositions[edge.from]??spec.layout?.[edge.from],to=dragPositions[edge.to]??spec.layout?.[edge.to];
   if(from&&to&&from.y===to.y){
    ports[edge.from]={...ports[edge.from],sourcePosition:from.x<to.x?Position.Right:Position.Left};
    ports[edge.to]={...ports[edge.to],targetPosition:from.x<to.x?Position.Left:Position.Right};
   }
  }
  return [spec.nodes.map((stage,index)=>({id:stage.id,type:'stage',data:{stage,serial,onOpenChildren,busy,ordered:adapter?.ordered,describe:adapter?.describe,...ports[stage.id],report:reportById.get(stage.id),status:statusOf(stage.id),branchIndex:index,hasInput:inputs.has(stage.id),hasOutput:outputs.has(stage.id)},
   position:dragPositions[stage.id]??spec.layout?.[stage.id]??mtcTaskPosition(index),measured:measurements[stage.id],
   selected:selection?.kind==='stage'&&selection.id===stage.id,ariaLabel:displayLabel(stage.name||stage.type)})),
   spec.edges.map(({from,to})=>({id:edgeId(from,to),source:from,target:to,sourceHandle:'out',targetHandle:'in',type:'smoothstep',
    className:edgeState(statusOf(to)),markerEnd:{type:'arrowclosed',color:statusOf(to)==='RUNNING'?'var(--wire-active)':'var(--wire)',width:12,height:12},interactionWidth:24,
    selected:selection?.kind==='edge'&&selection.from===from&&selection.to===to,ariaLabel:`${names.get(from)} → ${names.get(to)}`}))];
 },[spec,selection,measurements,dragPositions,serial,onOpenChildren,busy,adapter,displayLabel]);

 const multi=useSelection({nodes,selected:selection?.kind==='stage'?selection.id:null,busy,kind:adapter?'transfer':'stages',
  copy:ids=>adapter?adapter.copy(ids,owner):stageClipboard(spec,ids),
  paste:(clip,id)=>onEdit(adapter?{type:'paste',id,clip}:pasteStages(rootSpec,spec,owner,path,clip)),
  align:positions=>adapter?.localLayout?setDragPositions(old=>({...old,...positions})):onEdit({type:'positions',positions}),
 });
 const selectStage=(id,reveal=false)=>{onSelect({kind:'stage',id});if(reveal)onRevealInspector();};
 const selectEdge=(edge,reveal=false)=>{onSelect({kind:'edge',from:edge.source,to:edge.target});if(reveal)onRevealInspector();};
 const valid=useCallback(({source,target})=>!busy&&serial&&(adapter?.canConnect??canConnectMtcStages)(spec,source,target),[spec,busy,serial,adapter]);
 const problem=adapter?adapter.problem:mtcTaskPlanProblem(rootSpec);
 return <section className="tree-canvas mtc-task-canvas" aria-label={t('MTC 단계 캔버스')}>
   <header className="graph-heading"><div className="native-canvas-caption">
    <nav className="mtc-breadcrumbs" aria-label={t('MTC 계층')}>
     <button type="button" onClick={()=>onNavigate?.([])} aria-label={t('MTC 루트')}>{adapter?.rootLabel??t('MTC 작업')}</button>
     {breadcrumbs.map((node,index)=><span key={node.id}> / <button type="button" aria-current={index===breadcrumbs.length-1?'page':undefined} onClick={()=>onNavigate?.(breadcrumbs.slice(0,index+1).map(node=>node.id))}>{displayLabel(node.name||node.type)}</button></span>)}
    </nav>
    <small>{t('{count}개 단계',{count:stageCount})} · {t('전체 {count}개 단계',{count:mtcTaskCount(rootSpec)})} · {t('{count}개 연결',{count:spec.edges.length})}</small>
    {adapter?.caption&&<small>{t(adapter.caption)}</small>}
   </div>
   {onBack&&<div className="mtc-canvas-tools"><button type="button" onClick={onBack}><ArrowLeft size={15}/>{t('작업 트리')}</button></div>}
  </header>
  <div ref={container} className="graph-viewport">
  {!stageCount&&<div className="empty-tree"><strong>{t('빈 MTC 작업')}</strong><p>{t('노드 라이브러리에서 첫 노드를 추가하세요.')}</p></div>}
  <ReactFlow nodes={multi.active?nodes.map(multi.decorate):nodes} edges={edges} nodeTypes={nodeTypes} onInit={setFlow} colorMode="dark"
   nodesConnectable={!busy&&serial&&!multi.active} nodesDraggable={!busy&&!multi.active} edgesReconnectable={false} deleteKeyCode={busy||multi.active?null:deleteKeys}
   selectionKeyCode={null} multiSelectionKeyCode={null} onConnectStart={()=>setConnecting(true)} onConnectEnd={()=>setConnecting(false)} minZoom={0.025} maxZoom={1.7} fitView fitViewOptions={fitViewOptions}
   onNodeClick={(event,node)=>{if(!multi.pick(event,node.id))selectStage(node.id,true);}}
   onEdgeClick={(_,edge)=>{multi.clear();selectEdge(edge,true);}} onPaneClick={()=>{multi.clear();onSelect(null);}}
   onNodesChange={changes=>{
    const resized=changes.filter(change=>change.type==='dimensions'&&change.dimensions);
    if(resized.length)setMeasurements(previous=>{
     const updated=resized.filter(({id,dimensions})=>previous[id]?.width!==dimensions.width||previous[id]?.height!==dimensions.height);
     return updated.length?{...previous,...Object.fromEntries(updated.map(({id,dimensions})=>[id,dimensions]))}:previous;
    });
    const selected=changes.find(change=>change.type==='select'&&change.selected);
    if(selected&&!multi.active)selectStage(selected.id);
    else if(!multi.active&&selection?.kind==='stage'&&changes.some(change=>change.type==='select'&&change.id===selection.id))onSelect(null);
    for(const {id,type,dragging,position} of changes){
     if(type!=='position'||!position||busy)continue;
     if(dragging)setDragPositions(previous=>({...previous,[id]:position}));
     else if(adapter?.localLayout)setDragPositions(previous=>({...previous,[id]:position}));
     else {setDragPositions({});onEdit({type:'position',id,position});}
    }
   }}
   onEdgesChange={changes=>{
    const selected=changes.find(change=>change.type==='select'&&change.selected);
    if(selected){const edge=edges.find(edge=>edge.id===selected.id);if(edge)selectEdge(edge);}
    else if(selection?.kind==='edge'&&changes.some(change=>change.type==='select'&&change.id===edgeId(selection.from,selection.to)))onSelect(null);
   }}
   onDelete={({nodes,edges})=>{
    if(busy)return;
    if(nodes.length)onEdit({type:'remove',id:nodes[0].id});
    else if(edges.length&&!adapter?.ordered)onEdit({type:'disconnect',from:edges[0].source,to:edges[0].target});
   }}
   isValidConnection={valid} onConnect={({source:from,target:to})=>onEdit({type:'connect',from,to})}>
   <Background color="var(--canvas-dot)" gap={18} size={1}/>
   <CanvasControls selection={multi} flow={flow} fit={()=>flow?.fitView({...fitViewOptions,duration:250})} onArrange={()=>{setDragPositions({});if(!adapter?.localLayout)onEdit({type:'arrange'});flow?.fitView(fitViewOptions);}} disabled={busy}/>
  </ReactFlow>
  </div>
  <CanvasStatus inline connecting={connecting} structure={stageCount?'그래프 연결 완료':'빈 작업'} problem={problem} mode={operation==='run'?'계획 후 실행':'경로 계획만'} busy={busy}
    hint={adapter?.ordered&&serial?'연결할 다음 노드로 드래그하면 순서가 바뀝니다. 노드를 삭제하면 이웃을 이어줍니다.':serial?'출력 연결점에서 다음 노드의 입력 연결점으로 드래그하세요.':owner?.type==='ComputeIK'?'하위 자세 생성기 하나를 추가하고 모니터 단계를 지정하세요.':'각 분기는 독립적입니다. 속성에서 분기 우선순위를 변경하세요.'}/>
  <SelectionBar selection={multi}/>
 </section>;
}
