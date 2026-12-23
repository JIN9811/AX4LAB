import VisionNavigation from './VisionNavigation';
import {useCallback,useEffect,useRef,useState} from 'react';
import {Box,Check,FolderOpen,RefreshCw,Trash2,Upload} from 'lucide-react';
import {api} from '../api';
import {useLocale} from '../i18n';
import Modal from './Modal';

const operationText={upload:'STL 업로드 중…',apply:'STL 적용 중…',delete:'STL 삭제 중…'};

import {MTC_TASK_VISION_BACKENDS} from '../mtcTask';

function recognitionScope(task) {
 const methods=new Set();
 function visit(node) {
  if (!node||typeof node!=='object') return;
  const key=node.vision_backend||node.backend;
  if (Object.hasOwn(MTC_TASK_VISION_BACKENDS,key)) methods.add(key);
  Object.values(node).forEach(visit);
 }
 visit(task?.root);
 if (!methods.size) return 'No explicit recognition method in the open task.';
 const labels=[...methods].map(key=>MTC_TASK_VISION_BACKENDS[key]).join(', ');
 return labels+(methods.has('yolo_foundationpose')?' · FoundationPose uses an STL.':' · These methods do not use the library STL.');
}

export default function GraspStls({activeRun,task}) {
 const {locale,t,message}=useLocale();
 const [catalog,setCatalog]=useState(null);
 const [reading,setReading]=useState(true);
 const [readError,setReadError]=useState('');
 const [file,setFile]=useState(null);
 const [units,setUnits]=useState('0.001');
 const [customScale,setCustomScale]=useState('');
 const [operation,setOperation]=useState('');
 const [notice,setNotice]=useState(null);
 const [deleteTarget,setDeleteTarget]=useState(null);
 const fileInput=useRef(null);
 const changing=useRef(false);
 const readVersion=useRef(0);

 const refresh=useCallback(async()=>{
  const version=++readVersion.current;
  setReading(true);
  setReadError('');
  try {
   const data=await api.graspStls();
   if(version===readVersion.current)setCatalog(data);
  } catch(error) {
   if(version===readVersion.current)setReadError(error.message);
  } finally {
   if(version===readVersion.current)setReading(false);
  }
 },[]);
 useEffect(()=>{
  refresh();
  return ()=>{++readVersion.current;};
 },[refresh]);

 const scale=Number(units==='custom'?customScale:units);
 const validScale=Number.isFinite(scale)&&scale>0;
 const invalidFile=file&&!/\.stl$/i.test(file.name);
 const locked=reading||!!operation;
 const perform=async(action,item)=>{
  if(changing.current||locked||readError)return;
  if(action==='upload'&&(!file||invalidFile||!validScale))return;
  if(action!=='upload'&&(!item||item.id===catalog?.active_id))return;
  if(action==='apply'&&activeRun)return;
  changing.current=true;
  setOperation(action);
  setNotice(null);
  setDeleteTarget(null);
  try {
   if(action==='upload'){
    await api.uploadGraspStl(file,scale);
    setNotice({key:'“{name}” 업로드 완료',name:file.name});
    setFile(null);
    if(fileInput.current)fileInput.current.value='';
   } else if(action==='apply'){
    await api.applyGraspStl(item.id);
    setNotice({key:'“{name}” 적용 완료',name:item.name});
   } else {
    await api.deleteGraspStl(item.id);
    setNotice({key:'“{name}” 삭제 완료',name:item.name});
   }
  } catch(error) {
   setNotice({error:error.message});
  } finally {
   await refresh();
   changing.current=false;
   setOperation('');
  }
 };
 const number=new Intl.NumberFormat(locale,{maximumSignificantDigits:6});
 return <main className="grasp-models-page stl-page">
  <VisionNavigation current="grasp-stls"/>
  <section aria-labelledby="stl-page-title">
   <h2 id="stl-page-title">{t('STL 파일 관리')}</h2>
   <p className="muted">{recognitionScope(task)}</p>
   <p className="muted">{t('Apply changes the active library file for subsequent STL-based recognition. It does not edit saved tasks.')}</p>
   <form className="stl-upload" onSubmit={event=>{event.preventDefault();perform('upload');}}>
    <div className="stl-inputs">
     <div className="stl-field"><label htmlFor="stl-file">{t('STL 파일')}</label>
      <div className="stl-picker">
       <FolderOpen size={17} aria-hidden="true"/>
       <span>{file?file.name:t('파일 선택')}</span>
       <input id="stl-file" ref={fileInput} type="file" accept=".stl" disabled={locked} aria-invalid={!!invalidFile}
        onChange={event=>{setFile(event.target.files?.[0]??null);setNotice(null);}}/>
      </div>
     </div>
     <label className="stl-field">{t('STL 좌표 단위')}
      <select value={units} disabled={locked} onChange={event=>setUnits(event.target.value)}>
       <option value="0.001">{t('밀리미터 (mm)')}</option><option value="1">{t('미터 (m)')}</option>
       <option value="custom">{t('직접 입력')}</option>
      </select>
     </label>
     {units==='custom'&&<label className="stl-field">{t('STL 단위당 미터')}
      <input type="number" step="any" min="0" required value={customScale} placeholder="0.0256" disabled={locked}
       aria-invalid={customScale!==''&&!validScale} onChange={event=>setCustomScale(event.target.value)}/>
     </label>}
    </div>
    {invalidFile&&<p className="field-error" role="alert">{t('.stl 확장자의 파일을 선택하세요.')}</p>}
    {units==='custom'&&customScale!==''&&!validScale&&<p className="field-error" role="alert">{t('0보다 큰 축척을 입력하세요.')}</p>}
    <button className="primary" type="submit" disabled={!file||!!invalidFile||!validScale||locked||!!readError}>
     <Upload size={16}/>{t('STL 업로드')}
    </button>
   </form>
  </section>
  <section aria-labelledby="stl-library-title">
   <div className="stl-heading"><h2 id="stl-library-title">{t('STL 라이브러리')}</h2>
    <button type="button" disabled={locked} onClick={refresh}><RefreshCw size={15}/>{t('새로고침')}</button>
   </div>
   {activeRun&&<p className="connector-message">{t('현재 작업이 끝난 후 STL을 적용할 수 있습니다.')}</p>}
   {operation&&<p className="connector-message" role="status">{t(operationText[operation])}</p>}
   {notice&&<p className={notice.error?'field-error':'connector-message'} role={notice.error?'alert':'status'}>
    {notice.error?message(notice.error):t(notice.key,{name:notice.name})}
   </p>}
   {readError&&<p className="field-error" role="alert">{message(readError)}</p>}
   {reading&&!operation&&<p className="muted" role="status">{t('STL 목록을 불러오는 중…')}</p>}
   {catalog&&!readError&&<>
    {catalog.items.length===0?<p className="muted">{t('등록된 STL 파일이 없습니다.')}</p>:<>
     {!catalog.active_id&&<p className="muted">{t('라이브러리에서 적용한 STL이 없습니다.')}</p>}
     <ul className="stl-list">{catalog.items.map(item=>{
      const active=item.id===catalog.active_id;
      return <li key={item.id}>
       <div className="stl-item">
        <Box size={20} aria-hidden="true"/>
        <div className="stl-details"><strong>{item.name}</strong>
         <span>{t('크기 (X × Y × Z)')} <bdi>{item.dimensions_m.map(value=>number.format(value*1000)).join(' × ')} mm</bdi></span>
         <span>{t('STL 단위당 미터')} <bdi>{item.scale_to_m}</bdi></span>
        </div>
       </div>
       <div className="stl-actions">
        {active?<span className="stl-active"><Check size={15}/>{t('사용 중')}</span>:
         <button disabled={locked||!!activeRun} aria-label={t('{name} 적용',{name:item.name})}
          onClick={()=>perform('apply',item)}>{t('적용')}</button>}
        <button disabled={active||locked} aria-label={t('{name} 삭제',{name:item.name})}
         onClick={()=>setDeleteTarget(item)}><Trash2 size={15}/>{t('삭제')}</button>
       </div>
      </li>;
     })}</ul>
    </>}
   </>}
  </section>
  {deleteTarget&&<Modal title={t('STL 파일 삭제')} onClose={()=>setDeleteTarget(null)}>
   <p>{t('“{name}” 파일을 라이브러리에서 영구 삭제할까요?',{name:deleteTarget.name})}</p>
   <footer><button onClick={()=>setDeleteTarget(null)}>{t('취소')}</button>
    <button className="danger-button" onClick={()=>perform('delete',deleteTarget)}>{t('영구 삭제')}</button>
   </footer>
  </Modal>}
 </main>;
}
