import {memo,useEffect} from 'react';
import {Handle,Position,useUpdateNodeInternals} from '@xyflow/react';
import {Plus} from 'lucide-react';
import {sameNodeView} from '../canvasPresentation';
import {useLocale} from '../i18n';
import {capacity,nodeSummary,STATUS} from '../model';
import {MTC_STAGE_STATUS} from '../mtcGraph';
import NodeIcon from './NodeIcon';

// The same stored task node is used in the tree and above its editable path.
function TaskCard({data,selected}) {
 const {locale,t,displayLabel}=useLocale();
 const {node,status,root,error,trajectories,stage,calledTask,addRow,inline,order}=data;
 const target=data.targetPosition??(inline?Position.Left:Position.Top);
 const source=data.sourcePosition??(inline?Position.Left:Position.Bottom);
 const refresh=useUpdateNodeInternals();
 const hasOutput=data.hasOutput??capacity(node)>0;
 useEffect(()=>{refresh(node.id);},[node.id,node.type,root,hasOutput,target,source,refresh]);
 const summary=data.liveLabel||(calledTask?displayLabel(calledTask.name):stage?[stage.type,stage.solver].filter(Boolean).join(' · '):nodeSummary(node,locale,trajectories));
 const state=t(MTC_STAGE_STATUS[status]||STATUS[status]||status);
 const title=displayLabel(node.label);
 return <div data-node-path={node.id} className={`bt-node task-card ${selected?'selected':''} status-${status.toLowerCase()} ${error?'invalid':''}`}>
  {!root&&<Handle type="target" position={target} id={inline?'member':undefined} isConnectable={!stage}/>}
  <div className="node-heading">
   <NodeIcon type={node.type}/><strong title={displayLabel(stage?.name||node.label)}>{title}</strong>
   {calledTask&&<small className="call-revision">r{calledTask.revision}</small>}
   <span className={`state-dot state-${status.toLowerCase()}`} title={state}/>
  </div>
  <div className={calledTask?'node-detail call-target':'node-detail'} title={summary}>{summary}</div>
  {order&&<span className="task-order">{order}</span>}
  <div className="node-status">{error?t('검증 오류'):state}</div>
  {addRow&&<button type="button" className="card-add-row nodrag nopan" aria-label={'Add row at '+title}
   title="Add row" onClick={event=>{event.stopPropagation();addRow(node.id);}}><Plus size={15}/></button>}
  {(hasOutput||stage)&&<Handle type="source" position={source} id={inline?'children':undefined}
   isConnectable={!stage&&(!inline||capacity(node)>0)} style={!hasOutput?{visibility:'hidden'}:undefined}/>}
 </div>;
}

export default memo(TaskCard,sameNodeView);
