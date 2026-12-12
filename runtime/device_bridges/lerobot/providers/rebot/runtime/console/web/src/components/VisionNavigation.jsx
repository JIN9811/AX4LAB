import {ArrowLeft, Camera, Cpu, Box, AlertTriangle, ExternalLink} from 'lucide-react';
import {useEffect, useState} from 'react';
import {request} from '../api';

const tools = [
 ['vision', 'Cameras', Camera],
 ['grasp-models', 'Grasp models', Cpu],
 ['grasp-stls', 'STL files', Box],
];

export default function VisionNavigation({current}) {
 return <nav className="vision-navigation ax-tabs" aria-label="Vision tools">
  <a href="#"><ArrowLeft size={16}/>Task editor</a>
  {tools.map(([id,label,Icon])=>
   <a key={id} href={'#'+id} aria-current={current===id?'page':undefined}>
    <Icon size={16}/>{label}
   </a>)}
 </nav>;
}

// A status read can fail even if the camera is healthy. Never start workers
// or change targets as a side effect of opening this view.
export function VisionHelp({detail,target}) {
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
   <strong>Vision status unavailable</strong>
   {detail&&<p>{detail}</p>}
   {managed&&lastSeen&&<p>Last worker report <time dateTime={lastSeen.toISOString()}>{lastSeen.toLocaleString('en-GB',{hour12:false})}</time></p>}
   <p>{isaac?'Check the Isaac Sim connection in the task editor.':
    'In Tasks · Vision · Workcell, check Vision workers. If stopped, select Start. Return here to connect the camera or load a model.'} This page refreshes automatically.</p>
  </div>
  {managed&&
   <a target="_blank" rel="noopener" href="/lerobot#manipulation-operations-tab">Open services <ExternalLink size={14}/></a>}
 </div>;
}
