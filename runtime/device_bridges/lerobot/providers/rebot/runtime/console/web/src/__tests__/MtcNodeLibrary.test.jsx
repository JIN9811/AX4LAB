import {fireEvent,render,screen,within} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import printerWorkflow from '../../../examples/printer-pick.json';
import {api} from '../api';
import App from '../App';
const printer={...printerWorkflow,root:printerWorkflow.root.children[0],layout:{}};

vi.mock('../api',async importOriginal=>({...await importOriginal(),api:{
 status:vi.fn(),catalog:vi.fn(),states:vi.fn(),trajectories:vi.fn(),tasks:vi.fn(),runs:vi.fn(),
}}));

const nodeTypes=['Sequence','Fallback','Repeat','Retry','MoveTo','GraspModel','GraspDetect','MtcMerge','MtcTransfer','MtcTask','GraspCandidate','ReplayTrajectory','Gripper','Wait'];
const cached=()=>JSON.parse(localStorage.getItem('rebot-console-draft-v1')).task;
const mountTask=task=>{
 localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task,revision:1,saved:JSON.stringify(task)}));
 render(<App/>);
};
const button=name=>screen.getByRole('button',{name,exact:true});

beforeEach(()=>{
 localStorage.clear();
 vi.clearAllMocks();
 global.ResizeObserver=class {observe(){} unobserve(){} disconnect(){}};
 api.status.mockResolvedValue({backend:{connected:true,mode:'simulation',ready:true},active_run:null});
 api.catalog.mockResolvedValue({nodes:nodeTypes.map(type=>({type}))});
 api.states.mockResolvedValue({states:[],available:true});
 api.trajectories.mockResolvedValue({trajectories:[],available:true});
 api.tasks.mockResolvedValue({tasks:[]});
 api.runs.mockResolvedValue({runs:[]});
});

it('adds and deletes an existing task node directly from the printer stage editor',async()=>{
 mountTask(printer);
 const library=within(screen.getByRole('complementary',{name:'Task and node library'}));
 expect(library.getByRole('button',{name:/FixedState/})).toBeVisible();
 expect(library.getByRole('button',{name:/MoveTo/})).toBeVisible();
 await library.findByTitle('Wait');
 for(const type of nodeTypes)expect(library.getByTitle(new RegExp('(^| / )'+type+'( / |$)'))).toBeEnabled();
 expect(library.queryByTitle('MtcPrinterPick')).toBeNull();
 fireEvent.click(library.getByTitle('Wait'));
 expect(cached().root.type).toBe('Sequence');
 expect(cached().root.children[0]).toEqual(printer.root);
 expect(cached().root.children[1]).toMatchObject({type:'Wait',params:{seconds:1}});
 fireEvent.click(button('Delete subtree'));
 expect(cached().root.children).toEqual([printer.root]);
 fireEvent.click(button('Undo'));
 expect(cached().root.children.map(node=>node.type)).toEqual(['MtcTask','Wait']);
});

it('opens the task tree from a native root and can return to its stages',async()=>{
 mountTask(printer);
 fireEvent.click(await screen.findByRole('button',{name:'Task tree'}));
 expect(screen.getByRole('region',{name:'Tree editor canvas'})).toBeVisible();
 fireEvent.click(button('Edit MTC stages'));
 expect(screen.getByRole('region',{name:'MTC stage canvas'})).toBeVisible();
 expect(cached()).toEqual(printer);
});

it('adds a sibling inside a decorator without breaking its one-child limit',async()=>{
 const root={id:'repeat',type:'Repeat',label:'Repeat',params:{mode:'count',count:2,duration_s:10},children:[printer.root]};
 mountTask({...printer,root});
 const tree=within(screen.getByRole('region',{name:'Tree editor canvas'}));
 fireEvent.click(tree.getByText('D405 observation pose at printer',{selector:'strong'}));
 fireEvent.click(button('Edit MTC stages'));
 const library=within(screen.getByRole('complementary',{name:'Task and node library'}));
 fireEvent.click(await library.findByTitle('Gripper'));
 const edited=cached().root;
 expect(edited.children).toHaveLength(1);
 expect(edited.children[0]).toMatchObject({type:'Sequence',children:[printer.root,{type:'Gripper'}]});
 fireEvent.click(button('Undo'));
 expect(cached().root).toEqual(root);
});

it('adds a linked Call Task from the common library and keeps only its ID in the draft',async()=>{
 api.catalog.mockResolvedValue({nodes:[...nodeTypes,'CallTask'].map(type=>({type}))});
 api.tasks.mockResolvedValue({tasks:[
  {id:printer.id,name:'This task',revision:1},
  {id:'sample',name:'Sample pickup',revision:3,call_profile:[{type:'MtcTransfer',params:{operation:'run'}}]},
  {id:'hidden',name:'Archived',revision:2,archived_at:'2026-12-28'},
  {id:'circular',name:'Ancestor',revision:1,calls:{[printer.id]:1}},
 ]});
 mountTask(printer);
 const library=within(screen.getByRole('complementary',{name:'Task and node library'}));
 fireEvent.click(await library.findByTitle('CallTask'));
 const picker=screen.getByRole('combobox',{name:'Saved task'});
 expect(within(picker).queryByText(/This task|Archived/)).toBeNull();
 expect(within(picker).getByText(/Ancestor/)).toBeDisabled();
 fireEvent.change(picker,{target:{value:'sample'}});
 expect(cached().root.children[0]).toEqual(printer.root);
 expect(cached().root.children[1]).toMatchObject({type:'CallTask',params:{task_id:'sample'},children:[]});
 expect(screen.getByText('sample · r3')).toBeVisible();
 fireEvent.click(button('Delete subtree'));
 expect(cached().root.children).toEqual([printer.root]);
 fireEvent.click(button('Undo'));
 expect(cached().root.children[1].params).toEqual({task_id:'sample'});
});

it('allows adding a row when the catalog arrives after the dialog opened',async()=>{
 let resolveCatalog;
 api.catalog.mockReturnValueOnce(new Promise(resolve=>{resolveCatalog=resolve;}));
 mountTask(printerWorkflow);
 fireEvent.click(button('Simple'));
 fireEvent.click(button('Add row at Observe, grasp and return home'));
 const dialog=within(screen.getByRole('dialog',{name:'Add row'}));
 const submit=dialog.getByRole('button',{name:'Add row'});
 expect(submit).toBeDisabled();
 resolveCatalog({nodes:nodeTypes.map(type=>({type}))});
 expect(await dialog.findByRole('button',{name:/MtcTask/})).toHaveAttribute('aria-pressed','true');
 expect(submit).toBeEnabled();
 fireEvent.click(submit);
 expect(cached().root.children.at(-1).type).toBe('MtcTask');
 fireEvent.click(button('Undo'));
 expect(cached()).toEqual(printerWorkflow);
});

it('shares compact task cards with the original tree and restores the expanded stages',async()=>{
 mountTask(printerWorkflow);
 await screen.findByTitle('Wait');
 const ids=()=>Array.from(document.querySelectorAll('.task-card'),el=>el.dataset.nodePath);
 const cards=[printerWorkflow.root.id,...printerWorkflow.root.children.map(n=>n.id)];
 const count=()=>document.querySelectorAll('.react-flow__node').length;
 const detailedCount=count();
 expect(detailedCount).toBeGreaterThan(cards.length);
 expect(ids()).toEqual(cards);
 fireEvent.click(button('Simple'));
 expect(ids()).toEqual(cards);
 expect(count()).toBe(cards.length);
 expect(document.querySelector('.tree-canvas')).not.toHaveClass('task-flow');
 fireEvent.click(button('Detailed'));
 expect(count()).toBe(detailedCount);
 expect(cached()).toEqual(printerWorkflow);
});
