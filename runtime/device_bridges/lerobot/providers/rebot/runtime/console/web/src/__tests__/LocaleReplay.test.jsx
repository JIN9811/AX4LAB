import React,{StrictMode} from 'react';
import {beforeEach,it,expect,vi} from 'vitest';
import {act,render,screen,fireEvent,waitFor} from '@testing-library/react';
import App from '../App';
import ConnectorModal from '../components/ConnectorModal';
import {createNode} from '../model';
import {api} from '../api';
// Isolate API responses: these tests cannot connect to or move a robot.
vi.mock('../api',async original=>({...await original(),api:{status:vi.fn(),catalog:vi.fn(),states:vi.fn(),trajectories:vi.fn(),connector:vi.fn(),teachingStatus:vi.fn(),capturePose:vi.fn(),recordTrajectory:vi.fn(),tasks:vi.fn(),runs:vi.fn(),task:vi.fn(),save:vi.fn(),validate:vi.fn(),start:vi.fn(),cancel:vi.fn()}}));
const task={schema_version:1,id:'task-keep',name:'내 실제 작업',description:'사용자 설명',root:{id:'root',type:'Sequence',label:'내 순서',params:{},children:[{id:'replay-keep',type:'ReplayTrajectory',label:'사용자 궤적',params:{trajectory:'record-a',speed:0.5},children:[]}]},layout:{root:{x:12,y:34}}};
beforeEach(()=>{
 localStorage.clear();vi.clearAllMocks();
 global.ResizeObserver=class {observe(){} unobserve(){} disconnect(){}};
 api.status.mockResolvedValue({backend:{connected:true,ready:true,mode:'simulation',message:''},active_run:null});
 api.catalog.mockResolvedValue({nodes:[{type:'ReplayTrajectory',defaults:{trajectory:'',speed:1}}]});
 api.states.mockResolvedValue({states:[],available:true,message:''});
 api.trajectories.mockResolvedValue({trajectories:[{id:'record-a',name:'사용자 녹화',arm:'both',duration_s:4.5,samples:120}],available:true,message:''});
 api.tasks.mockResolvedValue({tasks:[{id:task.id,name:task.name,revision:7}]});api.runs.mockResolvedValue({runs:[]});
 localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task,revision:7,saved:JSON.stringify(task)}));
});
it('switches the editor language without changing task edits, identity, revision, or undo history',async()=>{
 api.tasks.mockResolvedValue({tasks:[{id:task.id,name:task.name,revision:7},{id:'transfer',name:'시편 이송 · 테이블 → UTM',revision:6}]});
 const first=render(<App/>);
 await screen.findByRole('button',{name:'Save'});
 expect(await screen.findByText('Specimen transfer · Table → UTM')).toBeVisible();
 fireEvent.change(screen.getByRole('textbox',{name:'Task name'}),{target:{value:'수정한 사용자 작업'}});
 fireEvent.click(screen.getByRole('button',{name:'KO'}));
 expect(screen.getByRole('button',{name:'저장'})).toBeVisible();
 expect(document.documentElement.lang).toBe('ko');
 expect(screen.getByText('시편 이송 · 테이블 → UTM')).toBeVisible();
 expect(screen.getByRole('textbox',{name:'작업 이름'})).toHaveValue('수정한 사용자 작업');
 expect(screen.getByRole('button',{name:'실행 취소'})).toBeEnabled();
 const draft=JSON.parse(localStorage.getItem('rebot-console-draft-v1'));
 expect(draft.revision).toBe(7);expect(draft.task.id).toBe('task-keep');
 expect(draft.task.root).toEqual(task.root);expect(draft.task.layout).toEqual(task.layout);
 first.unmount();render(<App/>);
 expect(await screen.findByRole('button',{name:'KO',pressed:true})).toBeVisible();
 fireEvent.click(screen.getByRole('button',{name:'EN'}));
 expect(document.documentElement.lang).toBe('en');
 expect(localStorage.getItem('ax4lab-console-locale-v1')).toBe('en');
 expect(await screen.findByRole('button',{name:'Save'})).toBeVisible();
 expect(screen.getByRole('textbox',{name:'Task name'})).toHaveValue('수정한 사용자 작업');
 expect(api.start).not.toHaveBeenCalled();
});
it('localizes the node library and canvas tools when switching to Korean',async()=>{
 render(<App/>);
 await screen.findByRole('button',{name:/^Motion/});
 fireEvent.click(screen.getByRole('button',{name:'KO'}));
 expect(screen.getByRole('button',{name:/^동작/,expanded:true})).toBeVisible();
 expect(screen.getByRole('button',{name:'여러 노드 선택'})).toBeVisible();
});
it.each(['KO','EN'])('keeps the selected task and revision when starting from %s',async lang=>{
 const held={...task,id:'held',name:'시편을 쥔 왼팔 복귀',root:{...task.root,children:[
  {id:'via',type:'MoveTo',label:'교시한 경유 자세',params:{state:'specimen_clearance',group:'left_arm'},children:[]}
 ]}};
 api.tasks.mockResolvedValue({tasks:[{id:held.id,name:held.name,revision:1},{id:task.id,name:task.name,revision:7}]});
 api.task.mockResolvedValueOnce({task:held,revision:1}).mockResolvedValueOnce({task,revision:7});
 api.start.mockResolvedValue({id:'mock',task_id:task.id,revision:7,status:'RUNNING'});
 render(<App/>);
 fireEvent.click(await screen.findByText('Left arm · Return holding specimen'));
 expect(await screen.findByText('Missing saved pose: specimen_clearance')).toBeVisible();
 fireEvent.click(screen.getByRole('button',{name:'KO'}));
 expect(screen.getByText('저장 자세 없음: specimen_clearance')).toBeVisible();
 fireEvent.click(screen.getByRole('button',{name:/내 실제 작업/}));
 await waitFor(()=>expect(screen.queryByText('저장 자세 없음: specimen_clearance')).not.toBeInTheDocument());
 if(lang==='EN')fireEvent.click(screen.getByRole('button',{name:'EN'}));
 fireEvent.click(screen.getByRole('button',{name:lang==='KO'?'동작 모의 실행':'Simulate'}));
 await waitFor(()=>expect(api.start).toHaveBeenCalledWith(task.id,7,'simulation'));
 expect(api.save).not.toHaveBeenCalled();
});
it('exposes replay recordings and speed limits with actionable validation',async()=>{
 render(<App/>);

 fireEvent.click(screen.getByRole('button',{name:/1\s*사용자 궤적/}));
 const selector=screen.getByRole('combobox',{name:'Recording'});
 await waitFor(()=>expect(selector).toHaveTextContent('사용자 녹화'));
 expect(selector).toHaveValue('record-a');
 const speed=screen.getByRole('spinbutton',{name:'Playback speed'});
 expect(speed).toHaveAttribute('min','0.1');expect(speed).toHaveAttribute('max','1');
 fireEvent.change(speed,{target:{value:'1.1'}});
 expect(speed).toBeInvalid();expect(screen.getByRole('alert')).toHaveTextContent('0.1');
 fireEvent.change(speed,{target:{value:'0.5'}});
 fireEvent.change(selector,{target:{value:''}});
 expect(screen.getByRole('alert')).toHaveTextContent('Select a recording');
 expect(api.start).not.toHaveBeenCalled();
});
it('creates replay leaves with the backend parameter contract',()=>{
 const node=createNode('ReplayTrajectory');
 expect(node.params).toEqual({trajectory:'',speed:1});expect(node.children).toEqual([]);
});
it('opens independent connector controls, saves measured poses, and only records on explicit request',async()=>{
 api.connector.mockResolvedValue({api_version:1,id:'ros2_moveit',label:'ROS 2 / MoveIt',transport:'ros2',mode:'planning',ros_domain:17,connected:true,ready:true,capabilities:{workflow:true,stored_poses:true,trajectory_replay:true,pose_capture:true,trajectory_recording:true}});
 api.teachingStatus.mockResolvedValue({available:true,recording:false,id:'',name:'',arm:'both',samples:0,duration_s:0,message:''});
 api.capturePose.mockResolvedValue({success:true,message:'Pose saved.'});
 api.recordTrajectory.mockResolvedValue({success:true,message:'Recording started.'});
 render(<App/>);
 fireEvent.click(screen.getByRole('button',{name:'Connection'}));
 const dialog=await screen.findByRole('dialog',{name:'Connection'});
 expect(dialog).toHaveTextContent('ROS 2 / MoveIt');expect(dialog).toHaveTextContent('17');
 const pose=await screen.findByRole('button',{name:'Save current pose'});await waitFor(()=>expect(pose).toBeDisabled());
 fireEvent.change(screen.getByRole('textbox',{name:'Pose name'}),{target:{value:'내 자세'}});
 fireEvent.click(pose);
 await waitFor(()=>expect(api.capturePose).toHaveBeenCalledWith({name:'내 자세',arm:'both'}));
 expect(api.recordTrajectory).not.toHaveBeenCalled();
 fireEvent.change(screen.getByRole('textbox',{name:'Recording name'}),{target:{value:'내 기록'}});
 fireEvent.click(screen.getByRole('button',{name:'Start recording'}));
 await waitFor(()=>expect(api.recordTrajectory).toHaveBeenCalledWith({action:'start',name:'내 기록',arm:'both'}));
 expect(api.start).not.toHaveBeenCalled();
});
it('keeps recording stop and cancel available when connector capabilities are temporarily unavailable',async()=>{
 api.connector.mockResolvedValue({api_version:1,id:'ros2_moveit',label:'ROS 2 / MoveIt',transport:'ros2',mode:'planning',ros_domain:17,connected:false,ready:false,capabilities:{workflow:true,stored_poses:false,trajectory_replay:false,pose_capture:false,trajectory_recording:false}});
 api.teachingStatus.mockResolvedValue({available:true,recording:true,id:'rec-1',name:'녹화 중',arm:'both',samples:40,duration_s:2,message:''});
 render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Connection'}));
 await waitFor(()=>expect(screen.getByRole('button',{name:'Stop and save'})).toBeEnabled());
 expect(screen.getByRole('button',{name:'Discard recording'})).toBeEnabled();
 expect(screen.getByRole('button',{name:'Save current pose'})).toBeDisabled();
 expect(api.recordTrajectory).not.toHaveBeenCalled();
});
it('retains unavailable recorded IDs so stale lists cannot silently change a task',async()=>{
 api.trajectories.mockResolvedValue({trajectories:[],available:true,message:''});
 render(<App/>);
 fireEvent.click(screen.getByRole('button',{name:/1\s*사용자 궤적/}));
 await waitFor(()=>expect(screen.getByRole('alert')).toHaveTextContent('The selected recording is unavailable.'));
 expect(screen.getByRole('combobox',{name:'Recording'})).toHaveValue('record-a');
 expect(JSON.parse(localStorage.getItem('rebot-console-draft-v1')).task.root.children[0].params.trajectory).toBe('record-a');
});
it('keeps pose capture independent of the BT runtime and recording status when its own capability is available',async()=>{
 api.connector.mockResolvedValue({api_version:1,id:'ros2_moveit',label:'ROS 2 / MoveIt',transport:'ros2',mode:'planning',ros_domain:17,connected:false,ready:false,capabilities:{workflow:false,stored_poses:true,trajectory_replay:false,pose_capture:true,trajectory_recording:false}});
 api.teachingStatus.mockResolvedValue({available:false,recording:false,id:'',name:'',arm:'both',samples:0,duration_s:0,message:'Recording status unavailable or stale.'});
 render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Connection'}));
 fireEvent.change(await screen.findByRole('textbox',{name:'Pose name'}),{target:{value:'독립 자세'}});
 await waitFor(()=>expect(screen.getByRole('button',{name:'Save current pose'})).toBeEnabled());
 expect(screen.getByRole('button',{name:'Start recording'})).toBeDisabled();
 expect(api.capturePose).not.toHaveBeenCalled();
});

it('keeps one connector polling loop after StrictMode restarts an effect',async()=>{
 vi.useFakeTimers();
 try {
  api.connector.mockResolvedValue({api_version:1,id:'bt_simulation',label:'BT Simulation',transport:'ros2',mode:'simulation',ros_domain:17,connected:true,ready:true,capabilities:{workflow:true,stored_poses:false,trajectory_replay:false,pose_capture:false,trajectory_recording:false}});
  api.teachingStatus.mockResolvedValue({available:false,recording:false,samples:0,duration_s:0,message:''});
  const rendered=render(<StrictMode><ConnectorModal onClose={()=>{}}/></StrictMode>);
  await act(async()=>{});const initialCalls=api.connector.mock.calls.length;
  await act(async()=>{vi.advanceTimersByTime(1000);});
  expect(api.connector).toHaveBeenCalledTimes(initialCalls+1);
  rendered.unmount();
 } finally {vi.useRealTimers();}
});

it('retains known recording on unavailable status and clears it only after an explicit stop acknowledgement',async()=>{
 vi.useFakeTimers();
 try {
  api.connector.mockResolvedValue({label:'ROS 2 / MoveIt',capabilities:{trajectory_recording:true}});
  api.teachingStatus.mockResolvedValueOnce({available:true,recording:true,name:'보존할 기록',samples:20,duration_s:1}).mockResolvedValue({available:false,recording:false,message:'Recording status unavailable or stale.'});
  api.recordTrajectory.mockResolvedValue({success:true,recording:false,message:'Recording saved.'});
  const rendered=render(<ConnectorModal onClose={()=>{}}/>);
  await act(async()=>{});
  expect(screen.getByRole('button',{name:'Stop and save'})).toBeEnabled();
  await act(async()=>{vi.advanceTimersByTime(1000);});
  expect(screen.getByRole('button',{name:'Stop and save'})).toBeEnabled();
  expect(screen.getByText('보존할 기록')).toBeVisible();
  await act(async()=>{fireEvent.click(screen.getByRole('button',{name:'Stop and save'}));});
  expect(api.recordTrajectory).toHaveBeenCalledExactlyOnceWith({action:'stop'});
  expect(screen.getByRole('button',{name:'Start recording'})).toBeDisabled();
  rendered.unmount();
 } finally {vi.useRealTimers();}
});

it('shows capture failure without retrying or losing the entered pose name',async()=>{
 api.connector.mockResolvedValue({label:'ROS 2 / MoveIt',capabilities:{pose_capture:true}});
 api.teachingStatus.mockResolvedValue({available:false,recording:false});
 api.capturePose.mockRejectedValue(new Error('Capture acknowledgement unavailable; inspect capture status and saved items before retrying.'));
 render(<ConnectorModal onClose={()=>{}}/>);
 fireEvent.change(screen.getByRole('textbox',{name:'Pose name'}),{target:{value:'내 자세'}});
 await waitFor(()=>expect(screen.getByRole('button',{name:'Save current pose'})).toBeEnabled());
 fireEvent.click(screen.getByRole('button',{name:'Save current pose'}));
 expect(await screen.findByRole('alert')).toHaveTextContent('acknowledgement');
 expect(screen.getByRole('textbox',{name:'Pose name'})).toHaveValue('내 자세');
 expect(api.capturePose).toHaveBeenCalledTimes(1);
});
