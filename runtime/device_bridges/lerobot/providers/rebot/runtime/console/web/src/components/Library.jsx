import {useEffect,useState} from 'react';
import {usePreference} from './EditorPanels';
import {ChevronDown,Plus,Star,Copy,Trash2,Archive,ArchiveRestore} from 'lucide-react';
import NodeIcon from './NodeIcon';
import ProjectTasks from './ProjectTasks';
import {MTC_TASK_MAX_STAGES,mtcTaskAddProblem,mtcTaskCount,mtcTaskScope} from '../mtcTask';
import {nodeLibrary} from '../nodeLibrary';
import {supportsTransferStage} from '../transferEditor';
import Modal from './Modal';
import {useLocale} from '../i18n';
const categories=[
 ['Flow control',['Sequence','CallTask','Fallback','Repeat','Retry','Wait','Merger','Alternatives']],
 ['Motion',['MoveTo','MoveRelative','Connect','Gripper','MoveUntilContact','ForceControlledMove','ReplayTrajectory']],
 ['Planning',['CurrentState','FixedState','ComputeIK','GeneratePose','GeneratePlacePose','GenerateGraspPose','ModifyPlanningScene']],
 ['Vision & models',['GraspDetect','GraspModel','GraspCandidate','VLA']],
 ['Measurements',['ReadMeasurement']],
 ['Path templates',['MtcTransfer','MtcTask']],
];
const toggle=(list,id)=>list.includes(id)?list.filter(key=>key!==id):[...list,id];
export default function Library({inlineTransfer,onAddRow,projects,projectId,onEditProjects,tasksAvailable=true,tasks,task,revision,dirty,archived,catalog,busy,onLoad,onDuplicate,onArchive,onRestore,onDelete,onAdd,nativeMtc,nativePath=[],variantProblem,onAddStage}) {
 const {t,displayLabel}=useLocale();const [query,setQuery]=useState('');
 const [choice,setChoice]=useState(null);
 useEffect(()=>setChoice(null),[task.id]);
 const scope=nativeMtc?mtcTaskScope(nativeMtc,nativePath):null;
 const total=nativeMtc?mtcTaskCount(nativeMtc):0;
 const match=text=>text.toLowerCase().includes(query.trim().toLowerCase());
 const [stars,setStars]=usePreference('ax4lab.mtc.favorites.v1',[]);
 const [collapsed,setCollapsed]=usePreference('ax4lab.mtc.sections.v1',[]);
 const problem=variant=>variantProblem?variantProblem(variant):variant.type==='ReadMeasurement'?'ReadMeasurement는 센서 읽기를 실행하는 이송 어댑터 안에서 추가하세요.':variant.kind==='stage'&&nativeMtc?mtcTaskAddProblem(nativeMtc,nativePath,variant.type):'';
 const [showAll,setShowAll]=useState(false);
 const scoped=inlineTransfer&&nativePath.length>0;
 const stageFormat=v=>supportsTransferStage(inlineTransfer,v);
 const available=scoped?problem({kind:'stage',type:'MoveTo'}):null;
 const groups=new Map(['Favorites',...categories.map(([title])=>title),'Tasks & measurements'].map(title=>[title,[]]));
 for(const entry of nodeLibrary(catalog)){
  if(!match(`${entry.icon==='CallTask'?'function call subtask task call':''} ${t(entry.label)} ${entry.variants.map(v=>`${v.type} ${t(v.label)} ${t(v.description??'')}`).join(' ')}`))continue;
  if(scoped&&!showAll&&!query.trim()&&!entry.variants.some(stageFormat))continue;
  const category=categories.find(([,icons])=>icons.includes(entry.icon))?.[0]??'Tasks & measurements';
  groups.get(stars.includes(entry.id)?'Favorites':category).push(entry);
 }
 const addVariant=variant=>{
  if(busy||archived||problem(variant))return;
  setChoice(null);
  if(variant.kind==='stage')onAddStage(variant.type);else onAdd(variant.item);
 };
 return <aside className="library" aria-label={t('작업과 노드 라이브러리')}>
  <ProjectTasks {...{tasksAvailable,tasks,task,revision,dirty,archived,busy,onLoad,query,setQuery,projects,projectId,onEditProjects}}/>
  <div className="library-actions"><button onClick={onDuplicate} disabled={busy}><Copy size={14}/>{t('복제')}</button>{archived?<><button onClick={onRestore} disabled={busy}><ArchiveRestore size={14}/>{t('복원')}</button><button onClick={onDelete} disabled={busy}><Trash2 size={14}/>{t('영구 삭제')}</button></>:<button onClick={onArchive} disabled={busy||revision===null}><Archive size={14}/>{t('보관')}</button>}</div>
  <div className="section-divider"/>
   <div className="panel-heading"><h2>{t('노드 라이브러리')}</h2>
    {onAddRow&&<button type="button" className="new-task-row" disabled={busy||archived||!catalog.length} onClick={onAddRow}><Plus size={14}/>Add row</button>}
   </div>
   {scoped&&<button type="button" className="row-scope" aria-pressed={showAll} onClick={()=>setShowAll(!showAll)}>{showAll?'Path only':'Show all'}</button>}
   {available&&<p className="small muted">{t(available)}</p>}
   {scope?.owner&&<p className="small muted">{t('추가 위치')}: {displayLabel(scope.owner.name)||scope.owner.type}</p>}
   <div className="palette node-palette">
    {[...groups].map(([title,entries])=>{
     if(!entries.length)return null;
     const open=!!query.trim()||!collapsed.includes(title);
     return <section key={title}>
      <button type="button" className="category-toggle" aria-expanded={open} disabled={!!query.trim()}
       onClick={()=>setCollapsed(toggle(collapsed,title))}>
       <ChevronDown size={14}/>{t(title)}<small>{entries.length}</small>
      </button>
      {open&&entries.map(entry=>{
       const starred=stars.includes(entry.id);
       const blocked=entry.variants.every(v=>!!problem(v))?t(problem(entry.variants[0])):'';
       return <div key={entry.id} className="node-choice">
        <button type="button" onClick={()=>entry.variants.length===1?addVariant(entry.variants[0]):setChoice(entry)}
         aria-label={`${t(entry.label)} ${t('노드 추가')}`} title={[...new Set(entry.variants.map(v=>v.type))].join(' / ')}
         aria-description={blocked||undefined} disabled={busy||archived||!!blocked}>
         <NodeIcon type={entry.icon}/><span title={blocked||undefined}>{t(entry.label)}</span>
        </button>
        <button type="button" className="star-node" role="checkbox" aria-label={t('Favorite {name}',{name:t(entry.label)})} aria-checked={starred}
         title={t(starred?'Remove from favorites':'Add to favorites')} onClick={()=>setStars(toggle(stars,entry.id))}>
         <Star size={15} fill={starred?'currentColor':'none'}/>
        </button>
       </div>;
      })}
     </section>;
    })}
    {query.trim()&&![...groups.values()].some(items=>items.length)&&<p className="library-empty">{t('No matching nodes')}</p>}
   </div>
   {total>=MTC_TASK_MAX_STAGES&&<p className="small muted">{t('최대 48개 MTC 단계를 추가할 수 있습니다.')}</p>}
  {!catalog.length&&<p className="small muted">{t('등록된 노드 목록을 기다리는 중입니다.')}</p>}
  {choice&&<Modal title={t('노드 추가')} onClose={()=>setChoice(null)}><div className="node-format-options">
   {choice.variants.map(variant=><button type="button" key={variant.key} disabled={busy||archived||!!problem(variant)} title={t(problem(variant))||undefined} onClick={()=>addVariant(variant)}>
    <NodeIcon type={variant.type}/><span>{t(variant.label)}</span>
   </button>)}
  </div></Modal>}
 </aside>;
}
