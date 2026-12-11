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
 fireEvent.click(screen.getByRole('button',{name:'새 MTC 작업'}));
 const dialog=screen.getByRole('dialog',{name:'새 MTC 작업'});
 fireEvent.change(within(dialog).getByLabelText('작업 이름'),{target:{value:'MTC graph test'}});
 fireEvent.click(within(dialog).getByRole('button',{name:'초안 만들기'}));
 expect(screen.getByRole('region',{name:'MTC 단계 캔버스'})).toBeVisible();
 fireEvent.click(screen.getByRole('button',{name:'저장'}));
 expect(await screen.findByText('r1')).toBeVisible();
 expect(screen.getByRole('button',{name:'연결'})).toHaveAttribute('title','계획 준비됨');
 expect(api.save.mock.calls[0][0].root).toMatchObject({type:'MtcTask',children:[],params:{mtc_task:{group:'right_arm',nodes:[],edges:[],layout:{}}}});
 expect(screen.getByRole('button',{name:'MTC 계획'})).toBeDisabled();

 const library=screen.getByRole('complementary',{name:'작업과 노드 라이브러리'});
 for(const type of ['FixedState','MoveTo','MoveRelative','Connect']) expect(within(library).getByRole('button',{name:new RegExp(type)})).toBeVisible();
 fireEvent.click(within(library).getByRole('button',{name:/FixedState/}));
 fireEvent.click(within(library).getByRole('button',{name:/MoveTo/}));
 fireEvent.change(screen.getByLabelText('목표 자세 (SRDF)'),{target:{value:'seeed_demo'}});
 fireEvent.change(screen.getByLabelText('이전 단계'),{target:{value:screen.getByRole('option',{name:'FixedState'}).value}});
 fireEvent.click(screen.getByRole('button',{name:'연결 추가'}));
 fireEvent.click(screen.getByRole('button',{name:'단계 삭제'}));
 expect(screen.queryByLabelText('목표 자세 (SRDF)')).not.toBeInTheDocument();
 fireEvent.click(screen.getByRole('button',{name:'실행 취소'}));
 fireEvent.click(screen.getByRole('button',{name:'저장'}));
 await screen.findByText('r1');
 const {nodes,edges}=api.save.mock.calls[1][0].root.params.mtc_task;
 expect(nodes.map(({type,params})=>[type,params])).toEqual([['FixedState',{state:'current'}],['MoveTo',{pose:'seeed_demo',solver:'joint'}]]);
 expect(edges).toEqual([{from:nodes[0].id,to:nodes[1].id}]);
 expect(screen.getByRole('button',{name:'MTC 계획'})).toBeEnabled();
});

it.each([
 ['GraspNet','graspnet'],
 ['YOLO OBB','yolo_obb'],
 ['YOLO + FoundationPose','yolo_foundationpose'],
])('creates and saves a standalone %s approach graph',async(label,backend)=>{
 render(<App/>);
 fireEvent.click(screen.getByRole('button',{name:'새 MTC 작업'}));
 const dialog=screen.getByRole('dialog',{name:'새 MTC 작업'});
 const preset=within(dialog).getByLabelText('작업 템플릿');
 expect(preset.selectedOptions[0]).toHaveTextContent('빈 작업');
 fireEvent.change(preset,{target:{value:backend}});
 expect(preset.selectedOptions[0]).toHaveTextContent(label);
 fireEvent.click(within(dialog).getByRole('button',{name:'초안 만들기'}));
 fireEvent.click(screen.getByRole('button',{name:'저장'}));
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
 expect(screen.getByRole('button',{name:'MTC 계획'})).toBeEnabled();
});

it('edits and changes a MoveTo goal source without changing the graph identity',async()=>{
 render(<App/>);
 fireEvent.click(screen.getByRole('button',{name:'새 MTC 작업'}));
 const dialog=screen.getByRole('dialog',{name:'새 MTC 작업'});
 fireEvent.change(within(dialog).getByLabelText('작업 템플릿'),{target:{value:'yolo_obb'}});
 fireEvent.click(within(dialog).getByRole('button',{name:'초안 만들기'}));
 fireEvent.click(screen.getByRole('button',{name:'저장'}));
 await screen.findByText('r1');
 const before=api.save.mock.calls[0][0].root.params.mtc_task;

 const canvas=screen.getByRole('region',{name:'MTC 단계 캔버스'});
 fireEvent.click(within(canvas).getByText('파지 자세',{selector:'strong'}));
 fireEvent.change(screen.getByLabelText('계획할 팔'),{target:{value:'left_arm'}});
 fireEvent.change(screen.getByLabelText('비전 목표'),{target:{value:'pregrasp'}});
 fireEvent.change(screen.getByLabelText('솔버'),{target:{value:'ompl'}});
 fireEvent.change(screen.getByLabelText('목표 출처'),{target:{value:'yolo_foundationpose'}});
 fireEvent.click(screen.getByRole('button',{name:'저장'}));
 await screen.findByText('r1');
 expect(api.save.mock.calls[1][0].root.params.mtc_task.nodes[2].params).toEqual({
  backend:'yolo_foundationpose',target:'pregrasp',solver:'ompl',
 });
 expect(screen.getByRole('button',{name:'MTC 계획'})).toBeDisabled();
 expect(screen.getByText('MTC 그래프에서는 비전 인식 백엔드를 하나만 사용하세요.')).toBeVisible();
 fireEvent.change(screen.getByLabelText('목표 출처'),{target:{value:'srdf'}});
 fireEvent.change(screen.getByLabelText('목표 자세 (SRDF)'),{target:{value:'seeed_demo'}});
 fireEvent.click(screen.getByRole('button',{name:'저장'}));
 await screen.findByText('r1');

 expect(api.save.mock.calls[2][0].root.params.mtc_task).toEqual({
  ...before,group:'left_arm',nodes:[...before.nodes.slice(0,2),{...before.nodes[2],params:{pose:'seeed_demo',solver:'ompl'}}],
 });
 expect(screen.getByRole('button',{name:'MTC 계획'})).toBeEnabled();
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
 fireEvent.click(screen.getByRole('button',{name:'새 MTC 작업'}));
 const dialog=screen.getByRole('dialog',{name:'새 MTC 작업'});
 fireEvent.click(within(dialog).getByRole('button',{name:'초안 만들기'}));
 const library=screen.getByRole('complementary',{name:'작업과 노드 라이브러리'});
 fireEvent.click(within(library).getByRole('button',{name:/FixedState/}));
 fireEvent.click(within(library).getByRole('button',{name:/MoveTo/}));
 const change=(label,value)=>fireEvent.change(screen.getByLabelText(label),{target:{value}});
 change('목표 출처','scene');
 change('기준 충돌 객체 ID','fixture_one');
 change('상대 위치 (m) Y','-.38');
 fireEvent.click(screen.getByRole('button',{name:'접근 금지 상자 추가'}));
 change('상자 기준 충돌 객체 ID','fixture_two');
 change('상자 중심 (m) Z','.22');
 change('상자 크기 (m) X','.36');
 change('이전 단계',screen.getByRole('option',{name:'FixedState'}).value);
 fireEvent.click(screen.getByRole('button',{name:'연결 추가'}));
 fireEvent.click(screen.getByRole('button',{name:'저장'}));
 await screen.findByText('r1');
 const graph=api.save.mock.calls[0][0].root.params.mtc_task;
 expect(graph.nodes[1]).toMatchObject({type:'MoveTo',params:{
  object:'fixture_one',xyz_m:[0,-.38,0],quaternion_xyzw:[0,0,0,1],solver:'ompl',
  keepouts:[{object:'fixture_two',xyz_m:[0,0,.22],size_m:[.36,.1,.1]}],
 }});
 expect(mtcTaskPlanProblem(graph)).toBe('');
 change('상대 회전 (쿼터니언) W','0');
 expect(screen.getByRole('button',{name:'MTC 계획'})).toBeDisabled();
 fireEvent.click(screen.getByRole('button',{name:'상자 삭제'}));
 expect(screen.queryByLabelText('상자 기준 충돌 객체 ID')).not.toBeInTheDocument();
 change('목표 출처','graspnet');
 expect(screen.queryByLabelText('기준 충돌 객체 ID')).not.toBeInTheDocument();
 expect(screen.getByLabelText('비전 목표')).toBeVisible();
});
