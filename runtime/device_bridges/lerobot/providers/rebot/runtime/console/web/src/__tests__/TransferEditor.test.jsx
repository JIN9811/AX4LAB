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
const task={schema_version:1,id:'transfer',name:'Transfer',description:'',layout:{},root:{id:'transfer',type:'MtcTransfer',label:'Table → UTM',params:{arm:'auto',source:'table',destination:'utm_platen',operation:'run',mtc:createFaceTransferSpec(x=>x)},children:[]}};
const data=()=>JSON.parse(localStorage.getItem('rebot-console-draft-v1')).task;
const mount=initial=>{localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task:initial,revision:5,saved:JSON.stringify(initial)}));render(<App/>);};
const canvas=()=>within(screen.getByRole('region',{name:'MTC stage canvas'}));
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
 expect(canvas().getByText('Pregrasp',{selector:'strong'})).toBeInTheDocument();
 expect(canvas().getByText('Return home',{selector:'strong'})).toBeInTheDocument();
 expect(canvas().queryByText('FixedState')).toBeNull();expect(canvas().queryByText('Specimen face candidates')).toBeNull();
 expect(screen.getByRole('navigation',{name:'MTC hierarchy'})).toHaveTextContent('UTM specimen transfer');
 expect(data()).toEqual(task);expect(api.save).not.toHaveBeenCalled();
 click('Task tree');click('Edit MTC stages');expect(data()).toEqual(task);
});
it('inserts a library node after the selected transfer step, removes it and undoes without an outer task',async()=>{
 mount(task);await screen.findByTitle('Wait');clickNode('Grasp pose');
 click('MoveTo Add node');click('Path target motion · MoveTo');
 expect(data().root.type).toBe('MtcTransfer');expect(data().root.children).toEqual([]);
 expect(data().root.params.mtc.branches[0].stages).toHaveLength(14);
 expect(data().root.params.mtc.branches[0].stages[2].target).toBe('pregrasp');
 fireEvent.change(screen.getByRole('combobox',{name:'Target'}),{target:{value:'open'}});
 expect(data().root.params.mtc.branches[0].stages[2]).toMatchObject({target:'open',solver:'joint'});
 click('Delete stage');expect(data()).toEqual(task);
 click('Undo');expect(data().root.params.mtc.branches[0].stages).toHaveLength(14);
 expect(api.start).not.toHaveBeenCalled();
});
it('reorders from a common connection control, preserving run mode and unrelated fields',async()=>{
 mount(task);await screen.findByTitle('Wait');clickNode('Return home');
 fireEvent.change(screen.getByRole('combobox',{name:'Previous stage'}),{target:{value:'utm-open'}});click('Add connection');
 const steps=data().root.params.mtc.branches[0].stages;
 expect(steps[steps.findIndex(n=>n.id==='utm-open')+1].id).toBe('utm-home');
 expect(data().root.params.operation).toBe('run');expect(data().root.params.arm).toBe('auto');
 click('Undo');expect(data()).toEqual(task);
});
it('adds a branch at the candidate level and a scene node inside it via the same library',async()=>{
 mount(task);await screen.findByTitle('Wait');click('MTC root');
 click('Sequence Add node');click('Path sequence · SerialContainer');
 expect(data().root.params.mtc.branches).toHaveLength(2);
 click('Open child stages');click('ModifyPlanningScene Add node');
 expect(data().root.params.mtc.branches[1].stages[0]).toMatchObject({action:'attach'});
 expect(data().root.params.mtc.branches[0]).toEqual(task.root.params.mtc.branches[0]);
});
it('disables unsupported inner formats and still allows them after returning to the task tree',async()=>{
 mount(task);await screen.findByTitle('Wait');
 expect(screen.getByRole('button',{name:'Connect Add node'})).toBeDisabled();
 expect(screen.getByTitle('Wait')).toBeDisabled();
 click('Task tree');expect(screen.getByRole('button',{name:'Connect Add node'})).toBeEnabled();expect(screen.getByTitle('Wait')).toBeEnabled();
 expect(data()).toEqual(task);
});
it('keeps the shared editor for a nested transfer and saves the original storage type',async()=>{
 const nested={...task,root:{id:'outer',type:'Sequence',label:'Sequence',params:{},children:[task.root]}};
 mount(nested);await screen.findByTitle('Wait');
 fireEvent.click(within(screen.getByRole('region',{name:'Tree editor canvas'})).getByText('Table → UTM',{selector:'strong'}));click('Edit MTC stages');
 clickNode('Grasp pose');fireEvent.change(screen.getByRole('textbox',{name:'Stage name'}),{target:{value:'Edited grasp'}});
 click('Save');await waitFor(()=>expect(api.save).toHaveBeenCalled());
 expect(api.save.mock.calls[0][0].root.children[0].type).toBe('MtcTransfer');
 expect(api.save.mock.calls[0][0].root.children[0].params.mtc.branches[0].stages[1].name).toBe('Edited grasp');
 expect(api.start).not.toHaveBeenCalled();
});
it('keeps branch cloning, separation and cross-branch movement in the shared editor',async()=>{
 mount(task);await screen.findByTitle('Wait');click('Duplicate branch');
 expect(data().root.params.mtc.branches).toHaveLength(2);
 expect(screen.getByRole('textbox',{name:'Branch name'})).toHaveValue('UTM specimen transfer copy');
 expect(data().root.params.mtc.branches[1].stages.map(({id,...stage})=>stage)).toEqual(task.root.params.mtc.branches[0].stages.map(({id,...stage})=>stage));
 clickNode('Grasp pose');click('Move to new branch');
 expect(data().root.params.mtc.branches[2].stages).toHaveLength(1);
 expect(screen.getByRole('textbox',{name:'Stage name'})).toHaveValue('Grasp pose');
 fireEvent.change(screen.getByRole('combobox',{name:'Move to branch'}),{target:{value:'utm-specimen'}});
 expect(data().root.params.mtc.branches[0].stages.at(-1).target).toBe('grasp');
 expect(data().root.params.mtc.branches[2].stages).toHaveLength(0);
 expect(screen.getByRole('textbox',{name:'Stage name'})).toHaveValue('Grasp pose');
 click('Undo');click('Undo');click('Undo');expect(data()).toEqual(task);
});
it('shows default stages without writing them until the user edits',async()=>{
 const initial=structuredClone(task);delete initial.root.params.mtc;
 mount(initial);await screen.findByTitle('Wait');await waitFor(()=>expect(canvas().getByText('Return home',{selector:'strong'})).toBeInTheDocument());
 expect(data()).toEqual(initial);expect(api.save).not.toHaveBeenCalled();
 clickNode('Grasp pose');fireEvent.change(screen.getByRole('textbox',{name:'Stage name'}),{target:{value:'My grasp'}});
 expect(data().root.params.mtc.branches[0].stages[1].name).toBe('My grasp');
 click('Undo');expect(data()).toEqual(initial);
});
it('reports a missing default definition instead of leaving a loading message',async()=>{
 const initial=structuredClone(task);delete initial.root.params.mtc;api.transferGraph.mockRejectedValue(new Error('offline'));
 mount(initial);
 expect(await screen.findByText('The MTC transfer graph is unavailable.')).toBeInTheDocument();
 expect(data()).toEqual(initial);expect(api.start).not.toHaveBeenCalled();
});
it('refreshes connection endpoints when reordering moves a node to a different row',async()=>{
 mount(task);await screen.findByTitle('Wait');clickNode('Return home');updateInternals.mockClear();
 fireEvent.change(screen.getByRole('combobox',{name:'Previous stage'}),{target:{value:'utm-open'}});click('Add connection');
 expect(updateInternals).toHaveBeenCalledWith('utm-home');
});
it('only highlights solved candidates as running for a matching worker phase',()=>{
 const spec={nodes:[{id:'solved',name:'Solved step',type:'MoveTo',params:{}},{id:'unsolved',name:'Unsolved step',type:'MoveTo',params:{}}],edges:[{from:'solved',to:'unsolved'}]};
 render(<MtcTaskCanvas spec={spec} selection={null} onSelect={vi.fn()} onEdit={vi.fn()} adapter={{describe:()=>'',phase:'APPROACH',reports:[{id:'solved',phase:'APPROACH',solved:true},{id:'unsolved',phase:'APPROACH',solved:false}]}}/>);
 expect(screen.getByText('Solved step',{selector:'strong'}).closest('.bt-node')).toHaveClass('status-running');
 expect(screen.getByText('Unsolved step',{selector:'strong'}).closest('.bt-node')).toHaveClass('status-configured');
});
