import {useEffect,useRef,useState} from 'react';
import {ArrowUp,ArrowDown,Copy,Route,Trash2} from 'lucide-react';
import Field from './Field';
import {VlaFields} from './VlaFields';
import {ContactFields,DuringGrasp} from './ContactFields';
import {taskFormats} from '../nodeLibrary';
import {executionLabel} from '../editorPresentation';
import ExecutionModeField from './ExecutionModeField';
import MtcInspector,{NativeStageDetails} from './MtcInspector';
import NodeIcon from './NodeIcon';
import {callTarget,canReparent,capacity,createNode,DEFAULTS,findNode,flatten,LABELS,MTC_HELD_SOURCES,MTC_PRINTERS,MTC_PRINTER_VISION_BACKENDS,MTC_TRANSFER_ARMS,MTC_TRANSFER_ZONES,MTC_TRANSFER_DESTINATIONS} from '../model';
import {createHeldHomeSpec,createHeldPlaceSpec,HELD_PLACE_PROFILE,createFaceTransferSpec,createWeighTransferSpec,WEIGH_TRANSFER_PROFILE,WEIGH_TRANSFER_ROUTE,FACE_GRASP_PROFILE,FACE_TRANSFER_ROUTE,setCompressionAxis,supportsMtcExecution} from '../mtcSpec';
import {useLocale} from '../i18n';

function RegraspNumber({label,value,onChange,hint}) {
 const [draft,setDraft]=useState(null);
 return <Field label={label} hint={hint}>
  <input type="number" step="any" value={draft??value} onChange={event=>{
   setDraft(event.target.value);
   if(Number.isFinite(event.target.valueAsNumber))onChange(event.target.valueAsNumber);
  }} onBlur={()=>setDraft(null)}/>
 </Field>;
}

function CompressionFields({node,onEdit}) {
 const {t}=useLocale();
 const {mtc,arm}=node.params;
 const table=mtc.table_regrasp;
 const setSpec=spec=>onEdit({type:'setMtc',id:node.id,spec});
 const update=patch=>setSpec({...mtc,table_regrasp:{...table,...patch}});
 return <>
  <Field label={t('Compression axis')} hint={table?t('All branches use the same table point in world coordinates. No second scan.'):undefined}>
   <select value={table?.axis??'z'} onChange={event=>setSpec(setCompressionAxis(mtc,arm,event.target.value,t))}>
    <option value="z">{t('Z · Direct to UTM')}</option>
    <option value="x">{t('X · Table regrasp')}</option>
    <option value="y">{t('Y · Table regrasp')}</option>
   </select>
  </Field>
  {table&&<>
   {['Table X (mm)','Table Y (mm)'].map((label,i)=>
    <RegraspNumber key={label} label={t(label)} value={Number((table.point_xy_m[i]*1000).toPrecision(12))} onChange={value=>{
     const point_xy_m=[...table.point_xy_m];
     point_xy_m[i]=value/1000;
     update({point_xy_m});
    }}/>)}
   <RegraspNumber label={t('Print yaw (°)')} hint={t('Specimen rotation relative to the printer bed.')} value={table.print_yaw_deg} onChange={print_yaw_deg=>update({print_yaw_deg})}/>
  </>}
 </>;
}

export default function Inspector({task,tasks=[],node,mtcStage,mtcEditor,catalog=[],states,trajectories={trajectories:[],available:false,message:''},errors,onEdit,onSelect,onOpenMtc,busy}) {
 const {t,message,displayLabel}=useLocale();
 const pane=useRef(null);
 useEffect(()=>{
  if(mtcEditor&&pane.current)pane.current.scrollTop=0;
 },[mtcEditor?.transferId,mtcEditor?.selectedId]);
 if(!node)return <aside className="inspector" aria-label={t('노드 속성')}><h2>{t('작업 정보')}</h2><fieldset disabled={busy}><Field label={t('작업 이름')}><input value={displayLabel(task.name)} onChange={e=>onEdit({type:'meta',values:{name:e.target.value}})}/></Field><Field label={t('설명')}><textarea rows={3} value={displayLabel(task.description)} onChange={e=>onEdit({type:'meta',values:{description:e.target.value}})}/></Field><p className="muted">{t('시작 노드가 없는 초안입니다.')}</p></fieldset></aside>;
 const entry=findNode(task,node.id); const p=node.params;
 const called=node.type==='CallTask'?callTarget(node,tasks):null;
 const transferEditor=mtcEditor?.transferId===node.id?mtcEditor:null;
 const faceProfile=p.mtc?.grasp_profile===FACE_GRASP_PROFILE;
 const weighProfile=p.mtc?.grasp_profile===WEIGH_TRANSFER_PROFILE;
 const bedProfile=p.mtc?.grasp_profile===HELD_PLACE_PROFILE;
 const loadBedTemplate=()=>{
  const spec=createHeldPlaceSpec(),arm=p.arm==='left'?'left':'right';
  if(onEdit({type:'setMtc',id:node.id,spec,params:{source:'held',destination:'printer_'+arm,arm}}))transferEditor?.select(spec.branches[0].id);
 };
 const loadWeighTemplate=()=>{
  const spec=createWeighTransferSpec(t);
  if(onEdit({type:'setMtc',id:node.id,spec,params:{...WEIGH_TRANSFER_ROUTE,arm:p.arm==='left'?'left':'right',vision_backend:undefined}}))transferEditor?.select(spec.branches[0].id);
 };
 const loadFaceTemplate=()=>{
  const spec=createFaceTransferSpec(t);
  if(onEdit({type:'setMtc',id:node.id,spec,params:{...FACE_TRANSFER_ROUTE,arm:'auto'}}))transferEditor?.select(spec.branches[0].id);
 };
 const loadHeldTemplate=()=>{
  const spec=createHeldHomeSpec(t);
  const source=Object.hasOwn(MTC_HELD_SOURCES,p.source)?p.source:'printer_right';
  const arm=p.arm==='auto'?(source==='utm_platen'?'left':'right'):p.arm;
  if(onEdit({type:'setMtc',id:node.id,spec,params:{source,destination:'held_home',arm,vision_backend:'graspnet'}}))transferEditor?.select(spec.branches[0].id);
 };
 const types=taskFormats(catalog.length?catalog:Object.keys(LABELS).map(type=>({type})));
 const platenPick=p.source==='utm_platen'&&p.destination==='held_home';
 const update=params=>{
  if(bedProfile&&params.arm)params={...params,destination:'printer_'+params.arm};
  if(node.type==='MtcTransfer'&&(params.source||params.destination)&&
     (params.source??p.source)==='utm_platen'&&(params.destination??p.destination)==='held_home'){
   params={...params,vision_backend:'graspnet',arm:p.arm==='auto'?'left':p.arm};
  }
  return onEdit({type:'update',id:node.id,params});
 };
 const number=(key,min,max,step=1)=><input type="number" value={p[key]??''} min={min} max={max} step={step} onChange={e=>update({[key]:e.target.value===''?'':Number(e.target.value)})}/>;
 const options=(key,items,fallback='',invalid)=><select value={p[key]??fallback} aria-invalid={invalid} disabled={(faceProfile||weighProfile||bedProfile)&&Object.hasOwn(FACE_TRANSFER_ROUTE,key)} onChange={e=>update({[key]:e.target.value})}>{items.map(([value,label,disabled])=><option key={value} value={value} disabled={disabled}>{t(label)}</option>)}</select>;
 const savedState=(key,label,empty='자세를 선택하세요')=><Field label={t(label)} hint={!states?.available?message(states?.message??''):states.states.length===0?t('저장된 자세가 없습니다.'):undefined}><select value={p[key]??''} onChange={e=>update({[key]:e.target.value})}><option value="">{t(empty)}</option>{p[key]&&!states?.states.includes(p[key])&&<option value={p[key]}>{p[key]} ({t('현재 목록에 없음')})</option>}{states?.states.map(state=><option key={state} value={state}>{state}</option>)}</select></Field>;
 const recording=trajectories.trajectories.find(item=>item.id===p.trajectory);
 const replayError=node.type!=='ReplayTrajectory'?'':!p.trajectory?'기록을 선택하세요.':trajectories.available&&!recording?'선택한 기록을 사용할 수 없습니다.':typeof p.speed!=='number'||!Number.isFinite(p.speed)||p.speed<0.1||p.speed>1?'재생 속도는 0.1~1.0 사이여야 합니다.':'';
 const tableTransfer=p.source==='table'||p.destination==='table'||p.destination==='held_home';
 const sameTransferZone=p.source===p.destination;
 const incompatibleTransfer=node.type==='MtcTransfer'&&!supportsMtcExecution(p.mtc);
 const transferRunHint=faceProfile?'실제 UTM 이송에는 검증된 단계 순서와 솔버가 필요합니다.':'실제 이송에는 기본 단계 순서가 필요합니다.';
 const inlineStep=transferEditor?.inline&&transferEditor.inside&&transferEditor.graph.nodes.find(s=>s.id===transferEditor.selectedId);
 if(inlineStep)return <aside ref={pane} className="inspector" aria-label={t('노드 속성')}>
  <div className="inspector-title"><NodeIcon type={inlineStep.type}/><h2><strong>{inlineStep.type}</strong></h2></div>
  <div className="node-type"><code>{node.id}</code><span>{inlineStep.id}</span></div>
  <MtcInspector key={inlineStep.id} editor={transferEditor} node={node} stageReport={mtcStage} onEdit={onEdit} busy={busy}/>
  <button className="mtc-open-editor" type="button" onClick={transferEditor.onShowOwner}><Route size={15}/>Path settings</button>
 </aside>;
 return <aside ref={pane} className="inspector" aria-label={t('노드 속성')}>
  {node.type==='MtcTransfer'&&<>
   {faceProfile&&<p>{t('시편 면 파지 · 작업대 → UTM 압반')}</p>}
   <details className="mtc-transfer-template"><summary>{t('Replace stages from preset')}</summary>
    <div className="mtc-actions">
     <button type="button" disabled={busy} onClick={loadFaceTemplate}>{t('성공한 UTM 이송 불러오기')}</button>
     <button type="button" disabled={busy} onClick={loadHeldTemplate}>{t('파지 후 홈 복귀 불러오기')}</button>
     <button type="button" disabled={busy} onClick={loadBedTemplate}>Place on printer bed</button>
     <button type="button" disabled={busy} onClick={loadWeighTemplate}>{t('계량 후 UTM 이송 불러오기')}</button>
     {faceProfile&&!transferEditor&&<button type="button" disabled={busy} onClick={()=>onEdit({type:'setMtc',id:node.id,spec:null})}>{t('기본 단계로 되돌리기')}</button>}
    </div>
   </details>
   {transferEditor
    ?<MtcInspector editor={transferEditor} node={node} stageReport={mtcStage} onEdit={onEdit} busy={busy}/>
    :mtcStage&&<NativeStageDetails stage={mtcStage}/>}
  </>}
  {node.type==='MtcPrinterPick'&&mtcStage&&<NativeStageDetails stage={mtcStage}/>}
  <div className="inspector-title"><NodeIcon type={node.type}/><h2><strong>{t(LABELS[node.type]||node.type)}</strong></h2></div>
  {['MtcTask','MtcTransfer'].includes(node.type)&&onOpenMtc&&<button className="mtc-open-editor" type="button" onClick={()=>onOpenMtc(node.id)}><Route size={15}/>{t('MTC 단계 편집')}</button>}
  <fieldset disabled={busy}>
   <Field label={t('이름')}><input value={displayLabel(node.label)} onChange={e=>onEdit({type:'update',id:node.id,label:e.target.value})}/></Field>
   <Field label={t('노드 유형')} hint={node.children.length?t('하위 노드는 유지됩니다. 자식 수가 맞지 않는 유형은 부모로 감싸기를 사용하세요.'):undefined}><select value={node.type} onChange={e=>onEdit({type:'changeType',id:node.id,nodeType:e.target.value,defaults:types.find(item=>item.type===e.target.value)?.defaults})}>{!types.some(item=>item.type===node.type)&&<option value={node.type}>{t(LABELS[node.type]||node.type)}</option>}{types.map(item=><option key={item.type} value={item.type} disabled={node.children.length>capacity(item)}>{t(LABELS[item.type])}</option>)}</select></Field>
   <div className="node-type"><code>{node.type}</code><span>{node.id}</span></div>
   {node.type==='VLA'&&<VlaFields key={node.id} params={p} update={update}/>}
   {['MoveUntilContact','ForceControlledMove'].includes(node.type)&&<ContactFields p={p} update={update} options={options}/>}
   {node.type==='CallTask'&&<div className="call-task-picker">
    <Field label={t('Saved task')} hint={t('Uses the latest saved revision when the run starts.')}>
     <select value={p.task_id} onChange={e=>update({task_id:e.target.value})} aria-invalid={!!p.task_id&&(!called||!!called.call_error)}>
      <option value="">{t('Choose a saved task')}</option>
      {p.task_id&&!called&&<option value={p.task_id} disabled>{p.task_id} · {t('Unavailable')}</option>}
      {tasks.filter(item=>!item.archived_at&&item.id!==task.id).map(item=>
       <option key={item.id} value={item.id} disabled={!!item.call_error||Object.hasOwn(item.calls??{},task.id)}>
        {displayLabel(item.name)} · r{item.revision}{Object.hasOwn(item.calls??{},task.id)?' · Circular call':item.call_error?' · Unavailable':''}
       </option>)}
     </select>
    </Field>
    {called&&!called.call_error&&<div className="call-task-details">
     <strong>{displayLabel(called.name)}</strong>
     <span>{called.id} · r{called.revision}</span>
     <span>{t(executionLabel(node,tasks))}</span>
    </div>}
    {p.task_id&&(!called||called.call_error)&&<p role="alert">{called?.call_error||t('Choose an active saved task.')}</p>}
   </div>}
   {node.type==='MtcTask'&&<ExecutionModeField value={p.operation} onChange={operation=>update({operation})}/>}
   {node.type==='MoveTo'&&<>
    <Field label={t('팔')}>{options('group',[['left_arm','왼팔'],['right_arm','오른팔'],['both_arms','양팔',p.payload==='specimen']])}</Field>
    {savedState('state','저장 자세')}
    <Field label={t('이동 전 확인')}>{options('payload',[['any','장착 조건 없음'],['specimen','선택한 팔의 시편 장착 확인',p.group==='both_arms'||p.gripper_mode==='saved']],'any')}</Field>
    <Field label={t('그리퍼 동작')}>{options('gripper_mode',[['preserve','현재 그리퍼 상태 유지'],['saved','저장된 그리퍼값 적용',p.payload==='specimen']],'preserve')}</Field>
   </>}
   {node.type==='GraspModel'&&<Field label={t('모델 동작')} hint={t('실행 중인 파지 탐색 워커가 선택한 인식 모델에 적용합니다.')}>{options('operation',[['load','모델 로드'],['unload','모델 해제']])}</Field>}
   {(node.type==='GraspDetect'||node.type==='GraspCandidate')&&
    <Field label={t('팔')} hint={node.type==='GraspDetect'?t('현재 손목 자세에서 새 영상을 촬영하고 파지 후보를 검출합니다.'):undefined}>{options('group',[['left_arm','왼팔'],['right_arm','오른팔']])}</Field>}
   {node.type==='GraspCandidate'&&<>
    <ExecutionModeField value={p.mode} executeValue="execute" onChange={mode=>update({mode})} hint={t('선택한 팔의 검출 후보로 접근 준비 자세와 파지 자세를 차례로 계획합니다. 그리퍼는 현재 상태를 유지합니다.')}/>
    <Field label={t('MTC 후보 연결')} hint={t({selected:'선택 후보 하나의 경로를 계획합니다.',fallbacks:'후보를 순서대로 최대 5개까지 시도하고 첫 성공 경로를 사용합니다.',alternatives:'최대 5개 후보에서 성공한 경로의 비용을 비교해 하나를 선택합니다.'}[p.strategy||'selected'])}>{options('strategy',[['selected','선택 후보 · SerialContainer'],['fallbacks','순서대로 시도 · Fallbacks'],['alternatives','경로 비용 비교 · Alternatives']],'selected')}</Field>
    <p className="recording-details">{t('후보별 단계')} · {t('현재 자세 → 접근 준비 → 파지 자세')}</p>
   </>}
   {node.type==='MtcMerge'&&<>
    {savedState('left_state','왼팔 목표 자세')}
    {savedState('right_state','오른팔 목표 자세')}
    <p className="recording-details">{t('Merger가 좌우 팔의 경로를 하나로 병합하고 충돌을 검사합니다. 이 노드는 경로만 계획합니다.')}</p>
   </>}
   {node.type==='MtcTransfer'&&<>
    <Field label={t('출발 위치')}>{options('source',Object.entries(weighProfile||bedProfile?{held:'현재 팔에 장착된 시편'}:p.destination==='held_home'?MTC_HELD_SOURCES:MTC_TRANSFER_ZONES))}</Field>
    {p.destination==='held_home'&&<Field label={t('인식 백엔드')}>{options('vision_backend',Object.entries(MTC_PRINTER_VISION_BACKENDS).filter(([key])=>!platenPick||key==='graspnet'),'graspnet')}</Field>}
    {p.mtc?.grasp_profile==='held_home'&&p.destination==='held_home'&&Object.hasOwn(MTC_PRINTERS,p.source)&&<DuringGrasp p={p} update={update} tasks={tasks}/>}
    {platenPick&&savedState('through_home_to','HOME 경유 후 도착 자세','HOME에서 정지')}
    <Field label={t('도착 위치')} hint={sameTransferZone?t('출발 위치와 도착 위치를 다르게 선택하세요.'):undefined}>
     {options('destination',Object.entries(MTC_TRANSFER_DESTINATIONS),'',sameTransferZone)}
    </Field>
    <Field label={t('팔')} hint={!tableTransfer?t('자동 배정은 작업대가 포함된 경로에서만 사용할 수 있습니다.'):undefined}>
     {options('arm',Object.entries(MTC_TRANSFER_ARMS).map(([value,label])=>[value,label,value==='auto'&&(!tableTransfer||platenPick)]),'',p.arm==='auto'&&(!tableTransfer||platenPick))}
    </Field>
    {bedProfile&&<RegraspNumber label="Bed spread radius (mm)" value={p.mtc.placement_radius_mm??30}
     hint="From the registered bed center. Set to 0 for the center."
     onChange={radius=>radius>=0&&onEdit({type:'setMtc',id:node.id,spec:{...p.mtc,placement_radius_mm:radius}})}/>}
    {weighProfile&&<CompressionFields key={node.id} node={node} onEdit={onEdit}/>}
    <ExecutionModeField value={p.operation} onChange={operation=>update({operation})} runDisabled={incompatibleTransfer}
     hint={incompatibleTransfer&&(!transferEditor||p.operation==='plan')?t(transferRunHint):undefined}/>
   </>}
   {node.type==='MtcPrinterPick'&&<>
    <Field label={t('프린터')}>{options('printer',Object.entries(MTC_PRINTERS))}</Field>
    <Field label={t('팔')}>{options('arm',Object.entries(MTC_TRANSFER_ARMS))}</Field>
    <Field label={t('인식 백엔드')}>{options('vision_backend',Object.entries(MTC_PRINTER_VISION_BACKENDS),DEFAULTS.MtcPrinterPick.vision_backend)}</Field>
    <ExecutionModeField value={p.operation} onChange={operation=>update({operation})}/>
    <p className="recording-details">{t('손목 D405 · 시편을 쥔 채 홈 복귀')}</p>
   </>}
   {['MoveTo','GraspCandidate','MtcMerge'].includes(node.type)&&<>
    <Field label={t('속도 비율')}>{number('velocity',0.01,1,0.01)}</Field><Field label={t('가속도 비율')}>{number('acceleration',0.01,1,0.01)}</Field>
   </>}
   {node.type==='ReplayTrajectory'&&<>
    <Field label={t('기록 궤적')} hint={!trajectories.available?message(trajectories.message):!trajectories.trajectories.length?t('저장된 기록이 없습니다.'):undefined}>
     <select value={p.trajectory} onChange={e=>update({trajectory:e.target.value})} aria-invalid={!!p.trajectory&&trajectories.available&&!recording}>
      <option value="">{t('기록을 선택하세요')}</option>{p.trajectory&&!recording&&<option value={p.trajectory}>{p.trajectory} ({t('현재 목록에 없음')})</option>}
      {trajectories.trajectories.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}
     </select>
    </Field>
    {recording&&<p className="recording-details">{t({left:'왼팔',right:'오른팔',both:'양팔'}[recording.arm]||recording.arm)} · {t('{duration}초 · {samples}개 샘플',{duration:Number(recording.duration_s).toFixed(2),samples:recording.samples})}</p>}
    <Field label={t('재생 속도')}>{number('speed',0.1,1,0.1)}</Field>
    {replayError&&<p className="field-error" role="alert">{t(replayError)}</p>}
   </>}
   {node.type==='Gripper'&&<><Field label={t('그리퍼')}>{options('arm',[['left','왼쪽'],['right','오른쪽']])}</Field><Field label={t('동작')}>{options('command',[['open','열기'],['close','닫기']])}</Field></>}
   {node.type==='Wait'&&<Field label={t('대기 시간 (초)')}>{number('seconds',0,3600,0.1)}</Field>}
   {node.type==='Retry'&&<Field label={t('최대 시도 횟수')}>{number('attempts',1,100)}</Field>}
   {node.type==='Repeat'&&<><Field label={t('반복 방식')}>{options('mode',[['count','횟수'],['duration','시간']])}</Field>{p.mode==='count'?<Field label={t('반복 횟수')}>{number('count',1,10000)}</Field>:<Field label={t('반복 시간 (초)')}>{number('duration_s',0.1,86400,0.1)}</Field>}</>}
   {entry.parent&&<><div className="section-divider"/><Field label={t('부모 노드')}><select value={entry.parent.id} onChange={e=>onEdit({type:'reparent',id:node.id,parentId:e.target.value})}><option value={entry.parent.id}>{displayLabel(entry.parent.label)}</option>{flatten(task.root).filter(({node:target})=>canReparent(task,node.id,target.id)).map(({node:target})=><option key={target.id} value={target.id}>{displayLabel(target.label)} · {t(LABELS[target.type])}</option>)}</select></Field>
    <div className="node-actions"><button title={t('앞으로 이동')} aria-label={t('노드 순서 앞으로')} disabled={entry.parent.children[0].id===node.id} onClick={()=>onEdit({type:'move',id:node.id,delta:-1})}><ArrowUp size={15}/></button><button title={t('뒤로 이동')} aria-label={t('노드 순서 뒤로')} disabled={entry.parent.children.at(-1).id===node.id} onClick={()=>onEdit({type:'move',id:node.id,delta:1})}><ArrowDown size={15}/></button><button title={t('하위 트리 복제')} aria-label={t('노드 복제')} disabled={entry.parent.children.length>=capacity(entry.parent)} onClick={()=>onEdit({type:'clone',id:node.id})}><Copy size={15}/></button></div>
   </>}
   <div className="section-divider"/>
   <Field label={t('부모로 감싸기')}><select value="" onChange={e=>{const item=types.find(item=>item.type===e.target.value);if(!item)return;const wrapper=createNode(item.type,item.defaults,t(LABELS[item.type]));if(onEdit({type:'wrap',id:node.id,node:wrapper})!==false)onSelect(wrapper.id);}}><option value="">{t('부모 노드 유형 선택')}</option>{types.filter(item=>capacity(item)>0).map(item=><option key={item.type} value={item.type}>{t(LABELS[item.type])}</option>)}</select></Field>
   <div className="tree-edit-actions">
    {node.children.length===1&&<button onClick={()=>{if(onEdit({type:'unwrap',id:node.id})!==false)onSelect(node.children[0].id);}}>{t('노드만 삭제 · 자식 유지')}</button>}
    <button title={t('하위 트리 삭제 · 실행 취소 가능')} onClick={()=>{if(onEdit({type:'remove',id:node.id})!==false)onSelect(entry.parent?.id??null);}}><Trash2 size={14}/>{t('하위 트리 삭제')}</button>
   </div>
   {capacity(node)>0&&<div className="children-order"><h3>{t('하위 동작 순서')} <span>{node.children.length}</span></h3>{node.children.map((child,index)=><div className="child-row" key={child.id}><button className="child-select" onClick={()=>onSelect(child.id)}><span className="order-number">{index+1}</span><NodeIcon type={child.type} size={15}/><span>{displayLabel(child.label)}</span></button><button aria-label={t('{name} 앞으로',{name:displayLabel(child.label)})} disabled={index===0} onClick={()=>onEdit({type:'move',id:child.id,delta:-1})}><ArrowUp size={13}/></button><button aria-label={t('{name} 뒤로',{name:displayLabel(child.label)})} disabled={index===node.children.length-1} onClick={()=>onEdit({type:'move',id:child.id,delta:1})}><ArrowDown size={13}/></button></div>)}</div>}
   {!entry.parent&&<><div className="section-divider"/><h3>{t('작업 정보')}</h3><Field label={t('작업 이름')}><input value={displayLabel(task.name)} onChange={e=>onEdit({type:'meta',values:{name:e.target.value}})}/></Field><Field label={t('설명')}><textarea rows={3} value={displayLabel(task.description)} onChange={e=>onEdit({type:'meta',values:{description:e.target.value}})}/></Field></>}
  </fieldset>
  {errors?.filter(error=>!error.node_id||error.node_id===node.id).map((error,index)=><p key={index} className="field-error">{message(error.message)}</p>)}
 </aside>;
}
