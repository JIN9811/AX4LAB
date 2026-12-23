import {ArrowLeft, Camera, Cpu, Box, AlertTriangle, ExternalLink} from 'lucide-react';
import {useEffect, useState} from 'react';
import {request} from '../api';
import {useLocale} from '../i18n';

const tools = [
 ['vision', 'Cameras', Camera],
 ['grasp-models', 'Grasp models', Cpu],
 ['grasp-stls', 'STL files', Box],
];

export default function VisionNavigation({current}) {
 const {t}=useLocale();
 return <nav className="vision-navigation ax-tabs" aria-label={t('Vision tools')}>
  <a href="#"><ArrowLeft size={16}/> {t('Task editor')}</a>
  {tools.map(([id,label,Icon])=>
   <a key={id} href={'#'+id} aria-current={current===id?'page':undefined}>
    <Icon size={16}/>{t(label)}
   </a>)}
 </nav>;
}

// A status read can fail even if the camera is healthy. Never start workers
// or change targets as a side effect of opening this view.
export function VisionHelp({detail,target}) {
 const {locale,t,message}=useLocale();
 const isaac=target==='isaac';
 const managed=!isaac&&globalThis.__REBOT_CONSOLE__?.managedSession;
 const [report,setReport]=useState(null);
 useEffect(()=>{
  if(!managed)return;
  // Read the bridge timestamp once per outage. The owner already polls the camera.
  const controller=new AbortController();
  request('/services',{signal:controller.signal}).then(({services})=>{
   if(!controller.signal.aborted)setReport(services?.vision);
  }).catch(()=>{}); // Keep the camera's own diagnostic if the bridge is offline.
  return ()=>controller.abort();
 },[managed]);
 const lastSeen=Number.isFinite(report?.timestamp)?new Date(report.timestamp*1000):null;
 return <div className="vision-help" role="status">
  <AlertTriangle size={18} aria-hidden="true"/>
  <div>
   <strong>{t('Vision status unavailable')}</strong>
   {detail&&<p>{message(detail)}</p>}
   {managed&&lastSeen&&<p>{t('Last worker report')} <time dateTime={lastSeen.toISOString()}>{lastSeen.toLocaleString(locale==='ko'?'ko-KR':'en-GB',{hour12:false})}</time> · {t('{seconds}초 전',{seconds:Math.max(0,Math.floor((Date.now()-lastSeen.getTime())/1000))})}</p>}
   <p>{t(isaac?'Check the Isaac Sim connection in the task editor.':
    'In Tasks · Vision · Workcell, check Vision workers. If stopped, select Start. Return here to connect the camera or load a model.')} {t('This page refreshes automatically.')}</p>
  </div>
  {managed&&
   <a target="_blank" rel="noopener" href="/lerobot#service-vision">{t('Open services')} <ExternalLink size={14}/></a>}
 </div>;
}
