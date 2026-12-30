import Field from './Field';
import ExecutionModeField from './ExecutionModeField';
import {useEffect,useState} from 'react';
import {api} from '../api';

function TorqueReadout({arm}){
 const [data,setData]=useState(null);
 useEffect(()=>{
  const controller=new AbortController();
  let timer;
  async function refresh(){
   if(!document.hidden){
    try {setData(await api.transferStatus(AbortSignal.any([controller.signal,AbortSignal.timeout(1500)])));}
    catch {setData(null);}
   }
   if(!controller.signal.aborted)timer=setTimeout(refresh,250);
  }
  refresh();
  return ()=>{controller.abort();clearTimeout(timer);};
 },[]);
 const values=data?.joint_torque?.[arm]?.torque_nm;
 const force=data?.assigned_side===arm&&data?.force;
 return <div className="contact-feedback">
  <strong>Joint torque · Nm</strong>
  {values?.length===6?<div>{values.map((v,i)=><span key={i}>J{i+1} {v.toFixed(2)}</span>)}</div>:<p className="muted">No live torque sample</p>}
  {Number.isFinite(force?.estimated_n)&&<small>{data.busy?'':'Last run · '}{force.phase} · {force.estimated_n.toFixed(2)} N estimated</small>}
  {force?.skipped_no_contact&&<small>No contact detected. Sweep skipped.</small>}
  {Number.isFinite(force?.velocity)&&Number.isFinite(force.seek_mm_s)&&<small>Planning ×{force.velocity} · Seek {force.seek_mm_s.toFixed(1)}{Number.isFinite(force.speed_mm_s)?' · Sweep '+force.speed_mm_s.toFixed(1):''} mm/s</small>}
 </div>;
}

const names={
 x_mm:'Bed X (mm)',y_mm:'Bed Y (mm)',z_offset_mm:'Seek endpoint above bed (mm)',
 pitch_deg:'Tip pitch (°)',width_mm:'Jaw opening (mm)',travel_mm:'Seek travel (mm)',
 seek_mm_s:'Seek speed (mm/s)',contact_n:'Detect contact (N)',limit_n:'Force limit (N)',
 target_n:'Target force (N)',stroke_mm:'Sweep (mm)',direction_deg:'Direction (°)',
 speed_mm_s:'Sweep speed (mm/s)',gain_mm_s_n:'Normal gain (mm/s/N)',
};
export function ContactFields({p,update,options}){
 const printer=p.frame.startsWith('printer_');
 const scaled=Object.hasOwn(p,'velocity');
 const fixed=Object.hasOwn(p,'displacement_mm');
 return <>
  <ExecutionModeField value={p.operation} onChange={operation=>update({operation})}/>
  <Field label="Arm">{options('arm',[['left','Left'],['right','Right']])}</Field>
  <TorqueReadout arm={p.arm}/>
  <Field label="Speed mode">
   <select value={scaled?'planning':'linear'} onChange={e=>update({velocity:e.target.value==='planning' ? .7 : undefined})}>
    <option value="planning">Planning scale</option>
    <option value="linear">Fixed rates (mm/s)</option>
   </select>
  </Field>
  {scaled&&<Field label="Planning velocity scale" hint="Applies to approach, contact motion and return. Force limits stay active.">
   <input type="number" min="0.01" max="1" step="0.01" value={p.velocity??''}
    onChange={e=>update({velocity:e.target.value===''?null:e.target.valueAsNumber})}/>
  </Field>}
  {printer&&p.contact_surface==='body_edge'&&Object.hasOwn(p,'stroke_mm')&&<Field label="Fixed displacement" hint="Press from the reference height, then hold the Z command through the sweep. The force limit stays active.">
   <input type="checkbox" checked={fixed} onChange={e=>update(e.target.checked?
    {displacement_mm:5,direct_retreat:true,level_sweep:false,finish_sweep:true,touchdown_mm_s:p.touchdown_mm_s??2,end_target_n:undefined}:
    {displacement_mm:undefined})}/>
  </Field>}
  {fixed&&[['displacement_mm','Press before pull (mm)'],['roll_deg','Tool roll (°)'],['yaw_deg','Tool yaw (°)']].map(([key,label])=>
   <Field key={key} label={label}><input type="number" step="any" value={p[key]===null?'':p[key]??0}
    onChange={e=>update({[key]:e.target.value===''?null:e.target.valueAsNumber})}/></Field>)}
  {!fixed&&Object.hasOwn(p,'stroke_mm')&&<Field label="Require contact before sweep" hint="Descend until the force threshold is reached. Retract without sweeping if travel runs out.">
   <input type="checkbox" checked={p.touchdown_mm_s!==undefined} onChange={e=>update({touchdown_mm_s:e.target.checked?1:undefined})}/>
  </Field>}
  {p.touchdown_mm_s!==undefined&&<Field label={fixed?"Press speed (mm/s)":"Touchdown speed (mm/s)"} hint="Final descent near the bed. The seek rate remains the upper limit.">
   <input type="number" min=".1" max="10" step=".1" value={p.touchdown_mm_s??''} onChange={e=>update({touchdown_mm_s:e.target.value===''?null:e.target.valueAsNumber})}/>
  </Field>}
  {printer&&((p.level_sweep&&p.touchdown_mm_s!==undefined)||(!Object.hasOwn(p,'stroke_mm')&&p.contact_surface==='body_edge'))&&<Field label="Tracking compensation (mm)" hint={<>Extra travel during contact search. <span>Maximum command travel {((p.travel_mm??0)+(p.tracking_mm??0)).toFixed(1)} mm</span></>}>
   <input type="number" min="0" max="7" step=".1" value={p.tracking_mm===null?'':p.tracking_mm??0}
    onChange={e=>update({tracking_mm:e.target.value===''?null:e.target.valueAsNumber})}/>
  </Field>}
  {printer&&p.contact_surface==='body_edge'&&p.tracking_mm>0&&Object.hasOwn(p,'stroke_mm')&&<Field label="Post-contact travel (mm)" hint="Maximum extra command travel from first contact, limited by collision clearance. Zero keeps the search limit. Measured depth stays bounded.">
   <input type="number" min="0" max="10" step=".01" value={p.press_mm===null?'':p.press_mm??0}
    onChange={e=>update({press_mm:e.target.value===''?null:e.target.valueAsNumber})}/>
  </Field>}
  {p.press_mm>0&&<Field label="Press during pull" hint="Start pulling on contact and apply downward travel along the bed.">
   <input type="checkbox" checked={p.press_during_pull??false} onChange={e=>update({press_during_pull:e.target.checked})}/>
  </Field>}
  {p.contact_surface==='body_edge'&&p.tracking_mm>0&&Object.hasOwn(p,'stroke_mm')&&<Field label="Compliant wrist on contact" hint="Follow wrist roll within the planned range while pressing, then level the edge during the sweep.">
   <input type="checkbox" checked={p.float_wrist??false} onChange={e=>update({float_wrist:e.target.checked})}/>
  </Field>}
  {!fixed&&Object.hasOwn(p,'stroke_mm')&&<Field label="End force (N)" hint="Ramp from the target force to this value at the bed edge. Leave blank for constant force.">
   <input type="number" min="0.1" step="any" placeholder="Constant" value={p.end_target_n??''}
    onChange={e=>update({end_target_n:e.target.value===''?undefined:e.target.valueAsNumber})}/>
  </Field>}
  {!fixed&&Object.hasOwn(p,'stroke_mm')&&<Field label={p.touchdown_mm_s!==undefined?'Finish after contact releases':'Finish sweep without contact'} hint="Continue outward at the reached height if the line releases. The force limit still applies.">
   <input type="checkbox" checked={p.finish_sweep??false} onChange={e=>update({finish_sweep:e.target.checked})}/>
  </Field>}
  <Field label="Frame" hint={printer?'Bed origin at front left. −90° sweeps toward the door.':p.frame==='tool'?'Seek along tool X. Sweep in tool Y/Z.':'Seek down from the current pose. Sweep in world X/Y.'}>
   {options('frame',[['world','World'],['tool','Tool'],['printer_left','Left printer bed'],['printer_right','Right printer bed']])}
  </Field>
  {printer&&<Field label="Contact surface" hint="Use the outer tips or the fixed lower edge below the gripper housing.">
   <select value={p.contact_surface??'fingers'} onChange={e=>update({contact_surface:e.target.value})}>
    <option value="fingers">Fingertips</option><option value="body_edge">Gripper body · lower edge</option>
   </select>
  </Field>}
  {printer&&<Field label="Bed Z correction (mm)" hint="Applied once to this contact task. Negative values lower the reference plane.">
   <input type="number" step="any" value={p.bed_correction_mm===null?'':p.bed_correction_mm??0}
     onChange={e=>update({bed_correction_mm:e.target.value===''?null:e.target.valueAsNumber})}/>
  </Field>}
  {printer&&!fixed&&Object.hasOwn(p,'stroke_mm')&&<Field label="Level sweep" hint="Use encoder feedback to correct fingertip sag along the bed.">
   <input type="checkbox" checked={p.level_sweep??false} onChange={e=>update({level_sweep:e.target.checked})}/>
  </Field>}
  {printer&&!fixed&&Object.hasOwn(p,'stroke_mm')&&<Field label="Direct retreat" hint="Lift at the end of the sweep, then go directly to HOME or back to the camera pose during GraspNet.">
   <input type="checkbox" checked={p.direct_retreat??false} onChange={e=>update({direct_retreat:e.target.checked})}/>
  </Field>}
  {Object.entries(names).map(([key,label])=>Object.hasOwn(p,key)&&(!fixed||!['contact_n','target_n','gain_mm_s_n'].includes(key))&&(printer||!['x_mm','y_mm','z_offset_mm','pitch_deg'].includes(key))&&
   <Field key={key} label={fixed&&key==='z_offset_mm'?'Reference height (mm)':fixed&&key==='travel_mm'?'Approach clearance (mm)':key==='pitch_deg'&&p.contact_surface==='body_edge'?'Nose up (°)':label} hint={key==='width_mm'?'0 keeps the current opening.':key==='contact_n'?'Estimated from joint torque after taring.':undefined}>
    <input type="number" step="any" value={p[key]??''} onChange={e=>update({[key]:e.target.value===''?null:e.target.valueAsNumber})}/>
   </Field>)}
 </>;
}
// Task IDs cannot contain @. The motion setting never becomes a task reference.
const HOME='@home';
export function DuringGrasp({p,update,tasks}){
 const graspnet=(p.vision_backend??'graspnet')==='graspnet';
 const selected=p.mtc.during_grasp??'';
 const choices=graspnet?tasks.filter(item=>!item.archived_at&&item.contact?.frame===p.source&&item.contact?.arm===p.arm):[];
 const change=e=>{
  const mtc={...p.mtc};
  delete mtc.during_grasp;
  delete mtc.start_from_home;
  if(e.target.value===HOME)mtc.start_from_home=true;
  else if(e.target.value)mtc.during_grasp=e.target.value;
  update({mtc});
 };
 const hint=p.mtc.start_from_home
  ? 'After D405 capture, the arm returns HOME while the route is planned. Pickup starts from HOME once the route is ready.'
  : 'After capture, inference and route planning run alongside the selected motion.';
 return <><Field label={graspnet?'During GraspNet':'During planning'} hint={hint}>
  <select value={p.mtc.start_from_home?HOME:selected} onChange={change}>
   <option value="">No parallel motion</option>
   <option value={HOME}>Return HOME before pickup</option>
   {selected&&!choices.some(item=>item.id===selected)&&<option disabled value={selected}>{selected} · unavailable</option>}
   {choices.map(item=><option value={item.id} key={item.id}>{item.name} · r{item.revision}</option>)}
  </select>
 </Field>
  {selected&&<TorqueReadout arm={p.arm}/>}
 </>;
}
