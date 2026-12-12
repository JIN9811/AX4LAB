import {displayLabel} from '../locale';
import {useId,useState} from 'react';
import ExecutionModeField from './ExecutionModeField';
import {Link2,Plus,Route,Trash2,FolderOpen,ArrowUp,ArrowDown} from 'lucide-react';
import {useLocale} from '../i18n';
import {
 canConnectMtcStages,MTC_TASK_GROUPS,MTC_STAGE_GROUPS,MTC_TASK_GENERATORS,mtcTaskMonitorOptions,mtcTaskIsSerial,mtcTaskCount,MTC_TASK_MAX_DISTANCE_M,MTC_TASK_POSES,MTC_TASK_SOLVERS,
 MTC_TASK_VISION_BACKENDS,MTC_TASK_VISION_REQUIREMENTS,MTC_TASK_VISION_SOLVERS,MTC_TASK_VISION_TARGETS,
} from '../mtcTask';
import Field from './Field';
import NodeIcon from './NodeIcon';

const posePattern=/^[A-Za-z0-9_][A-Za-z0-9_.-]{0,159}$/;

function VectorFields({label,axes,values,onChange}) {
 return <fieldset className="mtc-vector"><legend>{label}</legend>
  <div>{axes.map((axis,i)=><label key={axis}>{axis}
   <input type="number" step="any" aria-label={label+' '+axis} value={values[i]}
    onChange={event=>onChange(values.map((value,index)=>index===i?
     (Number.isFinite(event.target.valueAsNumber)?event.target.valueAsNumber:''):value))}/>
  </label>)}</div>
 </fieldset>;
}

function SceneGoal({params:p,update}) {
 const {t}=useLocale();
 const xyz=['X','Y','Z'];
 const editBox=(index,change)=>update({keepouts:p.keepouts.map((box,i)=>i===index?{...box,...change}:box)});
 return <>
  <Field label={t('기준 충돌 객체 ID')} hint={t('TCP 목표의 위치와 회전은 이 장면 객체의 원점 기준입니다.')}>
   <input value={p.object} maxLength={160} aria-invalid={!posePattern.test(p.object)} onChange={e=>update({object:e.target.value})}/>
  </Field>
  <VectorFields label={t('상대 위치 (m)')} axes={xyz} values={p.xyz_m} onChange={xyz_m=>update({xyz_m})}/>
  <VectorFields label={t('상대 회전 (쿼터니언)')} axes={[...xyz,'W']} values={p.quaternion_xyzw}
   onChange={quaternion_xyzw=>update({quaternion_xyzw})}/>
  {p.keepouts.map((box,index)=><fieldset key={index} className="mtc-keepout"><legend>{t('접근 금지 상자')} {index+1}</legend>
   <Field label={t('상자 기준 충돌 객체 ID')}>
    <input value={box.object} maxLength={160} aria-invalid={!posePattern.test(box.object)} onChange={e=>editBox(index,{object:e.target.value})}/>
   </Field>
   <VectorFields label={t('상자 중심 (m)')} axes={xyz} values={box.xyz_m} onChange={xyz_m=>editBox(index,{xyz_m})}/>
   <VectorFields label={t('상자 크기 (m)')} axes={xyz} values={box.size_m} onChange={size_m=>editBox(index,{size_m})}/>
   <button type="button" onClick={()=>update({keepouts:p.keepouts.filter((_,i)=>i!==index)})}><Trash2 size={14}/>{t('상자 삭제')}</button>
  </fieldset>)}
  <button type="button" disabled={p.keepouts.length>=16} onClick={()=>update({keepouts:[...p.keepouts,{object:p.object,xyz_m:[0,0,0],size_m:[.1,.1,.1]}]})}>
   <Plus size={14}/>{t('접근 금지 상자 추가')}
  </button>
 </>;
}

function StageParameters({stage,onEdit,rootSpec}) {
 const {t}=useLocale();
 const poses=useId();
 const p=stage.params;
 const fixed=stage.type==='FixedState';
 const moveTo=stage.type==='MoveTo';
 const visual=moveTo&&p.backend!=null;
 const scene=moveTo&&Object.hasOwn(p,'object');
 const poseKey=fixed?'state':'pose';
 const distanceValid=Number.isFinite(p.distance_m)&&p.distance_m!==0&&Math.abs(p.distance_m)<=MTC_TASK_MAX_DISTANCE_M;
 const update=params=>onEdit({type:'stage',id:stage.id,params});
 const select=(key,options)=><select value={p[key]} onChange={event=>update({[key]:event.target.value})}>
  {Object.entries(options).map(([value,label])=><option key={value} value={value}>{t(label)}</option>)}
 </select>;
 return <>
  {['MoveTo','MoveRelative','Connect'].includes(stage.type)&&<Field label={t('단계 계획 그룹')} hint={t('작업 기본 그룹을 상속하거나 이 단계의 팔·그리퍼 그룹을 지정하세요.')}>
   <select value={p.group??''} onChange={event=>update({group:event.target.value})}>
    <option value="">{t('작업 기본 그룹')}</option>
    {Object.entries(MTC_STAGE_GROUPS).map(([value,label])=><option key={value} value={value}>{t(label)}</option>)}
   </select>
  </Field>}
  <ExpandedParameters stage={stage} rootSpec={rootSpec} update={update}/>
  {moveTo&&<Field label={t('목표 출처')} hint={visual?t(MTC_TASK_VISION_REQUIREMENTS[p.backend]):undefined}>
   <select value={scene?'scene':p.backend??'srdf'} onChange={event=>onEdit({type:'moveToSource',id:stage.id,source:event.target.value})}>
    <option value="srdf">{t('SRDF 자세')}</option>
    <option value="scene">{t('장면 객체')}</option>
    {Object.entries(MTC_TASK_VISION_BACKENDS).map(([value,label])=><option key={value} value={value}>{label}</option>)}
   </select>
  </Field>}
  {visual&&<Field label={t('비전 목표')}>{select('target',MTC_TASK_VISION_TARGETS)}</Field>}
  {scene&&<SceneGoal params={p} update={update}/>}
  {(fixed||moveTo&&!visual&&!scene)&&<>
   <Field label={t(fixed?'시작 자세 (SRDF)':'목표 자세 (SRDF)')} hint={t(fixed?'current는 계획 시작 시점의 로봇 자세를 사용합니다.':'선택한 팔의 SRDF 자세 이름을 입력하세요.')}>
    <input list={poses} value={p[poseKey]} maxLength={160} onChange={event=>update({[poseKey]:event.target.value})} aria-invalid={!posePattern.test(p[poseKey])}/>
   </Field>
   <datalist id={poses}>{(fixed?['current',...MTC_TASK_POSES]:MTC_TASK_POSES).map(pose=><option key={pose} value={pose}/>)}</datalist>
  </>}
  {(moveTo||stage.type==='Connect')&&<Field label={t('솔버')}>{select('solver',scene?{ompl:MTC_TASK_SOLVERS.ompl}:visual?MTC_TASK_VISION_SOLVERS:MTC_TASK_SOLVERS)}</Field>}
  {stage.type==='MoveRelative'&&<>
   <Field label={t('좌표계')}>{select('frame',{world:'월드',tool:'도구 (TCP)'})}</Field>
   <Field label={t('이동 축')}>{select('axis',{x:'X',y:'Y',z:'Z'})}</Field>
   <Field label={t('거리 (m)')} hint={t('−10 m에서 10 m 사이의 0이 아닌 값을 입력하세요. 부호는 이동 방향입니다.')}>
    <input type="number" step="any" min={-MTC_TASK_MAX_DISTANCE_M} max={MTC_TASK_MAX_DISTANCE_M} value={p.distance_m} aria-invalid={!distanceValid}
     onChange={event=>{const value=event.target.valueAsNumber;update({distance_m:Number.isFinite(value)?value:''});}}/>
   </Field>
  </>}
 </>;
}

function ExpandedParameters({stage,rootSpec,update}) {
 const {t}=useLocale();
 const p=stage.params,type=stage.type;
 const text=(key,label,frame=false)=><Field key={key} label={t(label)}><input value={p[key]??''} maxLength={160} aria-invalid={!(frame?/^[A-Za-z0-9_/][A-Za-z0-9_./-]{0,159}$/:posePattern).test(p[key]??'')} onChange={event=>update({[key]:event.target.value})}/></Field>;
 const number=(key,label,min,max,integer=false)=><Field key={key} label={t(label)}><input type="number" min={min} max={max} step={integer?1:'any'} value={p[key]??''} aria-invalid={!Number.isFinite(p[key])||p[key]<min||p[key]>max||(integer&&!Number.isInteger(p[key]))} onChange={event=>update({[key]:Number.isFinite(event.target.valueAsNumber)?event.target.valueAsNumber:''})}/></Field>;
 const monitoring=MTC_TASK_GENERATORS.includes(type);
 const options=monitoring?mtcTaskMonitorOptions(rootSpec,stage.id):[];
 const monitorValid=options.some(node=>node.id===p.monitor);
 return <>
  {type==='CurrentState'&&<p className="small muted">{t('계획 시점의 현재 로봇 상태를 사용합니다.')}</p>}
  {monitoring&&<Field label={t('모니터 단계')} hint={t('전체 계층에서 먼저 생성되는 단계의 상태를 참조합니다.')}>
   <select value={p.monitor??''} aria-invalid={!monitorValid} onChange={event=>update({monitor:event.target.value})}>
    <option value="">{t('단계를 선택하세요')}</option>
    {p.monitor&&!monitorValid&&<option value={p.monitor}>{t('유효하지 않은 참조')}: {p.monitor}</option>}
    {options.map(node=><option key={node.id} value={node.id}>{displayLabel(node.name||node.type)} · {node.id}</option>)}
   </select>
  </Field>}
  {['GenerateGraspPose','GeneratePlacePose','ModifyPlanningScene'].includes(type)&&text('object','충돌 객체 ID')}
  {['GeneratePose','GeneratePlacePose'].includes(type)&&<>
   {text('frame','목표 좌표계',true)}
   <VectorFields label={t('목표 위치 (m)')} axes={['X','Y','Z']} values={p.xyz_m} onChange={xyz_m=>update({xyz_m})}/>
   <VectorFields label={t('목표 회전 (쿼터니언)')} axes={['X','Y','Z','W']} values={p.quaternion_xyzw} onChange={quaternion_xyzw=>update({quaternion_xyzw})}/>
  </>}
  {['GenerateGraspPose','ComputeIK'].includes(type)&&text('eef','엔드 이펙터')}
  {type==='GenerateGraspPose'&&<>
   {text('pregrasp','파지 전 자세 (SRDF)')}{text('grasp','파지 자세 (SRDF)')}
   {number('angle_delta','각도 간격 (rad)',Number.MIN_VALUE,2*Math.PI)}
  </>}
  {type==='ComputeIK'&&<>
   <Field label={t('IK 계획 그룹')}><select value={p.group} onChange={event=>update({group:event.target.value})}>{Object.entries(MTC_TASK_GROUPS).map(([value,label])=><option key={value} value={value}>{t(label)}</option>)}</select></Field>
   {text('ik_frame','IK 프레임')}
   {number('max_solutions','최대 IK 해 수',1,100,true)}
   {number('min_solution_distance','최소 IK 해 간격',0,10)}
   {number('timeout','IK 제한 시간 (초)',Number.MIN_VALUE,30)}
  </>}
  {type==='ModifyPlanningScene'&&<>
   <Field label={t('장면 변경 작업')}><select value={p.operation} onChange={event=>update({operation:event.target.value})}>
    {Object.entries({attach:'물체 부착',detach:'물체 분리',allow_collision:'충돌 허용',forbid_collision:'충돌 금지'}).map(([value,label])=><option key={value} value={value}>{t(label)}</option>)}
   </select></Field>
   {['attach','detach'].includes(p.operation)?text('link','부착 링크'):<fieldset className="mtc-collision-links"><legend>{t('충돌 대상 링크')}</legend>
    {(p.links??[]).map((link,index)=><div className="mtc-task-edge" key={index}>
     <input aria-label={t('충돌 링크 {index}',{index:index+1})} value={link} maxLength={160} onChange={event=>update({links:p.links.map((value,i)=>i===index?event.target.value:value)})}/>
     <button type="button" aria-label={t('링크 삭제 {index}',{index:index+1})} onClick={()=>update({links:p.links.filter((_,i)=>i!==index)})}><Trash2 size={14}/></button>
    </div>)}
    <button type="button" disabled={(p.links??[]).length>=100} onClick={()=>update({links:[...(p.links??[]),'']})}><Plus size={14}/>{t('충돌 링크 추가')}</button>
   </fieldset>}
  </>}
 </>;
}

export function AddIncoming({spec,stage,onEdit,canConnect=canConnectMtcStages}) {
 const {t}=useLocale();
 const [previous,setPrevious]=useState('');
 const eligible=spec.nodes.filter(node=>canConnect(spec,node.id,stage.id));
 const from=eligible.some(node=>node.id===previous)?previous:'';
 if(!eligible.length)return null;
 return <div className="mtc-task-link-editor">
  <Field label={t('이전 단계')}>
   <select value={from} onChange={event=>setPrevious(event.target.value)}>
    <option value="">{t('단계를 선택하세요')}</option>
    {eligible.map(node=><option key={node.id} value={node.id}>{displayLabel(node.name)}</option>)}
   </select>
  </Field>
  <button type="button" disabled={!from} onClick={()=>{
   if(onEdit({type:'connect',from,to:stage.id})!==false)setPrevious('');
  }}><Link2 size={14}/>{t('연결 추가')}</button>
 </div>;
}

export default function MtcTaskInspector({task,node,spec,rootSpec=spec,owner=null,onOpenChildren,selection,onEdit,onEditTask,errors,busy}) {
 const {t,message}=useLocale();
 const stage=selection?.kind==='stage'?spec.nodes.find(stage=>stage.id===selection.id):null;
 const names=new Map(spec.nodes.map(stage=>[stage.id,displayLabel(stage.name||stage.type)]));
 const edges=spec.edges.filter(({from,to})=>stage?from===stage.id||to===stage.id:
  selection?.kind==='edge'&&selection.from===from&&selection.to===to);
 return <aside className="inspector" aria-label={t('MTC 단계 속성')}>
  <div className="inspector-title"><Route size={19}/><h2><strong>{t('MTC 작업 속성')}</strong></h2></div>
  <fieldset disabled={busy}>
   <Field label={t('계획할 팔')}>
    <select value={rootSpec.group} onChange={event=>onEdit({type:'group',group:event.target.value})}>
     {Object.entries(MTC_TASK_GROUPS).map(([value,label])=><option key={value} value={value}>{t(label)}</option>)}
    </select>
   </Field>
   <ExecutionModeField value={node.params.operation} onChange={operation=>onEditTask({type:'update',id:node.id,params:{operation}})}/>

   <div className="field-row">
    {[['velocity','속도 배율'],['acceleration','가속도 배율']].map(([key,label])=><Field key={key} label={t(label)}>
     <input type="number" min="0.01" max="1" step="0.01" value={node.params[key]??0.1}
      onChange={event=>onEditTask({type:'update',id:node.id,params:{[key]:Number.isFinite(event.target.valueAsNumber)?event.target.valueAsNumber:''}})}/>
    </Field>)}
   </div>
   {stage?<section className="mtc-task-properties">
    <h3><NodeIcon type={stage.type} size={16}/>{stage.type}</h3>
    <Field label={t('단계 이름')}><input value={displayLabel(stage.name)} maxLength={160} onChange={event=>onEdit({type:'stage',id:stage.id,name:event.target.value})}/></Field>
    <StageParameters stage={stage} rootSpec={rootSpec} onEdit={onEdit}/>
    {stage.children&&<div className="mtc-child-actions">
     <p className="small muted">{t('전체 {count}개 단계',{count:mtcTaskCount(stage.children)})}</p>
     <button type="button" onClick={()=>onOpenChildren(stage.id)}><FolderOpen size={14}/>{t('하위 단계 열기')}</button>
     <p className="small muted">{t(stage.type==='ComputeIK'?'하위 자세 생성기 하나를 추가하고 모니터 단계를 지정하세요.':stage.type==='SerialContainer'?'하위 단계를 하나의 경로로 연결하세요.':'각 분기는 독립적입니다. 속성에서 분기 우선순위를 변경하세요.')}</p>
    </div>}
    {mtcTaskIsSerial(owner?.type)?<AddIncoming key={stage.id} spec={spec} stage={stage} onEdit={onEdit}/>:owner?.type!=='ComputeIK'&&<div className="mtc-branch-order">
     <p>{t('분기 순서')} {spec.nodes.findIndex(node=>node.id===stage.id)+1} / {spec.nodes.length}</p>
     <div className="mtc-actions">
      <button type="button" disabled={spec.nodes[0]?.id===stage.id} onClick={()=>onEdit({type:'reorder',id:stage.id,direction:-1})}><ArrowUp size={14}/>{t('분기 위로')}</button>
      <button type="button" disabled={spec.nodes.at(-1)?.id===stage.id} onClick={()=>onEdit({type:'reorder',id:stage.id,direction:1})}><ArrowDown size={14}/>{t('분기 아래로')}</button>
     </div>
    </div>}
   </section>:!edges.length&&<p className="small muted">{t('캔버스에서 단계나 연결을 선택하면 속성이 표시됩니다.')}</p>}
   {edges.length>0&&<section className="mtc-task-properties">
    <h3>{t('단계 연결')}</h3>
    {edges.map(({from,to})=><div className="mtc-task-edge" key={`${from}:${to}`}>
     <span>{names.get(from)} → {names.get(to)}</span>
     <button type="button" className="icon-button" title={t('연결 삭제')} aria-label={t('연결 삭제')} onClick={()=>onEdit({type:'disconnect',from,to})}><Trash2 size={14}/></button>
    </div>)}
   </section>}
   {stage&&<div className="mtc-actions mtc-task-remove"><button type="button" onClick={()=>onEdit({type:'remove',id:stage.id})}><Trash2 size={14}/>{t('단계 삭제')}</button></div>}
   {!stage&&!edges.length&&task.root.id===node.id&&<section className="mtc-task-properties">
    <h3>{t('작업 정보')}</h3>
    <Field label={t('설명')}><textarea rows={3} value={displayLabel(task.description)} onChange={event=>onEditTask({type:'meta',values:{description:event.target.value}})}/></Field>
   </section>}
  </fieldset>
  {errors.filter(error=>!error.node_id||error.node_id===node.id).map((error,index)=><p key={index} className="field-error">{message(error.message)}</p>)}
 </aside>;
}
