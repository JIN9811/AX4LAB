import {fireEvent,render,screen,within} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import App from '../App';
import {api} from '../api';
import {createMtcTask,editTree,runBlockReason} from '../model';
import {mtcTaskPath,mtcTaskPlanProblem} from '../mtcTask';

vi.mock('../api',async original=>({...await original(),api:{
 status:vi.fn(),catalog:vi.fn(),states:vi.fn(),trajectories:vi.fn(),tasks:vi.fn(),runs:vi.fn(),save:vi.fn(),start:vi.fn(),
}}));

beforeEach(()=>{
 localStorage.clear();
 vi.clearAllMocks();
 global.ResizeObserver=class {observe(){} unobserve(){} disconnect(){}};
 api.status.mockResolvedValue({backend:{connected:true,mode:'planning',ready:false,plan_ready:false,native_plan_ready:true,plan_message:'Transfer planner unavailable'},active_run:null});
 api.catalog.mockResolvedValue({nodes:[]});
 api.states.mockResolvedValue({states:[],available:true});
 api.trajectories.mockResolvedValue({trajectories:[],available:true});
 api.tasks.mockResolvedValue({tasks:[]});
 api.runs.mockResolvedValue({runs:[]});
 api.save.mockImplementation(async task=>({task,revision:1}));
});

it('saves a standalone graph, removes links with a stage, and restores the graph with Undo',async()=>{
 render(<App/>);
 fireEvent.click(screen.getByRole('button',{name:'New MTC task'}));
 const dialog=screen.getByRole('dialog',{name:'New MTC task'});
 fireEvent.change(within(dialog).getByLabelText('Task name'),{target:{value:'MTC graph test'}});
 fireEvent.click(within(dialog).getByRole('button',{name:'Create draft'}));
 expect(screen.getByRole('region',{name:'MTC stage canvas'})).toBeVisible();
 fireEvent.click(screen.getByRole('button',{name:'Save'}));
 expect(await screen.findByText('r1')).toBeVisible();
 expect(screen.getByRole('button',{name:'Connection'})).toHaveAttribute('title','Planner ready');
 expect(api.save.mock.calls[0][0].root).toMatchObject({type:'MtcTask',children:[],params:{mtc_task:{group:'right_arm',nodes:[],edges:[],layout:{}}}});
 expect(screen.getByRole('button',{name:'Plan with MTC'})).toBeDisabled();

 const library=screen.getByRole('complementary',{name:'Task and node library'});
 for(const type of ['FixedState','MoveTo','MoveRelative','Connect']) expect(within(library).getByRole('button',{name:new RegExp(type)})).toBeVisible();
 fireEvent.click(within(library).getByRole('button',{name:/FixedState/}));
 fireEvent.click(within(library).getByRole('button',{name:/MoveTo/}));
 fireEvent.change(screen.getByLabelText('Goal pose (SRDF)'),{target:{value:'seeed_demo'}});
 fireEvent.change(screen.getByLabelText('Previous stage'),{target:{value:screen.getByRole('option',{name:'FixedState'}).value}});
 fireEvent.click(screen.getByRole('button',{name:'Add connection'}));
 fireEvent.click(screen.getByRole('button',{name:'Delete stage'}));
 expect(screen.queryByLabelText('Goal pose (SRDF)')).not.toBeInTheDocument();
 fireEvent.click(screen.getByRole('button',{name:'Undo'}));
 fireEvent.click(screen.getByRole('button',{name:'Save'}));
 await screen.findByText('r1');
 const {nodes,edges}=api.save.mock.calls[1][0].root.params.mtc_task;
 expect(nodes.map(({type,params})=>[type,params])).toEqual([['FixedState',{state:'current'}],['MoveTo',{pose:'seeed_demo',solver:'joint'}]]);
 expect(edges).toEqual([{from:nodes[0].id,to:nodes[1].id}]);
 expect(screen.getByRole('button',{name:'Plan with MTC'})).toBeEnabled();
});

it.each([
 ['GraspNet','graspnet'],
 ['YOLO OBB','yolo_obb'],
 ['YOLO + FoundationPose','yolo_foundationpose'],
])('creates and saves a standalone %s approach graph',async(label,backend)=>{
 render(<App/>);
 fireEvent.click(screen.getByRole('button',{name:'New MTC task'}));
 const dialog=screen.getByRole('dialog',{name:'New MTC task'});
 const preset=within(dialog).getByLabelText('Task template');
 expect(preset.selectedOptions[0]).toHaveTextContent('Blank');
 fireEvent.change(preset,{target:{value:backend}});
 expect(preset.selectedOptions[0]).toHaveTextContent(label);
 fireEvent.click(within(dialog).getByRole('button',{name:'Create draft'}));
 fireEvent.click(screen.getByRole('button',{name:'Save'}));
 await screen.findByText('r1');

 const {root}=api.save.mock.calls[0][0];
 expect(root).toMatchObject({type:'MtcTask',children:[]});
 const {nodes,edges,layout}=root.params.mtc_task;
 expect(nodes.map(({type,params})=>[type,params])).toEqual([
  ['FixedState',{state:'current'}],
  ['MoveTo',{backend,target:'pregrasp',solver:'ompl'}],
  ['MoveTo',{backend,target:'grasp',solver:'cartesian'}],
 ]);
 expect(edges).toEqual([{from:nodes[0].id,to:nodes[1].id},{from:nodes[1].id,to:nodes[2].id}]);
 expect(Object.keys(layout)).toEqual(nodes.map(node=>node.id));
 expect(screen.getByRole('button',{name:'Plan with MTC'})).toBeEnabled();
});

it('edits and changes a MoveTo goal source without changing the graph identity',async()=>{
 render(<App/>);
 fireEvent.click(screen.getByRole('button',{name:'New MTC task'}));
 const dialog=screen.getByRole('dialog',{name:'New MTC task'});
 fireEvent.change(within(dialog).getByLabelText('Task template'),{target:{value:'yolo_obb'}});
 fireEvent.click(within(dialog).getByRole('button',{name:'Create draft'}));
 fireEvent.click(screen.getByRole('button',{name:'Save'}));
 await screen.findByText('r1');
 const before=api.save.mock.calls[0][0].root.params.mtc_task;

 const canvas=screen.getByRole('region',{name:'MTC stage canvas'});
 fireEvent.click(within(canvas).getByText('Grasp pose',{selector:'strong'}));
 fireEvent.change(screen.getByLabelText('Planning arm'),{target:{value:'left_arm'}});
 fireEvent.change(screen.getByLabelText('Vision target'),{target:{value:'pregrasp'}});
 fireEvent.change(screen.getByLabelText('Solver'),{target:{value:'ompl'}});
 fireEvent.change(screen.getByLabelText('Goal source'),{target:{value:'yolo_foundationpose'}});
 fireEvent.click(screen.getByRole('button',{name:'Save'}));
 await screen.findByText('r1');
 expect(api.save.mock.calls[1][0].root.params.mtc_task.nodes[2].params).toEqual({
  backend:'yolo_foundationpose',target:'pregrasp',solver:'ompl',
 });
 expect(screen.getByRole('button',{name:'Plan with MTC'})).toBeDisabled();
 expect(screen.getByText('Use one vision backend per MTC graph.')).toBeVisible();
 fireEvent.change(screen.getByLabelText('Goal source'),{target:{value:'srdf'}});
 fireEvent.change(screen.getByLabelText('Goal pose (SRDF)'),{target:{value:'seeed_demo'}});
 fireEvent.click(screen.getByRole('button',{name:'Save'}));
 await screen.findByText('r1');

 expect(api.save.mock.calls[2][0].root.params.mtc_task).toEqual({
  ...before,group:'left_arm',nodes:[...before.nodes.slice(0,2),{...before.nodes[2],params:{pose:'seeed_demo',solver:'ompl'}}],
 });
 expect(screen.getByRole('button',{name:'Plan with MTC'})).toBeEnabled();
});

it.each([
 {backend:'yolo_obb',target:'place',solver:'ompl'},
 {backend:'yolo_foundationpose',target:'grasp',solver:'joint'},
 {backend:'yolo_obb',target:'grasp',solver:'ompl',pose:'home'},
])('blocks planning when a visual goal has invalid parameters %j',params=>{
 const spec={
  group:'right_arm',nodes:[
   {id:'start',type:'FixedState',name:'Start',params:{state:'current'}},
   {id:'goal',type:'MoveTo',name:'Goal',params},
  ],
  edges:[{from:'start',to:'goal'}],layout:{},
 };
 expect(mtcTaskPlanProblem(spec)).toBeTruthy();
});

it('rejects forks and cycles and follows edges instead of stage insertion order',()=>{
 let task=createMtcTask('Graph');
 const edit=change=>editTree(task,{type:'editMtcTask',id:task.root.id,change});
 for(const [id,stageType] of [['goal','MoveTo'],['middle','MoveRelative'],['seed','FixedState']]){
  task=edit({type:'add',id,stageType});
 }
 task=edit({type:'connect',from:'seed',to:'middle'});
 expect(mtcTaskPath(task.root.params.mtc_task)).toBeNull();
 expect(()=>edit({type:'connect',from:'seed',to:'goal'})).toThrow();
 expect(()=>edit({type:'connect',from:'middle',to:'seed'})).toThrow();
 task=edit({type:'connect',from:'middle',to:'goal'});
 expect(mtcTaskPath(task.root.params.mtc_task)).toEqual(['seed','middle','goal']);
 task=edit({type:'disconnect',from:'seed',to:'middle'});
 expect(task.root.params.mtc_task.edges).toEqual([{from:'middle',to:'goal'}]);
});

it('uses native and transfer planner readiness independently',()=>{
 const backend={connected:true,ready:true,mode:'planning',plan_ready:true,native_plan_ready:false};
 const args={backend,revision:1,dirty:false,validated:true,planOnly:true};
 expect(runBlockReason(args)).toBe('');
 expect(runBlockReason({...args,nativePlanOnly:true})).toBeTruthy();
 const nativeBackend={...backend,ready:false,plan_ready:false,native_plan_ready:true};
 expect(runBlockReason({...args,backend:nativeBackend,nativePlanOnly:true})).toBe('');
 expect(runBlockReason({...args,backend:nativeBackend,nativePlanOnly:true,transferPlanOnly:true})).toBeTruthy();
 expect(runBlockReason({...args,backend:{...nativeBackend,mode:'simulation'},nativePlanOnly:true})).toBe('');
 expect(runBlockReason({...args,backend:{...nativeBackend,mode:'simulation'},nativePlanOnly:true,transferPlanOnly:true})).toBeTruthy();
});

it('saves an object-relative TCP and editable keepout in a standard MoveTo stage',async()=>{
 render(<App/>);
 fireEvent.click(screen.getByRole('button',{name:'New MTC task'}));
 const dialog=screen.getByRole('dialog',{name:'New MTC task'});
 fireEvent.click(within(dialog).getByRole('button',{name:'Create draft'}));
 const library=screen.getByRole('complementary',{name:'Task and node library'});
 fireEvent.click(within(library).getByRole('button',{name:/FixedState/}));
 fireEvent.click(within(library).getByRole('button',{name:/MoveTo/}));
 const change=(label,value)=>fireEvent.change(screen.getByLabelText(label),{target:{value}});
 change('Goal source','scene');
 change('Reference collision object ID','fixture_one');
 change('Relative position (m) Y','-.38');
 fireEvent.click(screen.getByRole('button',{name:'Add keepout box'}));
 change('Box reference object ID','fixture_two');
 change('Box center (m) Z','.22');
 change('Box dimensions (m) X','.36');
 change('Previous stage',screen.getByRole('option',{name:'FixedState'}).value);
 fireEvent.click(screen.getByRole('button',{name:'Add connection'}));
 fireEvent.click(screen.getByRole('button',{name:'Save'}));
 await screen.findByText('r1');
 const graph=api.save.mock.calls[0][0].root.params.mtc_task;
 expect(graph.nodes[1]).toMatchObject({type:'MoveTo',params:{
  object:'fixture_one',xyz_m:[0,-.38,0],quaternion_xyzw:[0,0,0,1],solver:'ompl',
  keepouts:[{object:'fixture_two',xyz_m:[0,0,.22],size_m:[.36,.1,.1]}],
 }});
 expect(mtcTaskPlanProblem(graph)).toBe('');
 change('Relative rotation (quaternion) W','0');
 expect(screen.getByRole('button',{name:'Plan with MTC'})).toBeDisabled();
 fireEvent.click(screen.getByRole('button',{name:'Remove box'}));
 expect(screen.queryByLabelText('Box reference object ID')).not.toBeInTheDocument();
 change('Goal source','graspnet');
 expect(screen.queryByLabelText('Reference collision object ID')).not.toBeInTheDocument();
 expect(screen.getByLabelText('Vision target')).toBeVisible();
});
