import Field from './Field';
import {useLocale} from '../i18n';

export default function ExecutionModeField({value='plan',onChange,executeValue='run',runDisabled=false,hint}) {
 const {t}=useLocale();
 return <Field label={t('동작 방식')} hint={hint}>
  <select value={value} aria-invalid={runDisabled&&value===executeValue} onChange={event=>onChange(event.target.value)}>
   <option value="plan">{t('경로 계획만')}</option>
   <option value={executeValue} disabled={runDisabled}>{t('계획 후 실행')}</option>
  </select>
 </Field>;
}
