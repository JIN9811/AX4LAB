import {createContext,useContext,useEffect,useState} from 'react';
import {Copy,ClipboardPaste,Group,AlignHorizontalJustifyCenter,AlignVerticalJustifyCenter,X} from 'lucide-react';
import {alignPositions} from '../selection';
import {useLocale} from '../i18n';

const Clipboard=createContext(null);
export function SelectionClipboard({children}){
 const buffer=useState(null);
 return <Clipboard.Provider value={buffer}>{children}</Clipboard.Provider>;
}

// Keep the inspector's single active node separate from the edit selection.
// A selection is never part of a saved task or sent to the executor.
export function useSelection({nodes,selected,busy,kind,copy,paste,group,align}){
 const local=useState(null);
 const [clip,setClip]=useContext(Clipboard)??local;
 const [marks,setMarks]=useState(null);
 const [picking,setPicking]=useState(false);
 const [feedback,setFeedback]=useState('');
 const {message}=useLocale();
 const ids=(marks??(selected?[selected]:[])).filter(id=>nodes.some(n=>n.id===id));
 const clear=()=>{setMarks(null);setPicking(false);setFeedback('');};
 const pick=(event,id)=>{
  if(busy||!(picking||event?.shiftKey||event?.metaKey||event?.ctrlKey)){
   clear();
   return false;
  }
  setMarks(ids.includes(id)?ids.filter(key=>key!==id):[...ids,id]);
  setFeedback('');
  return true;
 };
 const act=command=>{
  if(busy)return;
  try {
   if(command==='copy'&&ids.length){
    setClip(copy(ids));
    setFeedback('Copied '+ids.length);
   } else if(command==='paste'&&clip?.kind===kind){
    if(paste(clip,ids.at(-1))!==false)clear();
   } else if(ids.length>1){
    if(command==='group'&&group){if(group(ids)!==false)clear();}
    else if(command==='x'||command==='y'){align(alignPositions(nodes,ids,command));setFeedback('');}
   }
  } catch(e){setFeedback(message(e.message));}
 };
 useEffect(()=>{
  if(busy)return;
  const handler=e=>{
   if(e.defaultPrevented||e.target.closest?.('input,textarea,select,[contenteditable=true],[role=dialog]')||document.querySelector('[role=dialog]'))return;
   if(e.key==='Escape'){clear();return;}
   if((!e.ctrlKey&&!e.metaKey)||e.altKey||e.shiftKey)return;
   const key=e.key.toLowerCase();
   if(key==='c'&&ids.length&&!window.getSelection()?.toString()){e.preventDefault();act('copy');}
   if(key==='v'&&clip?.kind===kind){e.preventDefault();act('paste');}
  };
  window.addEventListener('keydown',handler);
  return ()=>window.removeEventListener('keydown',handler);
 });
 const toggle=()=>{if(picking)clear();else{setPicking(true);setMarks([]);}};
 const active=!busy&&(picking||!!marks);
 const decorate=node=>active?{...node,className:ids.includes(node.id)?'multi-picked':'multi-dim',selected:false}:node;
 return {pick,clear,decorate,active,toggle,ids,act,feedback,canGroup:!!group,canPaste:clip?.kind===kind};
}

export function SelectionBar({selection:s}){
 if(!s.active&&!s.feedback)return null;
 return <div className="selection-bar nodrag nopan" role="group" aria-label="Selection tools">
  <span role="status">{s.feedback||s.ids.length+' selected'}</span>
  <button type="button" disabled={!s.ids.length} title="Copy nodes (Ctrl+C)" aria-label="Copy nodes" onClick={()=>s.act('copy')}><Copy size={16}/></button>
  <button type="button" disabled={!s.canPaste} title="Paste nodes (Ctrl+V)" aria-label="Paste nodes" onClick={()=>s.act('paste')}><ClipboardPaste size={16}/></button>
  <button type="button" disabled={s.ids.length<2} title="Arrange in a row" aria-label="Arrange in a row" onClick={()=>s.act('x')}><AlignVerticalJustifyCenter size={16}/></button>
  <button type="button" disabled={s.ids.length<2} title="Arrange in a column" aria-label="Arrange in a column" onClick={()=>s.act('y')}><AlignHorizontalJustifyCenter size={16}/></button>
  <button type="button" disabled={!s.canGroup||s.ids.length<2} title={s.canGroup?'Group nodes':'Transfer branches have a fixed structure'} aria-label="Group nodes" onClick={()=>s.act('group')}><Group size={16}/></button>
  <button type="button" aria-label="Clear selection" title="Clear selection (Esc)" onClick={s.clear}><X size={16}/></button>
 </div>;
}
