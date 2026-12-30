import {LABELS} from './model';
import {MTC_TASK_STAGES} from './mtcTask';

// One user-facing concept, with explicit execution formats where their
// semantics differ. Never migrate a saved node when choosing a view.
const concepts={
 sequence:{label:'순서 실행',icon:'Sequence',formats:{'task:Sequence':'작업 순서 · Sequence','stage:SerialContainer':'경로 순서 · SerialContainer'}},
 fallback:{label:'대안 실행',icon:'Fallback',formats:{'task:Fallback':'작업 대안 · Fallback','stage:Fallbacks':'경로 대안 · Fallbacks'}},
 move:{label:'MoveTo',icon:'MoveTo',formats:{'task:MoveTo':'저장 자세 이동 · MoveTo','stage:MoveTo':'경로 목표 이동 · MoveTo'}},
 merge:{label:'Merger',icon:'Merger',formats:{'task:MtcMerge':'저장 자세 양팔 병합 · MtcMerge','stage:Merger':'경로 컨테이너 병합 · Merger'}},
};

// Legacy printer compounds are readable by the old adapter only. Repeated
// providers may advertise the same format; keep the first configured entry.
export function taskFormats(catalog) {
 const seen=new Set();
 return catalog.filter(({type})=>{
  if(!Object.hasOwn(LABELS,type)||type==='MtcPrinterPick'||seen.has(type))return false;
  seen.add(type);
  return true;
 });
}

export function nodeLibrary(catalog=[]) {
 const formats=[...taskFormats(catalog).map(item=>({kind:'task',type:item.type,item,label:LABELS[item.type]})),
  ...Object.entries(MTC_TASK_STAGES).map(([type,{description}])=>({kind:'stage',type,label:type,description})),
  {kind:'stage',type:'ReadMeasurement',label:'ReadMeasurement',description:'센서 값을 읽는 외부 작업 · 계량 이송 어댑터'}];
 const entries=new Map();
 for(const format of formats){
  const key=`${format.kind}:${format.type}`;
  const grouped=Object.entries(concepts).find(([,value])=>Object.hasOwn(value.formats,key));
  const [id,concept]=grouped??[key,{label:format.label,icon:format.type,formats:{}}];
  if(!entries.has(id))entries.set(id,{id,label:concept.label,icon:concept.icon,variants:[]});
  entries.get(id).variants.push({...format,key,label:concept.formats[key]??format.label});
 }
 return [...entries.values()];
}
