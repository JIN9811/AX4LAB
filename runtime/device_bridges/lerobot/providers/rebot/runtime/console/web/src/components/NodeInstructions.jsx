import {useMemo,useState} from 'react';
import {displayLabel} from '../locale';
import {taskNodes} from '../taskNodes';

const label=node=>displayLabel(node.name||node.label||node.type);

// Recording preferences are local to one revision. They are never task edits.
export function useNodeInstructions(task,revision){
 const key='ax4lab.mtc.instructions.v1.'+task.id+'.'+revision;
 const items=useMemo(()=>Array.from(taskNodes(task.root).entries.values()),[task.root]);
 const [draft,setDraft]=useState(()=>{
  try{
   const saved=JSON.parse(localStorage.getItem(key));
   if(saved&&typeof saved==='object')return saved;
  }catch{/* Storage may be disabled. */}
  return {};
 });
 const set=(path,text)=>{
  const next={...draft,[path]:text};
  setDraft(next);
  try{localStorage.setItem(key,JSON.stringify(next));}catch{/* Keep this session editable. */}
 };
 // Keep the recorded revision's choices even after its task is edited.
 const instructions=()=>Object.fromEntries(items.map(({node,key})=>[key,draft[key]?.trim()||label(node)]));
 return {items,draft,set,instructions};
}

export default function NodeInstructions({items,draft,set}){
 const [filter,setFilter]=useState('');
 if(!items.length)return null;
 const query=filter.trim().toLowerCase();
 const rows=items.filter(({node,key})=>(key+' '+node.type+' '+label(node)).toLowerCase().includes(query));
 return <div className="skill-node-editor">
  <div className="skill-heading">
   <h3>Node instructions <span>· {items.length} nodes</span></h3>
   <input aria-label="Filter nodes" type="search" placeholder="Filter by name, ID or type" value={filter} onChange={e=>setFilter(e.target.value)}/>
  </div>
  <p>Each instruction follows the saved node ID. Stages without a timestamp stay with their parent in the recording.</p>
  <div className="skill-nodes">
   {rows.map(({node,key,scope})=><label key={key} className={scope?'':'skill-node-parent'}>
    <span>{label(node)}<small title={key}>{key}</small></span>
    <input aria-label={'Instruction for '+key} maxLength={512} value={draft[key]??label(node)}
     placeholder={label(node)} onChange={e=>set(key,e.target.value)}/>
   </label>)}
   {!rows.length&&<p>No matching nodes</p>}
  </div>
 </div>;
}
