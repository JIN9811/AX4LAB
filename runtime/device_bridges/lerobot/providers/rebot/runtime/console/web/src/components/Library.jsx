import {useEffect,useState} from 'react';
import {Search,Copy,Trash2,Plus,Archive,ArchiveRestore} from 'lucide-react';
import NodeIcon from './NodeIcon';
import {MTC_TASK_MAX_STAGES,mtcTaskAddProblem,mtcTaskCount,mtcTaskScope} from '../mtcTask';
import {nodeLibrary} from '../nodeLibrary';
import Modal from './Modal';
import {useLocale} from '../i18n';
export default function Library({tasks,task,revision,dirty,archived,catalog,busy,onLoad,onDuplicate,onArchive,onRestore,onDelete,onAdd,nativeMtc,nativePath=[],variantProblem,onAddStage}) {
 const {t}=useLocale();const [query,setQuery]=useState('');const [filter,setFilter]=useState(archived?'archived':'active');
 const [choice,setChoice]=useState(null);
 useEffect(()=>setChoice(null),[task.id]);
 useEffect(()=>setFilter(archived?'archived':'active'),[task.id,archived]);
 const scope=nativeMtc?mtcTaskScope(nativeMtc,nativePath):null;
 const total=nativeMtc?mtcTaskCount(nativeMtc):0;
 const match=text=>text.toLowerCase().includes(query.trim().toLowerCase());
 const visible=tasks.filter(item=>(!!item.archived_at===(filter==='archived'))&&match(item.name));
 const draftVisible=filter==='active'&&revision===null&&match(task.name);
 const entries=nodeLibrary(catalog);
 const problem=variant=>variantProblem?variantProblem(variant):variant.type==='ReadMeasurement'?'ReadMeasurement는 센서 읽기를 실행하는 이송 어댑터 안에서 추가하세요.':variant.kind==='stage'&&nativeMtc?mtcTaskAddProblem(nativeMtc,nativePath,variant.type):'';
 const addVariant=variant=>{
  if(busy||archived||problem(variant))return;
  setChoice(null);
  if(variant.kind==='stage')onAddStage(variant.type);else onAdd(variant.item);
 };
 return <aside className="library" aria-label={t('작업과 노드 라이브러리')}>
  <div className="panel-heading"><h2>{t('작업')}</h2></div>
  <div className="library-filter" role="group" aria-label={t('작업 목록 필터')}>{[['active','사용 중'],['archived','보관함']].map(([value,label])=><button key={value} type="button" aria-label={t(label)} aria-pressed={filter===value} onClick={()=>setFilter(value)}>{t(label)}<span>{tasks.filter(item=>!!item.archived_at===(value==='archived')).length}</span></button>)}</div>
  <label className="search-box"><Search size={15}/><input aria-label={t('작업과 노드 검색')} placeholder={t('작업·노드 검색')} value={query} onChange={e=>setQuery(e.target.value)}/></label>
  <div className="task-list">
   {draftVisible&&<div className="task-row selected draft-row" title={task.name}><NodeIcon type={task.root?.type==='MtcTask'?'MtcTask':'Sequence'}/><span>{task.name}</span><small>{t('초안')}</small></div>}
   {visible.map(item=><button key={item.id} className={`task-row ${task.id===item.id?'selected':''}`} aria-current={task.id===item.id?'true':undefined} onClick={()=>onLoad(item.id)} disabled={busy} title={`${item.name} · ${t('리비전')} ${item.revision}`}>{item.archived_at?<Archive size={17}/>:<NodeIcon type="Sequence"/>}<span>{item.name}</span>{task.id===item.id&&dirty&&<i className="draft-dot"/>}</button>)}
   {!visible.length&&!draftVisible&&<p className="library-empty">{t(query.trim()?'검색 결과가 없습니다.':filter==='archived'?'보관된 작업이 없습니다.':'저장된 작업이 없습니다. 새 작업으로 시작하세요.')}</p>}
  </div>
  <div className="library-actions"><button onClick={onDuplicate} disabled={busy}><Copy size={14}/>{t('복제')}</button>{archived?<><button onClick={onRestore} disabled={busy}><ArchiveRestore size={14}/>{t('복원')}</button><button onClick={onDelete} disabled={busy}><Trash2 size={14}/>{t('영구 삭제')}</button></>:<button onClick={onArchive} disabled={busy||revision===null}><Archive size={14}/>{t('보관')}</button>}</div>
  <div className="section-divider"/>
   <div className="panel-heading"><h2>{t('노드 라이브러리')}</h2></div>
   {scope?.owner&&<p className="small muted">{t('추가 위치')}: {scope.owner.name||scope.owner.type}</p>}
   <div className="palette node-palette">{entries.filter(entry=>match(`${t(entry.label)} ${entry.variants.map(v=>`${v.type} ${t(v.label)} ${t(v.description??'')}`).join(' ')}`)).map(entry=>
    <button type="button" key={entry.id} onClick={()=>entry.variants.length===1?addVariant(entry.variants[0]):setChoice(entry)}
     aria-label={`${t(entry.label)} ${t('노드 추가')}`} title={[...new Set(entry.variants.map(v=>v.type))].join(' / ')} aria-description={entry.variants.every(v=>!!problem(v))?t(problem(entry.variants[0])):undefined} disabled={busy||archived||entry.variants.every(v=>!!problem(v))}>
     <NodeIcon type={entry.icon}/><span title={entry.variants.every(v=>!!problem(v))?t(problem(entry.variants[0])):undefined}>{t(entry.label)}</span><Plus className="add-icon" size={14}/>
    </button>)}</div>
   {total>=MTC_TASK_MAX_STAGES&&<p className="small muted">{t('최대 48개 MTC 단계를 추가할 수 있습니다.')}</p>}
  {!catalog.length&&<p className="small muted">{t('등록된 노드 목록을 기다리는 중입니다.')}</p>}
  {choice&&<Modal title={t('노드 추가')} onClose={()=>setChoice(null)}><div className="node-format-options">
   {choice.variants.map(variant=><button type="button" key={variant.key} disabled={busy||archived||!!problem(variant)} title={t(problem(variant))||undefined} onClick={()=>addVariant(variant)}>
    <NodeIcon type={variant.type}/><span>{t(variant.label)}</span>
   </button>)}
  </div></Modal>}
 </aside>;
}
