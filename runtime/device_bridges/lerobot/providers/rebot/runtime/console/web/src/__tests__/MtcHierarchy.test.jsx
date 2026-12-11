import {fireEvent,render,screen,within} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import App from '../App';
import {api} from '../api';
import {MTC_TASK_STAGES,editMtcTask,mtcTaskCount,mtcTaskPlanProblem} from '../mtcTask';

const graph=()=>({group:'right_arm',nodes:[],edges:[],layout:{}});
const add=(spec,id,stageType,path=[])=>editMtcTask(spec,{type:'add',id,stageType,path});

it('edits, reorders, and removes nested branches with globally unique IDs and independent layouts',()=>{
 let spec=add(graph(),'alternatives','Alternatives');
 spec=add(spec,'serial','SerialContainer',['alternatives']);
 spec=add(spec,'seed','CurrentState',['alternatives','serial']);
 spec=add(spec,'other','MoveTo',['alternatives']);
 expect(mtcTaskCount(spec)).toBe(4);
 expect(()=>add(spec,'seed','MoveTo')).toThrow();
 expect(()=>editMtcTask(spec,{type:'connect',from:'serial',to:'other',path:['alternatives']})).toThrow();
 spec=editMtcTask(spec,{type:'reorder',id:'other',direction:-1,path:['alternatives']});
 expect(spec.nodes[0].children.nodes.map(node=>node.id)).toEqual(['other','serial']);
 spec=editMtcTask(spec,{type:'position',id:'seed',position:{x:120,y:50},path:['alternatives','serial']});
 expect(spec.nodes[0].children.nodes[1].children.layout.seed).toEqual({x:120,y:50});
 spec=editMtcTask(spec,{type:'remove',id:'serial',path:['alternatives']});
 expect(mtcTaskCount(spec)).toBe(2);
});

it('enforces one generator under ComputeIK and keeps incomplete drafts editable',()=>{
 let spec=add(graph(),'ik','ComputeIK');
 expect(mtcTaskPlanProblem(spec)).toBeTruthy();
 expect(()=>add(spec,'bad','MoveTo',['ik'])).toThrow();
 spec=add(spec,'pose','GeneratePose',['ik']);
 expect(()=>add(spec,'extra','GeneratePose',['ik'])).toThrow();
 expect(spec.nodes[0].children.nodes[0].params.monitor).toBe('');
 expect(mtcTaskPlanProblem(spec)).toBeTruthy();
});

it('validates global earlier monitor targets and reports deleted targets without rewriting authored IDs',()=>{
 let spec=add(graph(),'seed','CurrentState');
 spec=add(spec,'ik','ComputeIK');
 spec=add(spec,'pose','GeneratePose',['ik']);
 spec=editMtcTask(spec,{type:'connect',from:'seed',to:'ik'});
 spec=editMtcTask(spec,{type:'stage',id:'pose',params:{monitor:'seed'},path:['ik']});
 expect(mtcTaskPlanProblem(spec)).toBe('');
 const deleted=editMtcTask(spec,{type:'remove',id:'seed'});
 expect(deleted.nodes[0].children.nodes[0].params.monitor).toBe('seed');
 expect(mtcTaskPlanProblem(deleted)).toMatch(/monitor|모니터/i);
 const own=editMtcTask(spec,{type:'stage',id:'pose',params:{monitor:'ik'},path:['ik']});
 expect(mtcTaskPlanProblem(own)).toMatch(/monitor|모니터/i);
});

it('limits count recursively and stops hierarchy depth growth',()=>{
 let spec=graph();
 for(let i=0;i<48;i++)spec=add(spec,'n'+i,'CurrentState');
 expect(()=>add(spec,'extra','SerialContainer')).toThrow();
 spec=graph();let path=[];
 for(let i=0;i<7;i++){spec=add(spec,'level'+i,'SerialContainer',path);path.push('level'+i);}
 expect(mtcTaskCount(add(spec,'leaf','CurrentState',path))).toBe(8);
 expect(()=>add(spec,'too-deep','SerialContainer',path)).toThrow();
});

vi.mock('../api',async importOriginal=>({...await importOriginal(),api:{status:vi.fn(),catalog:vi.fn(),states:vi.fn(),trajectories:vi.fn(),tasks:vi.fn(),runs:vi.fn(),save:vi.fn()}}));
beforeEach(()=>{
 localStorage.clear();vi.clearAllMocks();
 global.ResizeObserver=class {observe(){} unobserve(){} disconnect(){}};
 api.status.mockResolvedValue({backend:{connected:true,mode:'planning',native_plan_ready:true},active_run:null});
 api.catalog.mockResolvedValue({nodes:[]});api.states.mockResolvedValue({states:[],available:true});
 api.trajectories.mockResolvedValue({trajectories:[],available:true});api.tasks.mockResolvedValue({tasks:[]});api.runs.mockResolvedValue({runs:[]});
 api.save.mockImplementation(async task=>({task,revision:1}));
});

it('navigates containers, edits real generator properties, saves hierarchy and returns using breadcrumbs',async()=>{
 render(<App/>);
 fireEvent.click(screen.getByRole('button',{name:'새 MTC 작업'}));
 fireEvent.click(within(screen.getByRole('dialog')).getByRole('button',{name:'초안 만들기'}));
 const library=within(screen.getByRole('complementary',{name:'작업과 노드 라이브러리'}));
 for(const type of ['CurrentState','GeneratePose','GenerateGraspPose','GeneratePlacePose','ComputeIK','ModifyPlanningScene','SerialContainer','Alternatives','Fallbacks','Merger'])expect(library.getByTitle(type)).toBeVisible();
 fireEvent.click(library.getByRole('button',{name:/^CurrentState /}));
 fireEvent.click(library.getByRole('button',{name:/^ComputeIK /}));
 fireEvent.click(within(screen.getByRole('complementary',{name:'MTC 단계 속성'})).getByRole('button',{name:'하위 단계 열기'}));
 expect(screen.getByRole('navigation',{name:'MTC 계층'})).toHaveTextContent('ComputeIK');
 expect(library.getByRole('button',{name:/^MoveTo /})).toBeDisabled();
 fireEvent.click(library.getByRole('button',{name:/^GeneratePose /}));
 fireEvent.change(screen.getByLabelText('목표 좌표계'),{target:{value:'base/link'}});
 fireEvent.change(screen.getByLabelText('목표 위치 (m) X'),{target:{value:'.3'}});
 const monitor=screen.getByLabelText('모니터 단계');
 fireEvent.change(monitor,{target:{value:within(monitor).getByRole('option',{name:/CurrentState/}).value}});
 fireEvent.click(screen.getByRole('button',{name:'저장'}));await screen.findByText('r1');
 const spec=api.save.mock.calls[0][0].root.params.mtc_task;
 expect(spec.nodes[1].children.nodes[0]).toMatchObject({type:'GeneratePose',params:{frame:'base/link',xyz_m:[.3,0,0],monitor:spec.nodes[0].id}});
 fireEvent.click(screen.getByRole('button',{name:'MTC 루트'}));
 expect(screen.getByRole('navigation',{name:'MTC 계층'})).not.toHaveTextContent('ComputeIK');
 expect(screen.getByRole('region',{name:'MTC 단계 캔버스'})).toHaveTextContent('ComputeIK');
});

it('offers every MTC stage in a blank BT task and creates a native child when selected',async()=>{
 render(<App/>);
 expect(screen.getByRole('region',{name:'트리 편집 캔버스'})).toBeVisible();
 for(const type of Object.keys(MTC_TASK_STAGES))expect(screen.getByTitle(type)).toBeEnabled();
 fireEvent.click(screen.getByRole('button',{name:/^GeneratePlacePose /}));
 expect(screen.getByRole('region',{name:'MTC 단계 캔버스'})).toBeVisible();
 expect(screen.getByLabelText('충돌 객체 ID')).toBeVisible();
 const draft=JSON.parse(localStorage.getItem('rebot-console-draft-v1')).task;
 expect(draft.root.type).toBe('Sequence');
 expect(draft.root.children[0]).toMatchObject({type:'MtcTask',params:{mtc_task:{nodes:[{type:'GeneratePlacePose'}]}}});
 fireEvent.click(screen.getByRole('button',{name:'저장'}));await screen.findByText('r1');
 expect(screen.getByRole('button',{name:'MTC 계획'})).toBeDisabled();
});

const createInApp=()=>{
 fireEvent.click(screen.getByRole('button',{name:'새 MTC 작업'}));
 fireEvent.click(within(screen.getByRole('dialog')).getByRole('button',{name:'초안 만들기'}));
};
const addUi=type=>fireEvent.click(screen.getByTitle(type));
const changeUi=(label,value)=>fireEvent.change(screen.getByLabelText(label),{target:{value:String(value)}});
const draftSpec=()=>JSON.parse(localStorage.getItem('rebot-console-draft-v1')).task.root.params.mtc_task;
const inspector=()=>within(screen.getByRole('complementary',{name:'MTC 단계 속성'}));

it('edits grasp, placement, IK, scene operations and motion group parameters entirely through fields',async()=>{
 render(<App/>);createInApp();addUi('CurrentState');
 const seed=draftSpec().nodes[0].id;
 addUi('GenerateGraspPose');
 for(const [label,value] of [['모니터 단계',seed],['충돌 객체 ID','sample'],['엔드 이펙터','left_gripper'],['파지 전 자세 (SRDF)','open'],['파지 자세 (SRDF)','closed'],['각도 간격 (rad)',1.2]])changeUi(label,value);
 expect(draftSpec().nodes.at(-1).params).toEqual({monitor:seed,object:'sample',eef:'left_gripper',pregrasp:'open',grasp:'closed',angle_delta:1.2});
 addUi('GeneratePlacePose');
 for(const [label,value] of [['모니터 단계',seed],['충돌 객체 ID','sample'],['목표 좌표계','base/link'],['목표 위치 (m) Y',.5],['목표 회전 (쿼터니언) Z',1],['목표 회전 (쿼터니언) W',0]])changeUi(label,value);
 expect(draftSpec().nodes.at(-1).params).toEqual({monitor:seed,object:'sample',frame:'base/link',xyz_m:[0,.5,0],quaternion_xyzw:[0,0,1,0]});
 addUi('ComputeIK');
 for(const [label,value] of [['엔드 이펙터','left_gripper'],['IK 계획 그룹','left_arm'],['IK 프레임','left_tcp'],['최대 IK 해 수',24],['최소 IK 해 간격',.05],['IK 제한 시간 (초)',3]])changeUi(label,value);
 expect(draftSpec().nodes.at(-1).params).toEqual({group:'left_arm',eef:'left_gripper',ik_frame:'left_tcp',max_solutions:24,min_solution_distance:.05,timeout:3});
 addUi('ModifyPlanningScene');changeUi('충돌 객체 ID','sample');changeUi('부착 링크','left_tcp');
 expect(draftSpec().nodes.at(-1).params).toMatchObject({operation:'attach',object:'sample',link:'left_tcp'});
 changeUi('장면 변경 작업','detach');expect(screen.getByLabelText('부착 링크')).toHaveValue('left_tcp');
 changeUi('장면 변경 작업','allow_collision');
 fireEvent.click(screen.getByRole('button',{name:'충돌 링크 추가'}));changeUi('충돌 링크 1','left_finger');
 fireEvent.click(screen.getByRole('button',{name:'충돌 링크 추가'}));changeUi('충돌 링크 2','right_finger');
 fireEvent.click(screen.getByRole('button',{name:'링크 삭제 1'}));
 changeUi('장면 변경 작업','forbid_collision');
 expect(draftSpec().nodes.at(-1).params).toEqual({operation:'forbid_collision',object:'sample',link:'left_tcp',links:['right_finger']});
 for(const type of ['MoveTo','MoveRelative','Connect']){
  addUi(type);changeUi('단계 계획 그룹','left_gripper');expect(draftSpec().nodes.at(-1).params.group).toBe('left_gripper');
  changeUi('단계 계획 그룹','both_arms');expect(draftSpec().nodes.at(-1).params.group).toBe('both_arms');
  if(type==='MoveTo'){
   changeUi('목표 출처','scene');expect(draftSpec().nodes.at(-1).params.group).toBe('both_arms');
   changeUi('목표 출처','graspnet');expect(draftSpec().nodes.at(-1).params.group).toBe('both_arms');
   changeUi('목표 출처','srdf');expect(draftSpec().nodes.at(-1).params.group).toBe('both_arms');
  }
  changeUi('단계 계획 그룹','');expect(draftSpec().nodes.at(-1).params).not.toHaveProperty('group');
 }
 fireEvent.click(screen.getByRole('button',{name:'저장'}));await screen.findByText('r1');
 expect(api.save.mock.calls.at(-1)[0].root.params.mtc_task).toEqual(draftSpec());
});

it.each(['Alternatives','Fallbacks','Merger'])('edits %s branch priority, nested serial edges and recursive deletion with Undo',async type=>{
 render(<App/>);createInApp();addUi(type);
 fireEvent.click(inspector().getByRole('button',{name:'하위 단계 열기'}));
 addUi('SerialContainer');changeUi('단계 이름','First branch');
 fireEvent.click(inspector().getByRole('button',{name:'하위 단계 열기'}));
 addUi('MoveTo');changeUi('단계 이름','Open gripper');changeUi('단계 계획 그룹','right_gripper');changeUi('목표 자세 (SRDF)','open');
 const first=draftSpec().nodes[0].children.nodes[0].children.nodes[0].id;
 addUi('MoveRelative');changeUi('이전 단계',first);fireEvent.click(screen.getByRole('button',{name:'연결 추가'}));
 const serial=draftSpec().nodes[0].children.nodes[0];
 expect(serial.children.edges).toEqual([{from:first,to:serial.children.nodes[1].id}]);
 fireEvent.click(within(screen.getByRole('navigation',{name:'MTC 계층'})).getByRole('button',{name:type}));
 addUi('MoveTo');changeUi('단계 이름','Second branch');
 expect(screen.queryByLabelText('이전 단계')).not.toBeInTheDocument();
 fireEvent.click(screen.getByRole('button',{name:'분기 위로'}));
 expect(draftSpec().nodes[0].children.nodes.map(node=>node.name)).toEqual(['Second branch','First branch']);
 fireEvent.click(screen.getByRole('button',{name:'분기 아래로'}));
 expect(draftSpec().nodes[0].children.nodes.map(node=>node.name)).toEqual(['First branch','Second branch']);
 fireEvent.click(screen.getByRole('button',{name:'MTC 루트'}));
 fireEvent.click(within(screen.getByRole('region',{name:'MTC 단계 캔버스'})).getByText(type,{selector:'strong'}));
 fireEvent.click(screen.getByRole('button',{name:'단계 삭제'}));expect(draftSpec().nodes).toHaveLength(0);
 fireEvent.click(screen.getByRole('button',{name:'실행 취소'}));expect(mtcTaskCount(draftSpec())).toBe(5);
 fireEvent.click(screen.getByRole('button',{name:'저장'}));await screen.findByText('r1');
 expect(api.save.mock.calls.at(-1)[0].root.params.mtc_task).toEqual(draftSpec());
});
