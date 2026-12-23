import {Controls,ControlButton} from '@xyflow/react';
import {Maximize,Network,Plus,Minus,CheckSquare} from 'lucide-react';
import {useLocale} from '../i18n';

export default function CanvasControls({flow,fit,onArrange,disabled=false,selection}) {
 const {t}=useLocale();
 return <Controls aria-label={t('캔버스 보기')} showZoom={false} showInteractive={false} showFitView={false} className="canvas-controls">
  <ControlButton title={t('확대')} aria-label={t('확대')} onClick={()=>flow?.zoomIn({duration:150})}><Plus size={16}/></ControlButton>
  <ControlButton title={t('축소')} aria-label={t('축소')} onClick={()=>flow?.zoomOut({duration:150})}><Minus size={16}/></ControlButton>
  <ControlButton title={t('전체 보기')} aria-label={t('전체 보기')} onClick={fit}><Maximize size={16}/></ControlButton>
  {onArrange&&<ControlButton title={t('순서대로 자동 배치')} aria-label={t('순서대로 자동 배치')} disabled={disabled} onClick={onArrange}><Network size={16}/></ControlButton>}
  {selection&&<ControlButton title={t('Select multiple nodes')+' (Shift + click)'} aria-label={t('Select multiple nodes')} aria-pressed={selection.active} disabled={disabled} onClick={selection.toggle}><CheckSquare size={16}/></ControlButton>}
 </Controls>;
}
