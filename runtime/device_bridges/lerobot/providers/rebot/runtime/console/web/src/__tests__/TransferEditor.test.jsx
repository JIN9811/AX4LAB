import {fireEvent,render,screen,within,waitFor} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import App from '../App';
import {api} from '../api';
import {createFaceTransferSpec} from '../mtcSpec';
import MtcTaskCanvas from '../components/MtcTaskCanvas';

const updateInternals=vi.hoisted(()=>vi.fn());
vi.mock('@xyflow/react',async original=>({...await original(),useUpdateNodeInternals:()=>updateInternals}));
vi.mock('../api',async importOriginal=>({...await importOriginal(),api:Object.fromEntries(['status','catalog','states','trajectories','tasks','runs','task','save','start','transferGraph','transferStatus'].map(k=>[k,vi.fn()]))}));
const types=['Sequence','Fallback','Repeat','Retry','MoveTo','GraspModel','GraspDetect','MtcMerge','MtcTransfer','MtcTask','GraspCandidate','ReplayTrajectory','Gripper','Wait'];
const task={schema_version:1,id:'transfer',name:'Transfer',description:'',layout:{},root:{id:'transfer',type:'MtcTransfer',label:'테이블 → UTM',params:{arm:'auto',source:'table',destination:'utm_platen',operation:'run',mtc:createFaceTransferSpec(x=>x)},children:[]}};
const data=()=>JSON.parse(localStorage.getItem('rebot-console-draft-v1')).task;
const mount=initial=>{localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task:initial,revision:5,saved:JSON.stringify(initial)}));render(<App/>);};
const canvas=()=>within(screen.getByRole('region',{name:'MTC 단계 캔버스'}));
const clickNode=name=>fireEvent.click(canvas().getByText(name,{selector:'strong'}));
const click=name=>fireEvent.click(screen.getByRole('button',{name,exact:true}));
beforeEach(()=>{
 localStorage.clear();vi.resetAllMocks();window.history.replaceState(null,'','/');
 global.ResizeObserver=class {observe(){} unobserve(){} disconnect(){}};
 api.status.mockResolvedValue({backend:{connected:true,ready:false,native_plan_ready:true,plan_ready:true,mode:'planning'},active_run:null});
 api.catalog.mockResolvedValue({nodes:types.map(type=>({type}))});api.states.mockResolvedValue({states:[],available:true});
 api.trajectories.mockResolvedValue({trajectories:[],available:true});api.runs.mockResolvedValue({runs:[]});api.tasks.mockResolvedValue({tasks:[]});
 api.transferGraph.mockResolvedValue({editable:createFaceTransferSpec(x=>x)});api.transferStatus.mockResolvedValue({available:false});
 api.save.mockImplementation(async task=>({task,revision:6}));
});
it('opens the authored branch in the shared canvas without generated containers or data migration',async()=>{
 mount(task);await screen.findByTitle('Wait');
 expect(canvas().getByText('접근 준비',{selector:'strong'})).toBeInTheDocument();
 expect(canvas().getByText('홈 복귀',{selector:'strong'})).toBeInTheDocument();
 expect(canvas().queryByText('FixedState')).toBeNull();expect(canvas().queryByText('Specimen face candidates')).toBeNull();
 expect(screen.getByRole('navigation',{name:'MTC 계층'})).toHaveTextContent('UTM 시편 이송');
 expect(data()).toEqual(task);expect(api.save).not.toHaveBeenCalled();
 click('작업 트리');click('MTC 단계 편집');expect(data()).toEqual(task);
});
it('inserts a library node after the selected transfer step, removes it and undoes without an outer task',async()=>{
 mount(task);await screen.findByTitle('Wait');clickNode('파지 자세');
 click('MoveTo 노드 추가');click('경로 목표 이동 · MoveTo');
 expect(data().root.type).toBe('MtcTransfer');expect(data().root.children).toEqual([]);
 expect(data().root.params.mtc.branches[0].stages).toHaveLength(14);
 expect(data().root.params.mtc.branches[0].stages[2].target).toBe('pregrasp');
 fireEvent.change(screen.getByRole('combobox',{name:'목표'}),{target:{value:'open'}});
 expect(data().root.params.mtc.branches[0].stages[2]).toMatchObject({target:'open',solver:'joint'});
 click('단계 삭제');expect(data()).toEqual(task);
 click('실행 취소');expect(data().root.params.mtc.branches[0].stages).toHaveLength(14);
 expect(api.start).not.toHaveBeenCalled();
});
it('reorders from a common connection control, preserving run mode and unrelated fields',async()=>{
 mount(task);await screen.findByTitle('Wait');clickNode('홈 복귀');
 fireEvent.change(screen.getByRole('combobox',{name:'이전 단계'}),{target:{value:'utm-open'}});click('연결 추가');
 const steps=data().root.params.mtc.branches[0].stages;
 expect(steps[steps.findIndex(n=>n.id==='utm-open')+1].id).toBe('utm-home');
 expect(data().root.params.operation).toBe('run');expect(data().root.params.arm).toBe('auto');
 click('실행 취소');expect(data()).toEqual(task);
});
it('adds a branch at the candidate level and a scene node inside it via the same library',async()=>{
 mount(task);await screen.findByTitle('Wait');click('MTC 루트');
 click('순서 실행 노드 추가');click('경로 순서 · SerialContainer');
 expect(data().root.params.mtc.branches).toHaveLength(2);
 click('하위 단계 열기');click('ModifyPlanningScene 노드 추가');
 expect(data().root.params.mtc.branches[1].stages[0]).toMatchObject({action:'attach'});
 expect(data().root.params.mtc.branches[0]).toEqual(task.root.params.mtc.branches[0]);
});
it('disables unsupported inner formats and still allows them after returning to the task tree',async()=>{
 mount(task);await screen.findByTitle('Wait');
 expect(screen.getByRole('button',{name:'Connect 노드 추가'})).toBeDisabled();
 expect(screen.getByTitle('Wait')).toBeDisabled();
 click('작업 트리');expect(screen.getByRole('button',{name:'Connect 노드 추가'})).toBeEnabled();expect(screen.getByTitle('Wait')).toBeEnabled();
 expect(data()).toEqual(task);
});
it('keeps the shared editor for a nested transfer and saves the original storage type',async()=>{
 const nested={...task,root:{id:'outer',type:'Sequence',label:'Sequence',params:{},children:[task.root]}};
 mount(nested);await screen.findByTitle('Wait');
 fireEvent.click(within(screen.getByRole('region',{name:'트리 편집 캔버스'})).getByText('테이블 → UTM',{selector:'strong'}));click('MTC 단계 편집');
 clickNode('파지 자세');fireEvent.change(screen.getByRole('textbox',{name:'단계 이름'}),{target:{value:'Edited grasp'}});
 click('저장');await waitFor(()=>expect(api.save).toHaveBeenCalled());
 expect(api.save.mock.calls[0][0].root.children[0].type).toBe('MtcTransfer');
 expect(api.save.mock.calls[0][0].root.children[0].params.mtc.branches[0].stages[1].name).toBe('Edited grasp');
 expect(api.start).not.toHaveBeenCalled();
});
it('keeps branch cloning, separation and cross-branch movement in the shared editor',async()=>{
 mount(task);await screen.findByTitle('Wait');click('브랜치 복제');
 expect(data().root.params.mtc.branches).toHaveLength(2);
 expect(screen.getByRole('textbox',{name:'브랜치 이름'})).toHaveValue('UTM 시편 이송 복제본');
 expect(data().root.params.mtc.branches[1].stages.map(({id,...stage})=>stage)).toEqual(task.root.params.mtc.branches[0].stages.map(({id,...stage})=>stage));
 clickNode('파지 자세');click('새 브랜치로 분리');
 expect(data().root.params.mtc.branches[2].stages).toHaveLength(1);
 expect(screen.getByRole('textbox',{name:'단계 이름'})).toHaveValue('파지 자세');
 fireEvent.change(screen.getByRole('combobox',{name:'브랜치로 이동'}),{target:{value:'utm-specimen'}});
 expect(data().root.params.mtc.branches[0].stages.at(-1).target).toBe('grasp');
 expect(data().root.params.mtc.branches[2].stages).toHaveLength(0);
 expect(screen.getByRole('textbox',{name:'단계 이름'})).toHaveValue('파지 자세');
 click('실행 취소');click('실행 취소');click('실행 취소');expect(data()).toEqual(task);
});
it('shows default stages without writing them until the user edits',async()=>{
 const initial=structuredClone(task);delete initial.root.params.mtc;
 mount(initial);await screen.findByTitle('Wait');await waitFor(()=>expect(canvas().getByText('홈 복귀',{selector:'strong'})).toBeInTheDocument());
 expect(data()).toEqual(initial);expect(api.save).not.toHaveBeenCalled();
 clickNode('파지 자세');fireEvent.change(screen.getByRole('textbox',{name:'단계 이름'}),{target:{value:'My grasp'}});
 expect(data().root.params.mtc.branches[0].stages[1].name).toBe('My grasp');
 click('실행 취소');expect(data()).toEqual(initial);
});
it('reports a missing default definition instead of leaving a loading message',async()=>{
 const initial=structuredClone(task);delete initial.root.params.mtc;api.transferGraph.mockRejectedValue(new Error('offline'));
 mount(initial);
 expect(await screen.findByText('MTC 이송 그래프를 불러올 수 없습니다.')).toBeInTheDocument();
 expect(data()).toEqual(initial);expect(api.start).not.toHaveBeenCalled();
});
it('refreshes connection endpoints when reordering moves a node to a different row',async()=>{
 mount(task);await screen.findByTitle('Wait');clickNode('홈 복귀');updateInternals.mockClear();
 fireEvent.change(screen.getByRole('combobox',{name:'이전 단계'}),{target:{value:'utm-open'}});click('연결 추가');
 expect(updateInternals).toHaveBeenCalledWith('utm-home');
});
it('only highlights solved candidates as running for a matching worker phase',()=>{
 const spec={nodes:[{id:'solved',name:'Solved step',type:'MoveTo',params:{}},{id:'unsolved',name:'Unsolved step',type:'MoveTo',params:{}}],edges:[{from:'solved',to:'unsolved'}]};
 render(<MtcTaskCanvas spec={spec} selection={null} onSelect={vi.fn()} onEdit={vi.fn()} adapter={{describe:()=>'',phase:'APPROACH',reports:[{id:'solved',phase:'APPROACH',solved:true},{id:'unsolved',phase:'APPROACH',solved:false}]}}/>);
 expect(screen.getByText('Solved step',{selector:'strong'}).closest('.bt-node')).toHaveClass('status-running');
 expect(screen.getByText('Unsolved step',{selector:'strong'}).closest('.bt-node')).toHaveClass('status-configured');
});
