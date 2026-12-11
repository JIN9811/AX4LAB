import {Panel} from '@xyflow/react';
import {useLocale} from '../i18n';

export default function CanvasStatus({structure,mode,hint,problem,busy}) {
 const {t}=useLocale();
 return <Panel position="bottom-center" className="canvas-status">
  <div role="status" aria-label={t('편집 상태')} aria-live="polite">
   <span>{t(problem||structure)}</span>{mode&&<> · <span>{t(mode)}</span></>}
   {!busy&&hint&&<small>{t(hint)}</small>}
  </div>
 </Panel>;
}
