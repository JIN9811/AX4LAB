import {useEffect,useLayoutEffect,useRef,useState} from 'react';
import {usePreference} from './EditorPanels';
import {ChevronDown,Star,Search,Copy,Trash2,Archive,ArchiveRestore} from 'lucide-react';
import NodeIcon from './NodeIcon';
import {MTC_TASK_MAX_STAGES,mtcTaskAddProblem,mtcTaskCount,mtcTaskScope} from '../mtcTask';
import {nodeLibrary} from '../nodeLibrary';
import Modal from './Modal';
import {useLocale} from '../i18n';
const categories=[
 ['Flow control',['Sequence','Fallback','Repeat','Retry','Wait','Merger','Alternatives','ComputeIK']],
 ['Motion',['MoveTo','MoveRelative','Connect','Gripper','ReplayTrajectory','CurrentState','FixedState']],
 ['Vision & scene',['GraspDetect','GraspModel','GraspCandidate','GeneratePose','GeneratePlacePose','GenerateGraspPose','ModifyPlanningScene']],
];
const toggle=(list,id)=>list.includes(id)?list.filter(key=>key!==id):[...list,id];
export default function Library({tasksAvailable=true,tasks,task,revision,dirty,archived,catalog,busy,onLoad,onDuplicate,onArchive,onRestore,onDelete,onAdd,nativeMtc,nativePath=[],variantProblem,onAddStage}) {
 const {t,displayLabel}=useLocale();const [query,setQuery]=useState('');const [filter,setFilter]=useState(archived?'archived':'active');
 const [choice,setChoice]=useState(null);
 useEffect(()=>setChoice(null),[task.id]);
 useEffect(()=>setFilter(archived?'archived':'active'),[task.id,archived]);
 const scope=nativeMtc?mtcTaskScope(nativeMtc,nativePath):null;
 const total=nativeMtc?mtcTaskCount(nativeMtc):0;
 const match=text=>text.toLowerCase().includes(query.trim().toLowerCase());
 const visible=tasks.filter(item=>(!!item.archived_at===(filter==='archived'))&&match(displayLabel(item.name)));
 const draftVisible=filter==='active'&&revision===null&&match(displayLabel(task.name));
 const listRef=useRef(null);
 const selectedIndex=visible.findIndex(item=>item.id===task.id);
 useLayoutEffect(()=>{
  const list=listRef.current;
  const selected=list.querySelector('.task-row.selected');
  if(!selected)return;
  // Keep the active task in view without scrolling the editor or the window.
  const reveal=()=>{
   const bounds=list.getBoundingClientRect();
   const row=selected.getBoundingClientRect();
   if(!bounds.height||row.top>=bounds.top&&row.bottom<=bounds.bottom)return;
   list.scrollTop+=(row.top-bounds.top)*list.offsetHeight/bounds.height;
  };
  reveal();
  const observer=new ResizeObserver(reveal);
  observer.observe(list);
  return ()=>observer.disconnect();
 },[task.id,selectedIndex,draftVisible]);
 const [stars,setStars]=usePreference('ax4lab.mtc.favorites.v1',[]);
 const [collapsed,setCollapsed]=usePreference('ax4lab.mtc.sections.v1',[]);
 const groups=new Map(['Favorites',...categories.map(([title])=>title),'Tasks & measurements'].map(title=>[title,[]]));
 for(const entry of nodeLibrary(catalog)){
  if(!match(`${t(entry.label)} ${entry.variants.map(v=>`${v.type} ${t(v.label)} ${t(v.description??'')}`).join(' ')}`))continue;
  const category=categories.find(([,icons])=>icons.includes(entry.icon))?.[0]??'Tasks & measurements';
  groups.get(stars.includes(entry.id)?'Favorites':category).push(entry);
 }
 const problem=variant=>variantProblem?variantProblem(variant):variant.type==='ReadMeasurement'?'ReadMeasurement는 센서 읽기를 실행하는 이송 어댑터 안에서 추가하세요.':variant.kind==='stage'&&nativeMtc?mtcTaskAddProblem(nativeMtc,nativePath,variant.type):'';
 const addVariant=variant=>{
  if(busy||archived||problem(variant))return;
  setChoice(null);
  if(variant.kind==='stage')onAddStage(variant.type);else onAdd(variant.item);
 };
 return <aside className="library" aria-label={t('작업과 노드 라이브러리')}>
  <div className="panel-heading"><h2>{t('작업')}</h2></div>
  <div className="library-filter" role="group" aria-label={t('작업 목록 필터')}>{[['active','사용 중'],['archived','보관함']].map(([value,label])=><button key={value} type="button" aria-label={t(label)} aria-pressed={filter===value} onClick={()=>setFilter(value)}>{t(label)}<span>{tasksAvailable?tasks.filter(item=>!!item.archived_at===(value==='archived')).length:'—'}</span></button>)}</div>
  <label className="search-box"><Search size={15}/><input aria-label={t('작업과 노드 검색')} placeholder={t('작업·노드 검색')} value={query} onChange={e=>setQuery(e.target.value)}/></label>
  <div ref={listRef} className="task-list">
   {!tasksAvailable&&<p className="library-empty" role="status">{t(tasksAvailable===null?'작업 목록 조회 중':'작업 목록 조회 불가 · 콘솔 연결을 확인하세요.')}</p>}
   {draftVisible&&<div className="task-row selected draft-row" title={displayLabel(task.name)}><NodeIcon type={task.root?.type==='MtcTask'?'MtcTask':'Sequence'}/><span>{displayLabel(task.name)}</span><small>{t('초안')}</small></div>}
   {visible.map(item=><button key={item.id} className={`task-row ${task.id===item.id?'selected':''}`} aria-current={task.id===item.id?'true':undefined} onClick={()=>onLoad(item.id)} disabled={busy||!tasksAvailable} title={`${displayLabel(item.name)} · ${t('리비전')} ${item.revision}`}>{item.archived_at?<Archive size={17}/>:<NodeIcon type="Sequence"/>}<span>{displayLabel(item.name)}</span>{task.id===item.id&&dirty&&<i className="draft-dot"/>}</button>)}
   {tasksAvailable&&!visible.length&&!draftVisible&&<p className="library-empty">{t(query.trim()?'검색 결과가 없습니다.':filter==='archived'?'보관된 작업이 없습니다.':'저장된 작업이 없습니다. 새 작업으로 시작하세요.')}</p>}
  </div>
  <div className="library-actions"><button onClick={onDuplicate} disabled={busy}><Copy size={14}/>{t('복제')}</button>{archived?<><button onClick={onRestore} disabled={busy}><ArchiveRestore size={14}/>{t('복원')}</button><button onClick={onDelete} disabled={busy}><Trash2 size={14}/>{t('영구 삭제')}</button></>:<button onClick={onArchive} disabled={busy||revision===null}><Archive size={14}/>{t('보관')}</button>}</div>
  <div className="section-divider"/>
   <div className="panel-heading"><h2>{t('노드 라이브러리')}</h2></div>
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
