import {useState} from 'react';
import {Search,Trash2} from 'lucide-react';
import Modal from './Modal';
import {useLocale} from '../i18n';

export default function ProjectDialog({dialog,projects,tasks,pending,error,submit,close}) {
 const {displayLabel}=useLocale();
 const {folder,taskId}=dialog;
 const [mode,setMode]=useState(dialog.mode);
 const [name,setName]=useState(folder?.name??'');
 const [selection,setSelection]=useState(()=>taskId?[taskId]:[]);
 const [query,setQuery]=useState('');
 const [destination,setDestination]=useState('');
 const titles={create:'New project',rename:'Edit project',delete:'Delete project',move:'Move tasks'};
 const assigned=Object.values(projects.assignments).filter(id=>id===folder?.id).length;
 const labels=new Map(projects.folders.map(p=>[p.id,p.name]));
 const needle=query.trim().toLowerCase();
 const shown=tasks.filter(item=>[displayLabel(item.name),labels.get(projects.assignments[item.id])].some(s=>s?.toLowerCase().includes(needle)));
 const selected=new Set(selection);
 const allShown=shown.length>0&&shown.every(item=>selected.has(item.id));
 const creating=mode==='create'||(mode==='move'&&destination==='new');
 const valid=(!creating&&mode!=='rename'||name.trim())&&(mode!=='move'||selection.length&&destination);
 const field=<label className="modal-field">Project name
   <input autoFocus value={name} onChange={e=>setName(e.target.value)} placeholder="Project name" maxLength={80} required/>
 </label>;
 function save(event){
  event.preventDefault();
  if(pending||!valid)return;
  if(mode==='move'){
   submit(creating?{action:'create',name:name.trim(),task_ids:selection}
    :{action:'move',task_ids:selection,project_id:destination==='unfiled'?null:destination});
  }else if(mode==='create')submit({action:'create',name:name.trim()});
  else if(mode==='rename')submit({action:'rename',project_id:folder.id,name:name.trim()});
  else submit({action:'delete',project_id:folder.id});
 }
 return <Modal title={titles[mode]} onClose={()=>{if(!pending)close();}}>
  <form className="project-form" onSubmit={save}>
   {mode==='delete'?<p>Delete <strong>{folder.name}</strong>? {assigned>0&&<>All {assigned} assigned {assigned===1?'task':'tasks'} will move to Unfiled. </>}No tasks or run history will be deleted.</p>
    :mode!=='move'?field:<>
     <div className="project-selection">
      <label className="search-box"><Search size={15}/><input placeholder="Search tasks or projects" aria-label="Search tasks or projects" value={query} onChange={e=>setQuery(e.target.value)}/></label>
      <button type="button" disabled={!shown.length||pending} onClick={()=>{
       for(const item of shown)if(allShown)selected.delete(item.id);else selected.add(item.id);
       setSelection([...selected]);
      }}>{allShown?'Clear visible':'Select visible'}</button>
     </div>
     <div className="project-checklist">
      {shown.map(item=><label key={item.id}>
       <input type="checkbox" checked={selected.has(item.id)} onChange={e=>setSelection(e.target.checked?[...selection,item.id]:selection.filter(id=>id!==item.id))}/>
       <span>{displayLabel(item.name)}</span><small>{labels.get(projects.assignments[item.id])??'Unfiled'}</small>
      </label>)}
      {!shown.length&&<p className="library-empty">No matching tasks</p>}
     </div>
     <label className="modal-field">Destination
      <select value={destination} onChange={e=>setDestination(e.target.value)} required>
       <option value="" disabled>Choose a project</option>
       {projects.folders.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
       <option value="unfiled">Unfiled</option>
       <option value="new">+ New project</option>
      </select>
     </label>
     {creating&&field}
    </>}
   {error&&<div role="alert" className="field-error">{error}</div>}
   <footer>
    {mode==='rename'&&<button type="button" className="project-remove" disabled={pending} onClick={()=>setMode('delete')}><Trash2 size={14}/>Delete project</button>}
    <button type="button" disabled={pending} onClick={close}>Cancel</button>
    <button className={mode==='delete'?'danger':'primary'} type="submit" disabled={pending||!valid}>
     {mode==='move'?'Move '+selection.length+(selection.length===1?' task':' tasks'):mode==='delete'?'Delete project':mode==='create'?'Create project':'Save changes'}
    </button>
   </footer>
  </form>
 </Modal>;
}
