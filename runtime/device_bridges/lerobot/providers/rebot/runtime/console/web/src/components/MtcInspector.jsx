import {useState} from 'react';
import {ArrowDown,ArrowLeft,ArrowUp,Copy,Plus,Pencil,RotateCcw,Trash2} from 'lucide-react';
import {uid} from '../model';
import {createHeldHomeSpec,createHeldPlaceSpec,HELD_PLACE_PROFILE,createWeighTransferSpec,WEIGH_WAYPOINTS,waypointFields,WEIGH_TRANSFER_PROFILE,isMtcDraft,mtcTargets,mtcActions,MTC_OPERATIONS,MTC_MAX_BRANCHES,mtcStageLimit,MTC_SOLVERS,MTC_STRATEGIES,supportsMtcExecution,targetSolvers} from '../mtcSpec';
import {useLocale} from '../i18n';
import Field from './Field';
import {AddIncoming} from './MtcTaskInspector';
import {transferCanConnect} from '../transferEditor';
import {FolderOpen} from 'lucide-react';

export function NativeStageDetails({stage,showSolver=true}) {
 const {locale,t,displayLabel}=useLocale();
 const number=new Intl.NumberFormat(locale,{maximumFractionDigits:4});
 const facts=[
  ['노드 유형',stage.type],['솔버',showSolver?stage.solver:null],['MTC 단계 ID',stage.native_id],
  ['경로점',stage.waypoints],['지속 시간',stage.duration_s==null?null:t('{seconds}초',{seconds:number.format(stage.duration_s)})],
  ['계획 비용',stage.cost==null?null:number.format(stage.cost)],
 ];
 return <section className="native-stage-details" aria-label={t('MTC 단계 속성')}>
  <h3>{displayLabel(stage.name)}</h3>
  <dl>{facts.filter(([,value])=>value!=null).map(([label,value])=><div key={label}><dt>{t(label)}</dt><dd>{value}</dd></div>)}</dl>
 </section>;
}

function NameInput({label,item,onRename}) {
 const {displayLabel}=useLocale();
 const [blank,setBlank]=useState(null);
 return <Field label={label}>
  <input value={blank??displayLabel(item.name)} maxLength={160} onChange={event=>{
   const name=event.target.value;
   setBlank(name.trim()?null:name);
   if(name.trim())onRename(name);
  }} onBlur={()=>{
   setBlank(null);
   const name=item.name.trim();
   if(name!==item.name)onRename(name);
  }} onKeyDown={event=>{if(event.key==='Enter'&&!event.nativeEvent.isComposing)event.currentTarget.blur();}}/>
 </Field>;
}

function StepList({label,items,select}) {
 const {displayLabel}=useLocale();
 return <ol className="mtc-step-list" aria-label={label}>
  {items.map((item,index)=><li key={item.id}>
   <button type="button" onClick={()=>select(item.id)}><span aria-hidden="true">{index+1}</span><strong title={displayLabel(item.name)}>{displayLabel(item.name)}</strong></button>
  </li>)}
 </ol>;
}

function OrderActions({before,after,index,count,move}) {
 return <>
  <button type="button" title={before} aria-label={before} disabled={index<=0} onClick={()=>move(-1)}><ArrowUp size={15}/></button>
  <button type="button" title={after} aria-label={after} disabled={index>=count-1} onClick={()=>move(1)}><ArrowDown size={15}/></button>
 </>;
}

export default function MtcInspector({editor,node,busy,stageReport,onEdit}) {
 const {t,displayLabel}=useLocale();
 const [stagePreset,setStagePreset]=useState('');
 const {defaultMtc,selectedId,select,compact}=editor;
 const spec=node.params.mtc??defaultMtc;
 if(!isMtcDraft(spec))return stageReport?<NativeStageDetails stage={stageReport}/>:null;

 const {branches,grasp_profile:profile}=spec;
 const targets=mtcTargets(profile,spec.table_regrasp),actions=mtcActions(profile,spec.table_regrasp),operations=profile===WEIGH_TRANSFER_PROFILE?MTC_OPERATIONS:{};
 const firstTarget=Object.keys(targets)[0],firstAction=Object.keys(actions)[0],maxStages=mtcStageLimit(profile,spec.table_regrasp);
 const branchIndex=branches.findIndex(branch=>branch.id===selectedId||branch.stages.some(stage=>stage.id===selectedId));
 const branch=branches[branchIndex];
 const index=branch?.stages.findIndex(stage=>stage.id===selectedId)??-1;
 const step=branch?.stages[index];
 const needsPlan=!supportsMtcExecution(spec)&&node.params.operation==='run';
 const incomplete=!branches.length?'저장하려면 브랜치를 하나 이상 추가하세요.':branches.some(item=>!item.stages.length)?'저장하려면 각 브랜치에 단계를 하나 이상 추가하세요.':null;
 const edit=(mutate,nextId)=>{
  const next=structuredClone(spec);
  mutate(next);
  if(onEdit({type:'setMtc',id:node.id,spec:next})&&nextId!==undefined)select(nextId,next);
 };
 const editBranch=(mutate,nextId)=>edit(next=>mutate(next.branches[branchIndex]),nextId);
 const patchStep=fields=>editBranch(draft=>Object.assign(draft.stages[index],fields));
 const replaceStep=fields=>editBranch(draft=>{draft.stages[index]={id:step.id,name:step.name,...fields};});
 const addStep=()=>{
  const scene=Object.hasOwn(actions,stagePreset);
  const operation=Object.hasOwn(operations,stagePreset);
  const name=t((operation?operations:scene?actions:targets)[stagePreset]);
  const fields=operation?{operation:stagePreset,timeout_s:12}:scene?{action:stagePreset}:{target:stagePreset,solver:targetSolvers(stagePreset,profile)[0],...waypointFields(stagePreset)};
  const stage={id:uid('stage'),name,...fields};
  editBranch(draft=>draft.stages.splice(step?index+1:draft.stages.length,0,stage),stage.id);
  setStagePreset('');
 };
 const addBranch=()=>{
  const newBranch={id:uid('branch'),name:t('새 브랜치'),stages:[]};
  edit(next=>next.branches.push(newBranch),newBranch.id);
 };
 const copyBranch=()=>{
  const copy={id:uid('branch'),name:`${displayLabel(branch.name).slice(0,120)} ${t('복제본')}`,
   stages:branch.stages.map(stage=>({...stage,id:uid('stage')}))};
  edit(next=>next.branches.splice(branchIndex+1,0,copy),copy.id);
 };
 const moveBranch=delta=>edit(next=>{
  next.branches.splice(branchIndex,1);
  next.branches.splice(branchIndex+delta,0,branch);
 },branch.id);
 const moveStep=delta=>editBranch(draft=>{
  draft.stages.splice(index,1);
  draft.stages.splice(index+delta,0,step);
 },step.id);
 const moveStepToBranch=destination=>edit(next=>{
  next.branches[branchIndex].stages.splice(index,1);
  next.branches.find(item=>item.id===destination).stages.push(step);
 },step.id);
 const separateStep=()=>edit(next=>{
  next.branches[branchIndex].stages.splice(index,1);
  next.branches.splice(branchIndex+1,0,{id:uid('branch'),name:step.name,stages:[step]});
 },step.id);
 const reset=()=>{
  if(onEdit({type:'setMtc',id:node.id,spec:profile===HELD_PLACE_PROFILE?createHeldPlaceSpec(spec.placement_radius_mm):profile===WEIGH_TRANSFER_PROFILE?createWeighTransferSpec(t):profile==='held_home'?createHeldHomeSpec(t):null}))select(null);
 };
 const optionEntries=entries=>Object.entries(entries).map(([value,label])=><option key={value} value={value}>{t(label)}</option>);
 const stageLimit=branch?.stages.length>=maxStages;
 const hasStagePreset=Object.hasOwn(targets,stagePreset)||Object.hasOwn(actions,stagePreset)||Object.hasOwn(operations,stagePreset);
 const addStageActions=<div className="mtc-actions mtc-stage-add">
  <select aria-label={t('추가할 단계')} value={hasStagePreset?stagePreset:''} disabled={stageLimit} onChange={event=>setStagePreset(event.target.value)}>
   <option value="" disabled>{t('추가할 단계')}</option>
   <optgroup label="MoveTo">{optionEntries(targets)}</optgroup>
   <optgroup label="ModifyPlanningScene">{optionEntries(actions)}</optgroup>
   {Object.keys(operations).length>0&&<optgroup label="ReadMeasurement">{optionEntries(operations)}</optgroup>}
  </select>
  <button type="button" disabled={!hasStagePreset||stageLimit} onClick={addStep}><Plus size={14}/>{t('단계 추가')}</button>
 </div>;

 return <section className="mtc-editor" aria-label={t('MTC 단계 편집')}>
  {!compact&&<header className="mtc-editor-heading"><Pencil size={16}/><h2>{t('MTC 단계 편집')}</h2></header>}
  {branch&&!compact&&<nav className="mtc-breadcrumb" aria-label={t('MTC 편집 탐색')}>
   <button type="button" onClick={()=>select(null)}><ArrowLeft size={13}/>{t('브랜치 목록')}</button>
   {step&&<button type="button" title={displayLabel(branch.name)} onClick={()=>select(branch.id)}>{displayLabel(branch.name)}</button>}
  </nav>}
  {needsPlan&&<div className="mtc-plan-notice"><p role="alert">{t(profile?'실제 UTM 이송에는 검증된 단계 순서와 솔버가 필요합니다.':'실제 이송에는 기본 단계 순서가 필요합니다.')}</p>
   <button type="button" disabled={busy} onClick={()=>onEdit({type:'update',id:node.id,params:{operation:'plan'}})}>{t('경로 계획만으로 변경')}</button>
  </div>}
  {incomplete&&<p className="mtc-plan-notice" role="status">{t(incomplete)}</p>}
  {!branch&&<>
   {stageReport&&<NativeStageDetails stage={stageReport}/>}
   <fieldset disabled={busy}>
    <Field label={t('브랜치 전략')}><select value={spec.strategy} onChange={event=>edit(next=>{next.strategy=event.target.value;})}>{optionEntries(MTC_STRATEGIES)}</select></Field>
    <div className="mtc-actions">
     {!compact&&<button type="button" onClick={addBranch} disabled={branches.length>=MTC_MAX_BRANCHES}><Plus size={14}/>{t('브랜치 추가')}</button>}
     {node.params.mtc&&(defaultMtc||profile)&&<button type="button" onClick={reset}><RotateCcw size={14}/>{t('기본 단계로 되돌리기')}</button>}
    </div>
   </fieldset>
   {!compact&&<StepList label={t('브랜치 목록')} items={branches} select={select}/>}
  </>}
  {branch&&!step&&<>
   <fieldset disabled={busy}>
    {compact&&!editor.inside&&<button type="button" onClick={()=>editor.onOpenChildren(branch.id)}><FolderOpen size={14}/>{t('하위 단계 열기')}</button>}
    <NameInput key={branch.id} label={t('브랜치 이름')} item={branch} onRename={name=>editBranch(draft=>{draft.name=name;})}/>
    <div className="mtc-actions">
     <OrderActions before={t('브랜치 순서 앞으로')} after={t('브랜치 순서 뒤로')} index={branchIndex} count={branches.length} move={moveBranch}/>
     <button type="button" title={t('브랜치 복제')} aria-label={t('브랜치 복제')} disabled={branches.length>=MTC_MAX_BRANCHES} onClick={copyBranch}><Copy size={15}/></button>
     <button type="button" title={t('브랜치 삭제')} aria-label={t('브랜치 삭제')} onClick={()=>edit(next=>next.branches.splice(branchIndex,1),null)}><Trash2 size={15}/></button>
    </div>
    {!compact&&addStageActions}
   </fieldset>
   {stageReport?.solved===true&&<NativeStageDetails stage={stageReport}/>}
   {!compact&&<StepList label={t('단계 순서')} items={branch.stages} select={select}/>}
  </>}
  {step&&<>
   <fieldset disabled={busy}>
    <NameInput key={step.id} label={t('단계 이름')} item={step} onRename={name=>patchStep({name})}/>
    <Field label={t('단계 유형')}><select value={step.operation?'measurement':step.action?'scene':'move'} onChange={event=>replaceStep(event.target.value==='measurement'
     ?{operation:'read_weight',timeout_s:12}:event.target.value==='scene'?{action:firstAction}:{target:firstTarget,solver:targetSolvers(firstTarget,profile)[0]})}>
     <option value="move">MoveTo</option><option value="scene">ModifyPlanningScene</option>
     {Object.keys(operations).length>0&&<option value="measurement">ReadMeasurement</option>}
    </select></Field>
    {step.operation?<>
     <Field label={t('측정 동작')}><select value={step.operation} onChange={event=>patchStep({operation:event.target.value})}>{optionEntries(operations)}</select></Field>
     <Field label={t('측정 제한 시간 (초)')}><input type="number" min={0.1} max={120} step={0.1} value={step.timeout_s} onChange={event=>{const timeout_s=Number(event.target.value);if(timeout_s>0&&timeout_s<=120)patchStep({timeout_s});}}/></Field>
     <p className="muted">{t('경로 계획에서는 측정 위치만 검증합니다. 센서 읽기는 실제 실행에서 수행합니다.')}</p>
    </>:step.action
     ?<Field label={t('장면 동작')}><select value={step.action} onChange={event=>patchStep({action:event.target.value})}>{optionEntries(actions)}</select></Field>
     :<>
      <Field label={t('목표')}><select value={step.target} onChange={event=>{
       const target=event.target.value;
       const solvers=targetSolvers(target,profile);
       replaceStep({target,solver:solvers.includes(step.solver)?step.solver:solvers[0],...waypointFields(target)});
      }}>{optionEntries(targets)}</select></Field>
      {Object.hasOwn(waypointFields(step.target),'offset_m')&&<>
       {['X','Y','Z'].map((axis,index)=><Field key={axis} label={`${t(step.target==='retreat'?'후퇴':'경유점')} ${axis} offset (mm)`}><input type="number" min={-1000} max={1000} step={1} value={(step.offset_m??[0,0,0])[index]*1000} onChange={event=>{const value=Number(event.target.value)/1000;if(Number.isFinite(value)&&Math.abs(value)<=1){const offset_m=[...(step.offset_m??[0,0,0])];offset_m[index]=value;patchStep({offset_m});}}}/></Field>)}
       <p className="muted">{t(step.target==='retreat'?'기존 후퇴 목표에 월드 XYZ 이동량을 더합니다. 놓는 목표와 자세는 유지합니다.':'기준 자세에서 월드 축 방향으로 이동한 경유점입니다. 다음 운반 단계와 한 궤적으로 연결하며 여기서 정지하지 않습니다.')}</p>
      </>}
      <Field label={t('솔버')}><select value={step.solver} onChange={event=>patchStep({solver:event.target.value})}>
       {targetSolvers(step.target,profile).map(solver=><option key={solver} value={solver}>{MTC_SOLVERS[solver]}</option>)}
      </select></Field>
     </>}
    {compact&&<AddIncoming key={step.id} spec={editor.graph} stage={editor.graph.nodes.find(node=>node.id===step.id)} onEdit={editor.onGraphEdit} canConnect={transferCanConnect}/>}
    {branches.length>1&&<Field label={t('브랜치로 이동')}><select value={branch.id} onChange={event=>moveStepToBranch(event.target.value)}>
     {branches.map(item=><option key={item.id} value={item.id} disabled={item.id!==branch.id&&item.stages.length>=maxStages}>{displayLabel(item.name)}</option>)}
    </select></Field>}
    <div className="mtc-actions">
     <OrderActions before={t('단계 순서 앞으로')} after={t('단계 순서 뒤로')} index={index} count={branch.stages.length} move={moveStep}/>
     <button type="button" title={t('단계 삭제')} aria-label={t('단계 삭제')} onClick={()=>editBranch(draft=>draft.stages.splice(index,1),branch.id)}><Trash2 size={15}/></button>
     <button type="button" disabled={branches.length>=MTC_MAX_BRANCHES} onClick={separateStep}>{t('새 브랜치로 분리')}</button>
    </div>
    {!compact&&addStageActions}
   </fieldset>
   {stageReport?.solved===true&&<NativeStageDetails stage={stageReport} showSolver={false}/>}
  </>}
 </section>;
}
