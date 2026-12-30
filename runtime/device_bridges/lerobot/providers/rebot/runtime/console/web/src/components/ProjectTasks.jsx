import {useEffect,useLayoutEffect,useRef,useState} from 'react';
import {Archive,ChevronDown,ChevronRight,Ellipsis,Folder,FolderInput,FolderOpen,FolderPlus,Search} from 'lucide-react';
import {useLocale} from '../i18n';
import {usePreference} from './EditorPanels';
import NodeIcon from './NodeIcon';
import ProjectDialog from './ProjectDialog';
import './projects.css';

const unfiled={id:'',name:'Unfiled'};
const dragType='application/x-ax4lab-task';

export default function ProjectTasks({tasksAvailable,tasks,task,revision,dirty,archived,busy,onLoad,
 query,setQuery,projects,projectId,onEditProjects}){
 const {t,displayLabel}=useLocale();
 const [filter,setFilter]=useState(archived?'archived':'active');
 const [expanded,setExpanded]=usePreference('ax4lab.mtc.open-projects.v1',[]);
 const [dialog,setDialog]=useState(null);
 const [error,setError]=useState('');
 const [pending,setPending]=useState(false);
 const [drag,setDrag]=useState(null);
 const [hover,setHover]=useState(null);
 const listRef=useRef(null);
 const needle=query.trim().toLowerCase();
 const isArchive=filter==='archived';
 const rows=tasks.filter(item=>!!item.archived_at===isArchive);
 const folders=projects?.folders??[];
 const assignments=projects?.assignments??{};
 const selectedProject=folders.some(p=>p.id===projectId)?projectId:'';
 const canEdit=!!projects&&tasksAvailable&&!busy&&!pending;
 const groups=new Map([...folders,unfiled].map(p=>[p.id,{...p,items:[]}]));
 const draft=revision===null&&!isArchive;
 if(draft)groups.get(selectedProject).items.push({...task,draft:true});
 for(const item of rows)(groups.get(assignments[item.id])??groups.get('')).items.push(item);
 const available=[...groups.values()].filter(p=>p.items.length||(!isArchive&&p.id)||drag!==null);
 const visible=available.map(p=>needle&&!p.name.toLowerCase().includes(needle)?
  {...p,items:p.items.filter(item=>displayLabel(item.name).toLowerCase().includes(needle))}:p
 ).filter(p=>!needle||p.items.length||p.name.toLowerCase().includes(needle));
 const open=id=>{if(!expanded.includes(id))setExpanded([...expanded,id]);};
 useEffect(()=>setFilter(archived?'archived':'active'),[task.id,archived]);
 const selectedIndex=groups.get(selectedProject).items.findIndex(item=>item.id===task.id);
 const revealProject=!!folders.length&&selectedIndex!==-1&&(!!selectedProject||!draft);
 useEffect(()=>{if(revealProject)open(selectedProject);},[task.id,selectedProject,revealProject]);
 const selectedOpen=expanded.includes(selectedProject);
 useLayoutEffect(()=>{
  const list=listRef.current;
  const selected=list.querySelector('.task-row.selected');
  if(!selected)return;
  // Keep the current row in view without scrolling the whole editor.
  const reveal=()=>{
   const bounds=list.getBoundingClientRect(),row=selected.getBoundingClientRect();
   if(!bounds.height||row.top>=bounds.top&&row.bottom<=bounds.bottom)return;
   list.scrollTop+=(row.top-bounds.top)*list.offsetHeight/bounds.height;
  };
  reveal();
  const observer=new ResizeObserver(reveal);
  observer.observe(list);
  return ()=>observer.disconnect();
 },[task.id,selectedIndex,selectedProject,selectedOpen,draft,filter,needle]);
 const show=next=>{setError('');setDialog(next);};
 const submit=async changes=>{
  if(!canEdit)return;
  setPending(true);setError('');
  try{
   const next=await onEditProjects(changes);
   if(changes.action==='create')open(next.folders.at(-1).id);
   if(changes.action==='move')open(changes.project_id??'');
   if(changes.action==='delete')setExpanded(expanded.filter(id=>id!==changes.project_id));
   if(changes.action==='move'||changes.action==='create')setQuery('');
   setDialog(null);
  }catch(err){setError(err.message);}
  finally{setPending(false);}
 };
 function itemRow(item){
  if(item.draft)return <div key="draft" className="task-row selected draft-row" title={displayLabel(task.name)}>
   <NodeIcon type={task.root?.type==='MtcTask'?'MtcTask':'Sequence'}/><span>{displayLabel(task.name)}</span><small>{t('초안')}</small>
  </div>;
  const current=task.id===item.id;
  const name=displayLabel(item.name);
  return <div className="project-task" key={item.id}>
   <button type="button" className={'task-row'+(current?' selected':'')} aria-current={current?'true':undefined}
    onClick={()=>onLoad(item.id)} disabled={busy||!tasksAvailable} title={name+' · '+t('리비전')+' '+item.revision}
    draggable={canEdit} onDragStart={e=>{e.dataTransfer.setData(dragType,item.id);e.dataTransfer.effectAllowed='move';setDrag(item.id);}}
    onDragEnd={()=>{setDrag(null);setHover(null);}}>
    {item.archived_at?<Archive size={16}/>:<NodeIcon type="Sequence"/>}<span>{name}</span>{current&&dirty&&<i className="draft-dot"/>}
   </button>
   {projects&&<button type="button" className="project-icon move-one" disabled={!canEdit}
    aria-label={'Move '+name+' to project'} title="Move to project" onClick={()=>show({mode:'move',taskId:item.id})}><FolderInput size={15}/></button>}
  </div>;
 }
 function groupRow(group){
  const {id,name,items}=group;
  if(!id&&!folders.length)return items.map(itemRow);
  if(!id&&draft&&!selectedProject&&items.length===1&&drag===null)return itemRow(items[0]);
  const opened=!!needle||expanded.includes(id);
  const current=selectedProject===id&&items.some(item=>item.id===task.id);
  const canDrop=drag!==null&&canEdit&&(assignments[drag]??'')!==id;
  return <section key={id||'unfiled'} className={'project-group'+(current?' current':'')+(hover===id?' drop':'')}
   onDragOver={e=>{if(canDrop){e.preventDefault();e.dataTransfer.dropEffect='move';setHover(id);}}}
   onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget))setHover(null);}}
   onDrop={e=>{
    if(!canDrop||e.dataTransfer.getData(dragType)!==drag)return;
    e.preventDefault();setHover(null);setDrag(null);
    submit({action:'move',task_ids:[drag],project_id:id||null});
   }}>
   <div className="project-head">
    <button className="project-toggle" type="button" aria-expanded={opened} aria-label={name} title={name}
     onClick={()=>{if(needle)setQuery('');if(opened&&!needle)setExpanded(expanded.filter(item=>item!==id));else open(id);}}>
     {opened?<ChevronDown size={14}/>:<ChevronRight size={14}/>}
     {opened?<FolderOpen size={16}/>:<Folder size={16}/>}
     <span>{name}</span><small>{items.filter(x=>!x.draft).length}</small>
    </button>
    {id&&<button type="button" title="Edit project" aria-label={'Edit '+name+' project'} disabled={!canEdit}
     className="project-icon" onClick={()=>show({mode:'rename',folder:group})}><Ellipsis size={16}/></button>}
   </div>
   {opened&&<div className="project-children">{items.length?items.map(itemRow):<p className="library-empty">No tasks</p>}</div>}
  </section>;
 }
 return <>
  <div className="panel-heading task-projects-heading">
   <h2>{t('작업')}</h2>
   {projects&&<div>
    <button type="button" className="project-icon" aria-label="Move tasks" title="Move tasks" disabled={!canEdit||!rows.length}
     onClick={()=>show({mode:'move'})}><FolderInput size={16}/></button>
    <button type="button" className="project-icon" aria-label="New project" title="New project" disabled={!canEdit}
     onClick={()=>show({mode:'create'})}><FolderPlus size={17}/></button>
   </div>}
  </div>
  <div className="library-filter" role="group" aria-label={t('작업 목록 필터')}>
   {[['active','사용 중'],['archived','보관함']].map(([value,label])=><button key={value} type="button" aria-label={t(label)} aria-pressed={filter===value} onClick={()=>setFilter(value)}>{t(label)}<span>{tasksAvailable?tasks.filter(item=>!!item.archived_at===(value==='archived')).length:'—'}</span></button>)}
  </div>
  <label className="search-box"><Search size={15}/><input aria-label={t('작업과 노드 검색')} placeholder={projects?'Tasks, projects or nodes':t('작업·노드 검색')} value={query} onChange={e=>setQuery(e.target.value)}/></label>
  <div ref={listRef} className={'task-list'+(folders.length?' project-tree':'')}>
   {!tasksAvailable&&<p className="library-empty" role="status">{t(tasksAvailable===null?'작업 목록 조회 중':'작업 목록 조회 불가 · 콘솔 연결을 확인하세요.')}</p>}
   {visible.map(groupRow)}
   {tasksAvailable&&!visible.length&&<p className="library-empty">{t(needle?'검색 결과가 없습니다.':isArchive?'보관된 작업이 없습니다.':'저장된 작업이 없습니다. 새 작업으로 시작하세요.')}</p>}
  </div>
  {error&&!dialog&&<div className="field-error" role="alert">{error}</div>}
  {dialog&&<ProjectDialog {...{dialog,projects,pending,error,submit}} tasks={rows} close={()=>show(null)}/>}
 </>;
}
