import {useState} from 'react';
import {taskFormats} from '../nodeLibrary';
import {capacity,createNode,findNode,LABELS} from '../model';
import {useLocale} from '../i18n';
import Modal from './Modal';
import NodeIcon from './NodeIcon';

const rows=[
 ['MtcTask','Build a motion path from individual stages'],
 ['MtcTransfer','Use the transfer stages and edit the route'],
 ['Sequence','Run children in order'],
 ['Fallback','Try children in order until one succeeds'],
 ['Repeat','Repeat one child'],
 ['Retry','Retry one child after a failure'],
];

export default function AddTaskRow({catalog,task,anchorId,onClose,onAdd,busy,error}){
 const {displayLabel,t}=useLocale();
 const formats=new Map(taskFormats(catalog).map(entry=>[entry.type,entry]));
 const options=rows.filter(([type])=>formats.has(type));
 const [chosenType,setType]=useState(null);
 // The task can open before the node catalog finishes loading.
 const type=formats.has(chosenType)?chosenType:options[0]?.[0];
 const [name,setName]=useState('');
 const {node,parent}=findNode(task,anchorId)??{node:task.root};
 const positions=[];
 if(!node)positions.push(['root','Start the empty task']);
 else{
  if(capacity(node)>node.children.length)positions.push(['child','Inside '+displayLabel(node.label)]);
  if(parent&&capacity(parent)>1)positions.push(['after','After '+displayLabel(node.label)],['before','Before '+displayLabel(node.label)]);
  else if(capacity(node)===1&&node.children.length)positions.push(['insideSequence','Inside '+displayLabel(node.label)+' in a new Sequence']);
  else if(!capacity(node))positions.push(['after','After '+displayLabel(node.label)+' in a new Sequence']);
 }
 const [where,setWhere]=useState(positions[0]?.[0]);
 function submit(e){
  e.preventDefault();
  const format=formats.get(type);
  if(!where||!format||busy)return;
  const row=createNode(type,format.defaults,name.trim()||t(LABELS[type]));
  onAdd(node,row,where);
 }
 return <Modal title="Add row" onClose={onClose}>
  <form onSubmit={submit}>
   <label className="modal-field">Position<select value={where} onChange={e=>setWhere(e.target.value)}>
    {positions.map(([value,label])=><option key={value} value={value}>{label}</option>)}
   </select></label>
   {!options.length&&<p role="status">Waiting for the node library…</p>}
   <div className="task-row-formats">
    {options.map(([id,description])=><button key={id} type="button" aria-pressed={type===id} onClick={()=>setType(id)}>
     <NodeIcon type={id}/><span><strong>{id}</strong><small>{description}</small></span>
    </button>)}
   </div>
   <label className="modal-field">Row name<input value={name} placeholder={t(LABELS[type]||type)} maxLength={160} onChange={e=>setName(e.target.value)}/></label>
   {error}
   <footer><button type="button" onClick={onClose}>Cancel</button>
    <button className="primary" type="submit" disabled={!type||!where||busy}>Add row</button></footer>
  </form>
 </Modal>;
}
