import {useEffect,useRef} from 'react';
import {useLocale} from '../i18n';
import {X} from 'lucide-react';
export default function Modal({title,children,onClose}) {
 const {t}=useLocale();const ref=useRef(null);
 useEffect(()=>{const before=document.activeElement;const first=ref.current.querySelector('input,textarea,select,button');first?.focus();return ()=>before?.focus();},[]);
 return <div className="modal-backdrop" onClick={event=>{if(event.target===event.currentTarget)onClose();}}><section className="modal" role="dialog" aria-modal="true" aria-label={title} ref={ref} onKeyDown={event=>{
  if(event.key==='Escape')onClose();
  if(event.key==='Tab'){const focusable=[...ref.current.querySelectorAll('button:not(:disabled),input:not(:disabled),textarea,select,a[href]')];if(event.shiftKey&&document.activeElement===focusable[0]){event.preventDefault();focusable.at(-1)?.focus();}else if(!event.shiftKey&&document.activeElement===focusable.at(-1)){event.preventDefault();focusable[0]?.focus();}}
 }}><header><h2>{title}</h2><button className="icon-button" onClick={onClose} aria-label={t('닫기')}><X size={19}/></button></header>{children}</section></div>;
}
