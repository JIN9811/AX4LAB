import {useState} from 'react';
import {Plus, X} from 'lucide-react';
import {displayLabel} from '../locale';

const ref=t=>({task_id:t.id,revision:t.revision});
const label=t=>[t.id,displayLabel(t.name)+' · r'+t.revision];
const bed=key=>({printer_left:'Left bed',printer_right:'Right bed'})[key]??key;

export function useAutoReset(task,projectId,catalog){
 const [enabled,setEnabled]=useState(false),[first,setFirst]=useState(false);
 const key='ax4lab.mtc.reset.'+projectId+'.'+task.id;
 const [links,setLinks]=useState(()=>{
  try{return JSON.parse(localStorage.getItem(key))||{};}catch{return {};}
 });
 function change(patch){
  const next={...links,...patch};
  setLinks(next);
  try{localStorage.setItem(key,JSON.stringify(next));}catch{/* Session only. */}
 }
 const tasks=catalog?.tasks.filter(t=>t.transfer&&!t.archived_at)??[];
 const route=task.transfer;
 const choices=tasks.filter(t=>(catalog.projects?.assignments?.[t.id]??'unfiled')===projectId&&
  t.transfer.destination===route?.destination);
 const returns=tasks.filter(t=>t.transfer.source===route?.destination);
 const rescues=tasks.filter(t=>t.transfer.source==='table'&&t.transfer.destination===route?.destination&&route?.source!=='table');
 const linked=rescues.find(t=>t.id===links.tableRecovery)??(links.tableRecovery===undefined&&rescues.length===1?rescues[0]:null);
 const order=[task.id,...(links.order??[])];
 const rows=order.map(id=>{
  const entry=choices.find(t=>t.id===id);
  const matches=returns.filter(t=>t.transfer.destination===entry?.transfer.source);
  const reset=matches.find(t=>t.id===links.resets?.[id])??(!links.resets?.[id]&&matches.length===1?matches[0]:null);
  return {entry,reset,matches};
 });
 const valid=rows.every(({entry,reset})=>entry&&reset);
 const sequence=valid?rows.map(({entry,reset})=>({...ref(entry),reset:ref(reset)})):[];
 return {enabled,setEnabled,first,setFirst,rows,choices,valid,sequence,available:!!route,change,links,
  rescues,tableRecovery:linked?ref(linked):null};
}

export function AutoReset({config,Picker}){
 const {enabled,setEnabled,first,setFirst,rows,choices,links,change}=config;
 const order=links.order??[];
 return <div className="skill-auto">
  <div className="skill-heading">
   <label><input type="checkbox" checked={enabled} onChange={e=>setEnabled(e.target.checked)}/>Auto Reset</label>
   {enabled&&<label><input type="checkbox" checked={first} onChange={e=>setFirst(e.target.checked)}/>Reset before first episode</label>}
  </div>
  {enabled&&<>
   {rows.map(({entry,reset,matches},i)=><div className="skill-reset-row" key={i}>
    <Picker label={'Record '+(i+1)} value={entry?.id??''} disabled={i===0}
     options={[...(!entry?[['','Select a saved task']]:[]),...choices.map(label)]}
     onChange={id=>change({order:order.map((prev,j)=>j===i-1?id:prev)})}/>
    <Picker label={'Reset to '+(entry?bed(entry.transfer.source):'source')} value={reset?.id??''} disabled={!matches.length}
     options={[...(!reset?[['',matches.length?'Choose a reset task':'No matching return task']]:[]),...matches.map(label)]}
     onChange={id=>change({resets:{...links.resets,[entry.id]:id}})}/>
    {i>0&&<button type="button" aria-label={'Remove task '+(i+1)} onClick={()=>change({order:order.filter((_,j)=>j!==i-1)})}><X size={14}/></button>}
   </div>)}
   {config.rescues.length>0&&<div className="skill-reset-row">
    <Picker label="After a missed table pickup" value={config.tableRecovery?.task_id??''}
     options={[[ '', 'Stop collection' ], ...config.rescues.map(label)]}
     onChange={id=>change({tableRecovery:id})}/>
    {config.tableRecovery&&<span>Return HOME, recover the specimen, then retry this episode.</span>}
   </div>}
   <div className="skill-heading">
    <span>Repeat in order to the project count. Resets run before the next task, outside the recording.</span>
    <button type="button" disabled={!choices.length} onClick={()=>{
     const next=choices.find(t=>t.id!==rows.at(-1)?.entry?.id&&!order.includes(t.id))??choices[0];
     change({order:[...order,next.id]});
    }}><Plus size={14}/>Add next task</button>
   </div>
  </>}
 </div>;
}

export function CollectionProgress({batch,act,busy}){
 if(!batch?.id)return null;
 if(!batch.active){
  if(batch.error)return <p role="alert">Auto Reset · {batch.error}</p>;
  return <p role="status">Collection {batch.phase} · {batch.saved} / {batch.goal} episodes</p>;
 }
 const resetting=batch.phase==='resetting';
 return <div className="skill-heading">
  <div role="status">
   <strong>Episode {batch.episode??Math.min(batch.saved+1,batch.goal)} / {batch.goal} · {batch.phase}</strong>
   {resetting&&batch.saving&&<span> · Saving previous episode</span>}
   {resetting&&batch.preparing&&<span> · Preparing cameras</span>}
   {batch.recoveries>0&&<span> · Recoveries {batch.recoveries}</span>}
   {batch.phase==='recovering'&&<span> · {batch.recovery_name}</span>}
   <p>{resetting?batch.reset_name+' → ':''}{batch.task_name}</p>
  </div>
  <button disabled={busy||batch.stopping} onClick={()=>act('auto_stop',{id:batch.id})}>
   {batch.stopping?'Stopping after current task…':resetting?'Stop after reset':batch.phase==='warming'?'Stop collection':'Stop after episode'}
  </button>
 </div>;
}
