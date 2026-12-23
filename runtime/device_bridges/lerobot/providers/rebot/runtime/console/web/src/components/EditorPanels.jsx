import {useRef, useState} from 'react';
import {useLocale} from '../i18n';

export function usePreference(key, initial) {
 const [value,setValue]=useState(()=>{
  try {
   const saved=JSON.parse(localStorage.getItem(key));
   return Array.isArray(saved)&&saved.every(v=>typeof v==='string')?saved:initial;
  } catch {return initial;}
 });
 return [value, next=>{
  setValue(next);
  try {localStorage.setItem(key,JSON.stringify(next));} catch {/* Settings are optional. */}
 }];
}

function Divider({side,width,onResize,onReset}) {
 const drag=useRef(null);
 const direction=side==='library'?1:-1;
 const {t}=useLocale();
 const name=t(side==='library'?'Node library':'Properties');
 return <div tabIndex={0} role="separator" aria-label={t('{name} width',{name})} aria-orientation="vertical"
   className={'editor-divider '+side+'-divider'} aria-valuemin={210} aria-valuemax={540} aria-valuenow={width}
   title={t('Resize {name} · Double-click to reset',{name})}
   onDoubleClick={onReset}
   onKeyDown={e=>{
    if(e.key==='Home'){e.preventDefault();onReset();}
    if(['ArrowLeft','ArrowRight'].includes(e.key)){
     e.preventDefault();onResize(width+direction*(e.key==='ArrowRight'?1:-1)*(e.shiftKey?40:10));
    }
   }}
   onPointerDown={e=>{
    if(e.button!==0)return;
    e.currentTarget.setPointerCapture(e.pointerId);
    const parent=e.currentTarget.parentElement;
    drag.current={x:e.clientX,scale:parent.offsetWidth/parent.getBoundingClientRect().width,width};
   }}
   onPointerMove={e=>{
    if(drag.current&&e.currentTarget.hasPointerCapture(e.pointerId)){
     onResize(drag.current.width+direction*(e.clientX-drag.current.x)*drag.current.scale,false);
    }
   }}
   onLostPointerCapture={()=>{drag.current=null;onResize(null);}}/>;
}

const limit=n=>Math.max(210, Math.min(540, Math.round(n)));
const key='ax4lab.mtc.panels.v1';
export default function EditorPanels({children,panel}) {
 const [widths,setWidths]=useState(()=>{
  try {
   const saved=JSON.parse(localStorage.getItem(key));
   if(['library','inspector'].every(k=>Number.isFinite(saved?.[k])))return {library:limit(saved.library),inspector:limit(saved.inspector)};
  } catch {/* Fall back to desktop widths. */}
  return {library:280,inspector:360};
 });
 const latest=useRef(widths);
 const divider=(side,reset)=>{
  function resize(width,save=true){
   if(width!=null){
    latest.current={...latest.current,[side]:limit(width)};
    setWidths(latest.current);
   }
   if(!save)return;
   try {localStorage.setItem(key,JSON.stringify(latest.current));}catch {/* In-memory only. */}
  }
  return <Divider side={side} width={widths[side]} onResize={resize} onReset={()=>resize(reset)}/>;
 };
 return <main className={'editor-area mobile-'+panel}
   style={{'--left-pane':widths.library+'px','--right-pane':widths.inspector+'px'}}>
  {children}
  {divider('library',280)}
  {divider('inspector',360)}
 </main>;
}
