import {fireEvent,render,screen} from '@testing-library/react';
import {expect,it,vi} from 'vitest';
import {callRevisions,DEFAULTS,editTree} from '../model';
import {ContactFields,DuringGrasp} from '../components/ContactFields';

vi.mock('../api',()=>({api:{transferStatus:async()=>({
 joint_torque:{right:{torque_nm:[1,-2,3,4,5,6]}},assigned_side:'right',busy:true,
 force:{phase:'sweep',estimated_n:1.98}
})}}));

it('can apply downward travel while pulling',()=>{
 const update=vi.fn();
 const p={arm:'right',frame:'printer_right',contact_surface:'body_edge',level_sweep:true,
  stroke_mm:50,travel_mm:13,tracking_mm:7,press_mm:10,touchdown_mm_s:2,operation:'plan'};
 render(<ContactFields p={p} update={update} options={()=> <select/>}/>);
 fireEvent.click(screen.getByLabelText('Press during pull'));
 expect(update).toHaveBeenCalledWith({press_during_pull:true});
 fireEvent.click(screen.getByLabelText('Compliant wrist on contact'));
 expect(update).toHaveBeenCalledWith({float_wrist:true});
 fireEvent.change(screen.getByLabelText('End force (N)'),{target:{value:'15'}});
 expect(update).toHaveBeenCalledWith({end_target_n:15});
});

it('edits post-contact travel independently of the search range',()=>{
 const update=vi.fn();
 const p={arm:'right',frame:'printer_right',contact_surface:'body_edge',level_sweep:true,
  stroke_mm:50,travel_mm:13,tracking_mm:7,touchdown_mm_s:2,operation:'plan'};
 render(<ContactFields p={p} update={update} options={()=> <select/>}/>);
 fireEvent.change(screen.getByLabelText('Post-contact travel (mm)'),{target:{value:'3'}});
 expect(update).toHaveBeenCalledWith({press_mm:3});
 const travel=screen.getByLabelText('Post-contact travel (mm)');
 fireEvent.change(travel,{target:{value:'2.25'}});
 expect(update).toHaveBeenCalledWith({press_mm:2.25});
 expect(travel.step).toBe('.01');
 expect(travel.max).toBe('10');
 fireEvent.change(travel,{target:{value:'10'}});
 expect(update).toHaveBeenCalledWith({press_mm:10});
 expect(screen.getByText('Maximum command travel 20.0 mm')).toBeTruthy();
});

it('allows both bed settings to be added to an existing sweep',async()=>{
 const update=vi.fn();
 const p={arm:'right',frame:'printer_right',operation:'plan',stroke_mm:20,z_offset_mm:0};
 render(<ContactFields p={p} update={update} options={()=> <select/>}/>);
 const correction=screen.getByLabelText('Bed Z correction (mm)');
 expect(correction.value).toBe('0');
 fireEvent.change(correction,{target:{value:'-6.9'}});
 expect(update).toHaveBeenCalledWith({bed_correction_mm:-6.9});
 fireEvent.click(screen.getByLabelText('Level sweep'));
 expect(update).toHaveBeenCalledWith({level_sweep:true});
 fireEvent.click(screen.getByLabelText('Direct retreat'));
 expect(update).toHaveBeenCalledWith({direct_retreat:true});
 fireEvent.click(screen.getByLabelText('Require contact before sweep'));
 expect(update).toHaveBeenCalledWith({touchdown_mm_s:1});
 expect(await screen.findByText('J2 -2.00')).toBeTruthy();
});

it('keeps the physical endpoint separate from extra command travel',async()=>{
 const params={...DEFAULTS.ForceControlledMove,frame:'printer_right',level_sweep:true,travel_mm:12,touchdown_mm_s:2,tracking_mm:3};
 const root={id:'a',type:'ForceControlledMove',params,children:[]};
 const update=vi.fn();
 render(<ContactFields p={params} update={update} options={()=> <select/>}/>);
 expect(screen.getByText('Maximum command travel 15.0 mm')).toBeTruthy();
 fireEvent.change(screen.getByLabelText('Tracking compensation (mm)'),{target:{value:'2.5'}});
 expect(update).toHaveBeenCalledWith({tracking_mm:2.5});
 const task=editTree({root},{type:'update',id:'a',params:{level_sweep:false}});
 expect(task.root.params).not.toHaveProperty('tracking_mm');
 expect(await screen.findByText('J2 -2.00')).toBeTruthy();
});

it('can probe the fixed housing edge without a sweep',async()=>{
 const params={...DEFAULTS.MoveUntilContact,frame:'printer_right',contact_surface:'body_edge',tracking_mm:7};
 const root={id:'a',type:'MoveUntilContact',params,children:[]};
 const update=vi.fn();
 render(<ContactFields p={params} update={update} options={()=> <select/>}/>);
 expect(screen.getByLabelText('Contact surface').value).toBe('body_edge');
 expect(screen.getByLabelText('Tracking compensation (mm)').value).toBe('7');
 const changed=editTree({root},{type:'update',id:'a',params:{frame:'world'}});
 expect(changed.root.params).not.toHaveProperty('tracking_mm');
 expect(changed.root.params).not.toHaveProperty('contact_surface');
 expect(await screen.findByText('J2 -2.00')).toBeTruthy();
});

it.each(['MoveUntilContact','ForceControlledMove'])('edits %s with one speed mode at a time',async type=>{
 let task={root:{id:'a',type,params:DEFAULTS[type],children:[]}};
 const update=params=>{task=editTree(task,{type:'update',id:'a',params});};
 const fields=()=> <ContactFields p={task.root.params} update={update} options={()=> <select/>}/>;
 const view=render(fields());
 expect(screen.getByLabelText('Seek speed (mm/s)')).toBeTruthy();
 fireEvent.change(screen.getByLabelText('Speed mode'),{target:{value:'planning'}});
 view.rerender(fields());
 expect(screen.getByLabelText('Planning velocity scale').value).toBe('0.7');
 expect(task.root.params).not.toHaveProperty('speed_mm_s');
 expect(task.root.params).not.toHaveProperty('seek_mm_s');
 fireEvent.change(screen.getByLabelText('Planning velocity scale'),{target:{value:'0.45'}});
 expect(task.root.params.velocity).toBe(.45);
 fireEvent.change(screen.getByLabelText('Speed mode'),{target:{value:'linear'}});
 expect(task.root.params).toEqual(DEFAULTS[type]);
 expect(await screen.findByText('J2 -2.00')).toBeTruthy();
});

it('links a compatible sweep, preserves it on rename and displays signed feedback',async()=>{
 const p={source:'printer_right',arm:'right',mtc:{during_grasp:'sweep'}};
 const tasks=['right','left'].map((arm,i)=>({id:i?'other':'sweep',name:arm,revision:3,
  contact:{arm,frame:'printer_'+arm}}));
 const root={id:'pick',type:'MtcTransfer',params:p,children:[]};
 const renamed=editTree({root},{type:'update',id:'pick',label:'New label'});
 expect(callRevisions(renamed.root,tasks)).toEqual({sweep:3});
 const update=vi.fn();
 render(<DuringGrasp p={p} update={update} tasks={tasks}/>);
 expect(screen.queryByText('left · r3')).toBeNull();
 expect(await screen.findByText('J2 -2.00')).toBeTruthy();
 expect(screen.getByText('sweep · 1.98 N estimated')).toBeTruthy();
 const select=screen.getByLabelText('During GraspNet');
 fireEvent.change(select,{target:{value:screen.getByRole('option',{name:'Return HOME before pickup'}).value}});
 expect(update).toHaveBeenLastCalledWith({mtc:{start_from_home:true}});
 fireEvent.change(screen.getByLabelText('During GraspNet'),{target:{value:''}});
 expect(update).toHaveBeenCalledWith({mtc:{}});
});

it('keeps HOME separate from saved task links and hides contact tasks for other backends',()=>{
 const p={source:'printer_left',arm:'left',mtc:{start_from_home:true}};
 const tasks=[{id:'sweep',name:'Sweep',revision:3,contact:{arm:p.arm,frame:p.source}}];
 const update=vi.fn();
 const view=render(<DuringGrasp p={p} update={update} tasks={tasks}/>);
 fireEvent.change(screen.getByLabelText('During GraspNet'),{target:{value:'sweep'}});
 expect(update).toHaveBeenCalledWith({mtc:{during_grasp:'sweep'}});
 view.rerender(<DuringGrasp p={{...p,vision_backend:'yolo_foundationpose'}} update={update} tasks={tasks}/>);
 expect(screen.queryByText('Sweep · r3')).toBeNull();
 expect(screen.getByLabelText('During planning')).toHaveValue(screen.getByRole('option',{name:'Return HOME before pickup'}).value);
});
