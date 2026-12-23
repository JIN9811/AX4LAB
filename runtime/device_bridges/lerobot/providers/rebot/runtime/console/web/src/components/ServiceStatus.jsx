import {useEffect,useState} from 'react';
import {api} from '../api';
import {useLocale} from '../i18n';

function visionState(data) {
 if(!data?.available)return ['offline','Unavailable',data?.message];
 const values=Object.values(data.cameras||{});
 const count=values.filter(c=>c.state==='streaming').length;
 if(values.some(c=>['unavailable','error'].includes(c.state)))return ['waiting','Check cameras',data.message];
 if(count)return ['ready',count+'/'+values.length];
 if(values.some(c=>c.state==='connecting'))return ['waiting','Connecting'];
 if(values.length&&values.every(c=>c.state==='disabled'))return ['offline','Disabled'];
 return ['waiting',values.length?'Standby':'No cameras'];
}

export default function ServiceStatus({backend,target}) {
 const {message,t}=useLocale();
 const [vision,setVision]=useState(null);
 useEffect(()=>{
  setVision(null);
  if(!backend.connected)return;
  const controller=new AbortController();
  let timer;
  async function read(){
   if(!document.hidden){
    let next;
    try {next=visionState(await api.cameraStatus(AbortSignal.any([controller.signal,AbortSignal.timeout(4000)])));}
    catch(e){next=['offline','Unavailable',e.message];}
    if(!controller.signal.aborted)setVision(old=>old&&next.every((v,i)=>v===old[i])?old:next);
   }
   if(!controller.signal.aborted)timer=setTimeout(read,5000);
  }
  read();
  return ()=>{controller.abort();clearTimeout(timer);};
 },[target,backend.connected]);
 const [health,label,detail]=vision??['offline',backend.connected?'Checking':'Unknown'];
 const {connected,native_plan_ready:native,plan_ready:transfer}=backend;
 const planner=!connected?'Offline':native&&transfer?'Ready':native?'Native only':transfer?'Transfer only':
  backend.mode==='simulation'?'Simulation':'Not ready';
 const reason=!connected?backend.message:!native?backend.native_plan_message||backend.message:!transfer?backend.plan_message||backend.message:'';
 return <div className="service-status">
  <a href="#vision" data-health={health} title={message(detail||'Open camera controls')}>{t('Vision')} <strong>{health==='ready'?t('{count} live',{count:label}):t(label)}</strong></a>
  <span data-health={connected?(native&&transfer?'ready':'waiting'):'offline'} title={message(reason||planner)}>{t('Planner')} <strong>{t(planner)}</strong></span>
 </div>;
}
