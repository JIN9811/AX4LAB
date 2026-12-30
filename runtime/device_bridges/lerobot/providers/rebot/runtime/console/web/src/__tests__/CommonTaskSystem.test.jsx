import {fireEvent,render,screen,within,waitFor} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import App from '../App';
import {api} from '../api';
import held from '../../../examples/held-specimen-return.json';
import printerWorkflow from '../../../examples/printer-pick.json';
import grasp from '../../../examples/grasp-candidate.json';
import demo from '../../../examples/workflow-demo.json';
import {createFaceTransferSpec} from '../mtcSpec';
import {nodeLibrary} from '../nodeLibrary';
import {MTC_TASK_STAGES} from '../mtcTask';
const printer={...printerWorkflow,root:printerWorkflow.root.children[0],layout:{}};

vi.mock('../api',async importOriginal=>({...await importOriginal(),api:Object.fromEntries(['status','catalog','states','trajectories','tasks','runs','task','save','start','transferGraph','transferStatus','reconnectMtc','recoverMtc','resetSpecimen'].map(k=>[k,vi.fn()]))}));
const types=['Sequence','Fallback','Repeat','Retry','MoveTo','GraspModel','GraspDetect','MtcMerge','MtcTransfer','MtcTask','GraspCandidate','ReplayTrajectory','Gripper','Wait'];
const transfer={schema_version:1,id:'transfer-copy',name:'Existing transfer',description:'',layout:{},root:{id:'transfer',type:'MtcTransfer',label:'Existing transfer',params:{arm:'auto',source:'table',destination:'utm_platen',operation:'run',mtc:createFaceTransferSpec(x=>x)},children:[]}};
const replay={...held,id:'replay-copy',root:{id:'repeat',type:'Repeat',label:'Repeat',params:{mode:'count',count:2,duration_s:60000},children:[{id:'replay',type:'ReplayTrajectory',label:'Recorded path',params:{trajectory:'recording-1',speed:1},children:[]}]}};
const cached=()=>JSON.parse(localStorage.getItem('rebot-console-draft-v1'));
const mount=task=>{
 localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task,revision:1,saved:JSON.stringify(task)}));
 api.tasks.mockResolvedValue({tasks:[{id:task.id,name:task.name,revision:1}]});
 return render(<App/>);
};
beforeEach(()=>{
 localStorage.clear();vi.resetAllMocks();window.history.replaceState(null,'','/');
 global.ResizeObserver=class {observe(){} unobserve(){} disconnect(){}};
 api.status.mockResolvedValue({backend:{connected:true,ready:false,native_plan_ready:true,plan_ready:true,mode:'planning'},active_run:null});
 api.catalog.mockResolvedValue({nodes:types.map(type=>({type}))});
 api.states.mockResolvedValue({states:['HOME','specimen_clearance'],available:true});
 api.trajectories.mockResolvedValue({trajectories:[],available:true});api.runs.mockResolvedValue({runs:[]});
 api.transferGraph.mockResolvedValue({editable:createFaceTransferSpec(x=>x)});
 api.transferStatus.mockResolvedValue({available:false});
});

it.each([[false,false],[true,false],[true,true]])('keeps connection retry available when connected=%s ready=%s',async(connected,ready)=>{
 const backend={connected,ready,reconnect_supported:true,mode:'planning'};
 api.status.mockResolvedValue({backend,active_run:null});
 api.reconnectMtc.mockResolvedValue({backend:{...backend,connected:true,ready:true}});
 mount(held);
 const retry=await screen.findByRole('button',{name:'Reconnect MTC'});
 expect(retry).toBeEnabled();fireEvent.click(retry);
 await waitFor(()=>expect(api.reconnectMtc).toHaveBeenCalledTimes(1));
 expect(await screen.findByRole('button',{name:'Reconnect MTC'})).toBeEnabled();
 expect(cached().task).toEqual(held);expect(cached().revision).toBe(1);
 expect(api.save).not.toHaveBeenCalled();expect(api.start).not.toHaveBeenCalled();
});

it('resets a retrieved specimen on demand without executing or editing a task',async()=>{
 let finish;api.resetSpecimen.mockImplementation(()=>new Promise(resolve=>{finish=resolve;}));
 mount(held);
 const reset=await screen.findByRole('button',{name:'Reset specimen'});
 expect(screen.queryByText('Auto reset on pickup')).toBeNull();
 expect(api.resetSpecimen).not.toHaveBeenCalled();
 fireEvent.click(reset);expect(reset).toBeDisabled();
 expect(api.resetSpecimen).toHaveBeenCalledExactlyOnceWith('physical');
 finish({cleared:true,motion_executed:false});
 expect(await screen.findByText('Task specimen cleared. No robot motion.',{selector:'[role="status"] span'})).toBeVisible();
 expect(cached().task).toEqual(held);
 expect(api.save).not.toHaveBeenCalled();expect(api.start).not.toHaveBeenCalled();
});
it('displays automatic pickup reset from saved task metadata without making a second request',async()=>{
 api.tasks.mockResolvedValueOnce({tasks:[{id:transfer.id,name:transfer.name,revision:1,resets_specimen:true}]});
 mount(transfer);
 expect(await screen.findByText('Auto reset on pickup')).toBeVisible();
 expect(api.resetSpecimen).not.toHaveBeenCalled();
});
it('recovers from the shared header without changing or executing the task',async()=>{
 const backend={connected:true,ready:false,recovery_required:true,recovery_supported:true,mode:'planning',message:'Other arm moved during pick'};
 api.status.mockResolvedValue({backend,active_run:null});
 let finish;api.recoverMtc.mockImplementation(()=>new Promise(resolve=>{finish=resolve;}));
 mount(held);
 const recover=await screen.findByRole('button',{name:'Recover MTC'});
 expect(screen.getByRole('alert',{name:'MTC recovery status'})).toHaveTextContent(backend.message);
 fireEvent.click(recover);expect(recover).toBeDisabled();expect(recover).toHaveTextContent('Recovering');
 finish({backend:{...backend,ready:true,recovery_required:false},recovery:{motion_executed:false}});
 await waitFor(()=>expect(screen.queryByRole('alert',{name:'MTC recovery status'})).toBeNull());
 expect(cached().task).toEqual(held);expect(cached().revision).toBe(1);
 expect(api.start).not.toHaveBeenCalled();expect(api.save).not.toHaveBeenCalled();
});

it('keeps recovery failure visible and permits another explicit attempt',async()=>{
 api.status.mockResolvedValue({backend:{connected:true,ready:false,recovery_required:true,recovery_supported:true,mode:'planning'},active_run:null});
 api.recoverMtc.mockRejectedValue(new Error('모터 오류가 남아 있습니다.'));
 mount(held);fireEvent.click(await screen.findByRole('button',{name:'Recover MTC'}));
 await waitFor(()=>expect(screen.getByRole('alert',{name:'MTC recovery status'})).toHaveTextContent('모터 오류가 남아 있습니다.'));
 expect(screen.getByRole('button',{name:'Recover MTC'})).toBeEnabled();expect(api.start).not.toHaveBeenCalled();
});

it('shows enabled HOLD recovery even without a failed-task latch and submits only once',async()=>{
 const diagnostic={state:'hold',recoverable:true,message:'토크는 켜져 있지만 실행 연결이 HOLD 상태입니다. 복구를 눌러 현재 자세에서 다시 연결하세요.'};
 const backend={connected:true,ready:false,recovery_required:false,recovery_supported:true,reconnect_supported:true,mode:'planning',execution_recovery:diagnostic};
 api.status.mockResolvedValue({backend,active_run:null});
 let finish;api.recoverMtc.mockImplementation(()=>new Promise(resolve=>{finish=resolve;}));
 mount(held);
 const recover=await screen.findByRole('button',{name:'Recover MTC'});
 expect(screen.getAllByRole('alert',{name:'MTC recovery status'})).toHaveLength(1);
 expect(screen.getByRole('alert',{name:'MTC recovery status'})).toHaveTextContent(diagnostic.message);
 expect(screen.queryByText('Recover clears the interruption and keeps the current pose.')).toBeNull();
 expect(screen.getByRole('button',{name:'Reconnect MTC'})).toBeEnabled();
 fireEvent.click(recover);fireEvent.click(recover);expect(api.recoverMtc).toHaveBeenCalledTimes(1);
 finish({backend:{...backend,ready:true,execution_recovery:{state:'ready',recoverable:false,message:''}},recovery:{motion_executed:false}});
 await waitFor(()=>expect(screen.queryByRole('alert',{name:'MTC recovery status'})).toBeNull());
 expect(cached().task).toEqual(held);expect(cached().revision).toBe(1);
 expect(api.start).not.toHaveBeenCalled();expect(api.save).not.toHaveBeenCalled();
});

it.each(['torque_off','fault','stale','busy'])('explains %s without enabling an invalid recovery',async state=>{
 const reason=`Execution blocked: ${state}`;
 api.status.mockResolvedValue({backend:{connected:true,ready:false,recovery_required:true,recovery_supported:true,mode:'planning',execution_recovery:{state,recoverable:false,message:reason}},active_run:null});
 mount(held);
 const recover=await screen.findByRole('button',{name:'Recover MTC'});
 expect(screen.getByRole('alert',{name:'MTC recovery status'})).toHaveTextContent(reason);
 expect(recover).toBeDisabled();fireEvent.click(recover);
 expect(api.recoverMtc).not.toHaveBeenCalled();expect(api.start).not.toHaveBeenCalled();
 expect(cached().task).toEqual(held);
});

it('does not display normal active-run busy as a recovery warning',async()=>{
 api.status.mockResolvedValue({backend:{connected:true,ready:false,busy:true,recovery_required:false,recovery_supported:true,mode:'planning',execution_recovery:{state:'busy',recoverable:false,message:'작업이 진행 중입니다.'}},active_run:{id:'run-1',task_id:held.id,revision:1,status:'RUNNING',events:[]}});
 mount(held);await screen.findByText('Running · run-1');
 expect(screen.queryByRole('alert',{name:'MTC recovery status'})).toBeNull();
 expect(api.recoverMtc).not.toHaveBeenCalled();expect(api.start).not.toHaveBeenCalled();
});

it.each([held,printerWorkflow,printer,grasp,demo,transfer,replay])('uses the shared library and status without rewriting $id',async task=>{
 mount(task);
 const library=within(screen.getByRole('complementary',{name:'Task and node library'}));
 await library.findByTitle('Wait');
 expect(library.getByRole('heading',{name:'Node library',exact:true})).toBeVisible();
 expect(library.queryByRole('heading',{name:'MTC stage library'})).toBeNull();
 expect(library.getAllByRole('button',{name:/^MoveTo /})).toHaveLength(1);
 expect(screen.getByRole('status',{name:'Editor status'})).toBeVisible();
 expect(screen.getByRole('button',{name:'Zoom in',exact:true})).toBeEnabled();
 expect(screen.getByRole('button',{name:'Fit view',exact:true})).toBeEnabled();
 expect(cached().task).toEqual(task);expect(cached().revision).toBe(1);
 expect(api.save).not.toHaveBeenCalled();expect(api.start).not.toHaveBeenCalled();
});

it('offers both MoveTo formats from one item without silently replacing the existing route',async()=>{
 mount(held);const library=within(screen.getByRole('complementary',{name:'Task and node library'}));
 await library.findByTitle('Wait');fireEvent.click(library.getByRole('button',{name:/^MoveTo /}));
 const dialog=within(screen.getByRole('dialog',{name:'Add node'}));
 expect(dialog.getByRole('button',{name:'Saved-state motion · MoveTo'})).toBeEnabled();
 fireEvent.click(dialog.getByRole('button',{name:'Path target motion · MoveTo'}));
 expect(cached().task.root.children.slice(0,2)).toEqual(held.root.children);
 expect(cached().task.root.children[2]).toMatchObject({type:'MtcTask',params:{mtc_task:{nodes:[{type:'MoveTo'}]}}});
 expect(api.save).not.toHaveBeenCalled();expect(api.start).not.toHaveBeenCalled();
});

it('shares operation settings between the workflow node and its path editor',async()=>{
 mount(printer);fireEvent.click(screen.getByRole('button',{name:'Task tree'}));
 expect(screen.getByRole('combobox',{name:'Operation'})).toHaveValue('run');
 fireEvent.change(screen.getByRole('combobox',{name:'Operation'}),{target:{value:'plan'}});
 fireEvent.click(screen.getByRole('button',{name:'Edit MTC stages'}));
 expect(screen.getByRole('combobox',{name:'Operation'})).toHaveValue('plan');
 expect(cached().task.root.params.mtc_task).toEqual(printer.root.params.mtc_task);
 expect(api.start).not.toHaveBeenCalled();
});

it('announces a remote revision and only replaces the draft after an explicit reload',async()=>{
 localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task:held,revision:1,saved:JSON.stringify(held)}));
 const remote={...held,name:'Server revision'};
 api.tasks.mockResolvedValue({tasks:[{id:held.id,name:remote.name,revision:2}]});
 api.task.mockResolvedValue({task:remote,revision:2});
 render(<App/>);
 expect(await screen.findByText('Server revision r2 is available. This view is r1.')).toBeVisible();
 expect(cached().task).toEqual(held);expect(api.task).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole('button',{name:'Open server version'}));
 await waitFor(()=>expect(cached().task).toEqual(remote));
 expect(cached().revision).toBe(2);expect(api.start).not.toHaveBeenCalled();
});

it('preserves local edits when a new server revision arrives',async()=>{
 const edited={...held,name:'My changes'};
 localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task:edited,revision:1,saved:JSON.stringify(held)}));
 api.tasks.mockResolvedValue({tasks:[{id:held.id,name:held.name,revision:2}]});
 render(<App/>);await screen.findByText('Server revision r2 is available. This view is r1.');
 fireEvent.click(screen.getByRole('button',{name:'Open server version'}));
 expect(screen.getByRole('dialog')).toBeVisible();expect(cached().task).toEqual(edited);
 expect(api.task).not.toHaveBeenCalled();expect(api.save).not.toHaveBeenCalled();
});


it('keeps every supported execution format accessible exactly once in one palette',()=>{
 const entries=nodeLibrary(types.map(type=>({type})));
 const formats=entries.flatMap(entry=>entry.variants.map(v=>v.key));
 expect(new Set(formats).size).toBe(formats.length);
 expect(formats.sort()).toEqual([...types.map(type=>'task:'+type),...Object.keys(MTC_TASK_STAGES).map(type=>'stage:'+type),'stage:ReadMeasurement'].sort());
 expect(entries).toHaveLength(25);
});

it.each([
 ['Sequence Add node','Task sequence · Sequence','Path sequence · SerialContainer','Sequence','SerialContainer'],
 ['Fallback Add node','Task fallback · Fallback','Path fallback · Fallbacks','Fallback','Fallbacks'],
 ['MoveTo Add node','Saved-state motion · MoveTo','Path target motion · MoveTo','MoveTo','MoveTo'],
 ['Merger Add node','Merge saved arm goals · MtcMerge','Merge path containers · Merger','MtcMerge','Merger'],
])('adds both formats of %s without discarding the existing native graph',async(label,taskLabel,stageLabel,taskType,stageType)=>{
 mount(printer);
 const library=within(screen.getByRole('complementary',{name:'Task and node library'}));
 await library.findByTitle('Wait');
 fireEvent.click(library.getByRole('button',{name:label}));
 fireEvent.click(within(screen.getByRole('dialog')).getByRole('button',{name:stageLabel}));
 expect(cached().task.root.params.mtc_task.nodes.slice(0,3)).toEqual(printer.root.params.mtc_task.nodes);
 expect(cached().task.root.params.mtc_task.nodes.at(-1).type).toBe(stageType);
 fireEvent.click(screen.getByRole('button',{name:'Undo'}));
 expect(cached().task).toEqual(printer);
 fireEvent.click(library.getByRole('button',{name:label}));
 fireEvent.click(within(screen.getByRole('dialog')).getByRole('button',{name:taskLabel}));
 expect(cached().task.root.children[0]).toEqual(printer.root);
 expect(cached().task.root.children[1].type).toBe(taskType);
 expect(api.start).not.toHaveBeenCalled();
});

it('does not save the underlying task while the node format dialog is open',async()=>{
 mount(held);
 const library=within(screen.getByRole('complementary',{name:'Task and node library'}));
 await library.findByTitle('Wait');
 fireEvent.click(library.getByRole('button',{name:/^MoveTo /}));
 fireEvent.keyDown(within(screen.getByRole('dialog')).getByRole('button',{name:'Close'}),{key:'s',ctrlKey:true});
 expect(api.save).not.toHaveBeenCalled();
 expect(cached().task).toEqual(held);
});

it('follows the running transfer without opening its inspector and retains progress in Simple mode',async()=>{
 const task={...transfer,root:{id:'root',type:'Sequence',label:'Sequence',params:{},children:[transfer.root]}};
 const active_run={id:'run-1',task_id:task.id,task_name:task.name,revision:1,status:'RUNNING',mode:'planning',
  node_states:{root:'RUNNING',transfer:'RUNNING'},events:[]};
 const branch=transfer.root.params.mtc.branches[0];
 const stage=branch.stages[1];
 api.status.mockResolvedValue({backend:{connected:true,ready:false,mode:'planning'},active_run});
 const report={available:true,busy:true,job_id:'job',run_id:'run-1',project_id:task.id,revision:1,
  source:'table',destination:'utm_platen',side:'auto',operation:'run',node_id:'transfer',phase:'PRINTER_APPROACH',
  mtc_graph:{schema:'rebot.mtc.transfer-graph.v1',stages:[{id:stage.id,parent:branch.id,type:'MoveTo',solved:true,phase:'APPROACH'}]}};
 api.transferStatus.mockResolvedValue(report);
 const {container}=mount(task);
 const jump=await screen.findByRole('button',{name:'Go to running stage'});
 const label='2/'+branch.stages.length+' · Grasp pose';
 expect(jump.title).toBe(label);
 expect(container.querySelector('.execution-context .live-phase')).toHaveTextContent(label);
 const path=['transfer',branch.id,stage.id].join('/');
 expect(container.querySelector('[data-node-path="'+path+'"]')).toHaveClass('status-running');
 expect(screen.getByRole('combobox',{name:'Go to node'})).toHaveValue('root');
 fireEvent.click(jump);
 expect(screen.getByRole('combobox',{name:'Go to node'})).toHaveValue(path);
 fireEvent.click(screen.getByRole('button',{name:'Simple'}));
 expect(container.querySelector('[data-node-path="transfer"] .node-detail')).toHaveTextContent(label);
 expect(container.querySelector('.execution-context .live-phase')).toHaveTextContent(label);
 api.transferStatus.mockResolvedValue({...report,run_id:'another-run'});
 await waitFor(()=>expect(container.querySelector('.live-phase')).toBeNull());
 expect(cached().task).toEqual(task);
 expect(api.start).not.toHaveBeenCalled();expect(api.save).not.toHaveBeenCalled();
});
