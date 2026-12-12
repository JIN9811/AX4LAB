import {Wifi,WifiOff,RotateCcw} from 'lucide-react';
import {useLocale} from '../i18n';
export default function ExecutionTargets({targets,target,onSelect,onReconnect,busy,reconnecting,activeRun}) {
 const {t,message}=useLocale();
 return <div className="execution-targets" aria-label={t('실행 대상')}>
  {['physical','isaac'].map(id=>{const b=targets[id]?.backend||{};const label=id==='isaac'?'Isaac Sim':'실제 로봇';return <div key={id} className={`execution-target ${target===id?'selected':''}`}>
   <button type="button" data-health={!b.connected?"offline":b.ready?"ready":"waiting"} className={`connection ${b.connected?'connected':''}`} aria-pressed={target===id} aria-label={t(label)} title={message(b.message||'')} onClick={()=>onSelect(id)} disabled={busy||!!activeRun}>
    {b.connected?<Wifi size={15}/>:<WifiOff size={15}/>}<strong>{t(label)}</strong><span>{t(b.connected?(b.ready?'연결됨':'준비 대기'):'연결 끊김')}</span>
   </button>
   <button type="button" className="target-reconnect" aria-label={t(label)+' '+t('재연결')} onClick={()=>onReconnect(id)} disabled={busy||!!targets[id]?.active_run&&!(id==='isaac'&&(!b.connected||targets[id].active_run.status==='UNKNOWN'))}><RotateCcw size={14}/><span>{t(reconnecting===id?'재연결 중…':'재연결')}</span></button>
  </div>;})}
 </div>;
}
