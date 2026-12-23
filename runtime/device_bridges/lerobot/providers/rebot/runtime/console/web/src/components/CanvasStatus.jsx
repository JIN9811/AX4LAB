import {Panel} from '@xyflow/react';
import {useLocale} from '../i18n';

export default function CanvasStatus({structure,mode,hint,problem,busy,inline=false,connecting=false}) {
 const {t}=useLocale();
 const content=
  <div role="status" aria-label={t('편집 상태')} aria-live="polite">
   <span>{t(problem||structure)}</span>{mode&&<> · <span>{t(mode)}</span></>}
   {!busy&&(!inline||connecting)&&hint&&<small>{t(hint)}</small>}
  </div>;
 return inline?<footer className="graph-status">{content}</footer>
  :<Panel position="bottom-center" className="canvas-status">{content}</Panel>;
}
