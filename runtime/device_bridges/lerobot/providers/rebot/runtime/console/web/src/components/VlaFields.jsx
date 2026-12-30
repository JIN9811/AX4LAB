import {useEffect, useId, useState} from 'react';
import {api} from '../api';
import {VLA_OPERATIONS} from '../model';
import {instructionChoices} from '../skillInstructions';
import {useLocale} from '../i18n';
import Field from './Field';

function RecordedInstructions({choose,disabled=false}){
 const [items,setItems]=useState([]);
 useEffect(()=>{
  const abort=new AbortController();
  api.recordingCatalog(abort.signal).then(status=>{
   if(!abort.signal.aborted)setItems(instructionChoices(status));
  }).catch(()=>{}); // Manual instructions work with the recorder offline.
  return ()=>abort.abort();
 },[]);
 if(!items.length)return null;
 return <select className="vla-instructions" aria-label="Recording instructions" value="" disabled={disabled}
  onChange={e=>choose(e.target.value)}>
  <option value="" disabled>Use recording instruction…</option>
  {items.map(text=><option key={text} value={text}>{text}</option>)}
 </select>;
}

export function VlaFields({params:p,update}){
 const {t}=useLocale();
 const [info,setInfo]=useState(null);
 const list=useId();
 useEffect(()=>{
  const abort=new AbortController();
  let timer;
  async function refresh(){
   try {
    const next=await api.vlaOptions(abort.signal);
    if(!abort.signal.aborted)setInfo(next);
   }catch{
    if(!abort.signal.aborted)setInfo({state:'offline'});
   }
   if(!abort.signal.aborted)timer=setTimeout(refresh,4000);
  }
  refresh();
  return ()=>{abort.abort();clearTimeout(timer);};
 },[]);
 const local=p.target==='local';
 const managed=info?.managed?.includes(p.target);
 const play=p.operation==='play'||p.operation==='load_play';
 const targets=info?.targets??{};
 const active=info?.loaded?.[0]===p.target&&(!p.model||p.model.trim()===info.loaded[1]);
 return <>
  <Field label={t('VLA operation')}><select value={p.operation} onChange={e=>update({operation:e.target.value})}>
   {Object.entries(VLA_OPERATIONS).map(([key,label])=><option key={key} value={key}>{t(label)}</option>)}
  </select></Field>
  <Field label={t('Inference server')}><select value={p.target} onChange={e=>update({target:e.target.value,model:''})}>
   <option value="local">Local</option>
   {!local&&!Object.hasOwn(targets,p.target)&&<option value={p.target}>{p.target}</option>}
   {Object.entries(targets).map(([key,name])=><option key={key} value={key}>{name}</option>)}
  </select></Field>
  {(local||managed||p.model)&&<Field label={t('Model file')}>
   <input list={list} value={p.model} maxLength={1024}
    placeholder={p.operation==='play'||p.operation==='unload'?t('Use loaded model'):managed?t('Server model'):'model.safetensors'}
    title={p.model} onChange={e=>update({model:e.target.value})}/>
  </Field>}
  <datalist id={list}>{info?.models?.map(path=><option key={path} value={path}/>)}</datalist>
  {play&&<>
   <RecordedInstructions choose={task_instruction=>update({task_instruction})}/>
   <Field label={t('Task Instruction')}><textarea rows={3} maxLength={2000} value={p.task_instruction} onChange={e=>update({task_instruction:e.target.value})}/></Field>
   <Field label={t('Duration (s)')} hint={t('0 = until canceled')}>
    <input type="number" min={0} max={86400} step="any" value={p.duration_s} onChange={e=>update({duration_s:e.target.value===''?'':Number(e.target.value)})}/>
   </Field>
  </>}
  {info&&<p className="muted vla-status" role="status">{info.state==='offline'?t('VLA worker offline'):
   [active&&t('Model loaded'),active&&info.gpu,active&&info.loaded[1],!local&&!active&&!p.model&&t('Server model'),play&&!info.robot_configured&&t('No robot configured')].filter(Boolean).join(' · ')}</p>}
 </>;
}

export function LiveInstruction({run}){
 const {t}=useLocale();
 const {play_id,node_id,task_instruction}=run.vla;
 const [draft,setDraft]=useState(null);
 const [busy,setBusy]=useState(false);
 const [response,setResponse]=useState('');
 const text=draft??task_instruction;
 async function apply(event){
  event.preventDefault();
  if(busy||!text.trim())return;
  setBusy(true);
  setResponse('');
  try{
   const ack=await api.instruction(run.id,{node_id,play_id,task_instruction:text.trim()});
   setDraft(ack.task_instruction);
   setResponse(t('Instruction accepted'));
  }catch(error){setResponse(error.message);}
  finally{setBusy(false);}
 }
 return <form className="vla-live" onSubmit={apply}>
  <RecordedInstructions disabled={busy} choose={value=>{setDraft(value);setResponse('');}}/>
  <label>VLA · {t('Live instruction')}
   <input aria-label={t('Live instruction')} maxLength={2000} disabled={busy} value={text}
    onChange={e=>{setDraft(e.target.value);setResponse('');}}/>
  </label>
  <button type="submit" disabled={busy||!text.trim()||text.trim()===task_instruction}>{t('Apply instruction')}</button>
  {response&&<output role="status">{response}</output>}
 </form>;
}
