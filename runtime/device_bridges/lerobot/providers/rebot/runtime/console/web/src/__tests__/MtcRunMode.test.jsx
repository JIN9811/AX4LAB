import {fireEvent,render,screen} from '@testing-library/react';
import {expect,it,vi} from 'vitest';
import {callRevisions,createMtcTask,mtcRunRequirements} from '../model';
import MtcTaskInspector from '../components/MtcTaskInspector';
import Toolbar from '../components/Toolbar';

function task() {
 const value=createMtcTask('Motion','Motion');
 value.root.params.mtc_task.nodes=[
  {id:'start',type:'FixedState',name:'Current',params:{state:'current'}},
  {id:'goal',type:'MoveTo',name:'Home',params:{pose:'home',solver:'joint'}},
 ];
 value.root.params.mtc_task.edges=[{from:'start',to:'goal'}];
 return value;
}

it('exposes execution and scaling through the existing MTC task inspector',()=>{
 const value=task(),onEditTask=vi.fn();
 render(<MtcTaskInspector task={value} node={value.root} spec={value.root.params.mtc_task}
  onEdit={vi.fn()} onEditTask={onEditTask} errors={[]} busy={false}/>);
 fireEvent.change(screen.getByLabelText('Operation'),{target:{value:'run'}});
 expect(onEditTask).toHaveBeenCalledWith({type:'update',id:value.root.id,params:{operation:'run'}});
 fireEvent.change(screen.getByLabelText('Velocity scaling'),{target:{value:'0.25'}});
 expect(onEditTask).toHaveBeenCalledWith({type:'update',id:value.root.id,params:{velocity:0.25}});
});

it('runs a native graph only when the physical executor is ready',()=>{
 const value=task(),onRun=vi.fn();
 value.root.params.operation='run';
 const requirements=mtcRunRequirements(value.root);
 expect(requirements.planOnly).toBe(false);
 const props={...requirements,onRun,revision:2,validated:true,dirty:false,busy:false,taskId:value.id,
  backend:{connected:true,mode:'planning',ready:false,native_plan_ready:true,message:'HOLD'}};
 const {rerender}=render(<Toolbar {...props}/>);
 expect(screen.getByRole('button',{name:'Run robot'})).toBeDisabled();
 expect(screen.getByRole('button',{name:'Run robot'})).toHaveAttribute('title','HOLD');
 rerender(<Toolbar {...props} backend={{...props.backend,ready:true}}/>);
 fireEvent.click(screen.getByRole('button',{name:'Run robot'}));
 expect(onRun).toHaveBeenCalledOnce();
 delete value.root.params.operation;
 expect(mtcRunRequirements(value.root).planOnly).toBe(true);
});

it('inherits the saved child mode and binds the displayed revisions for nested calls',()=>{
 const root={id:'site',type:'CallTask',params:{task_id:'linked'},children:[]};
 const tasks=[{id:'linked',revision:5,calls:{child:3},call_profile:[
  {type:'MtcTask',params:{operation:'plan'}},{type:'MtcTransfer',params:{operation:'plan'}},
 ]}];
 expect(mtcRunRequirements(root,tasks)).toMatchObject({planOnly:true,nativePlanOnly:true,transferPlanOnly:true});
 expect(callRevisions(root,tasks)).toEqual({linked:5,child:3});
 tasks[0].call_profile[1].params.operation='run';
 expect(mtcRunRequirements(root,tasks).planOnly).toBe(false);
});
