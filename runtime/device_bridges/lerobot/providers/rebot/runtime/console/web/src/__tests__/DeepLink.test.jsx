import {StrictMode} from 'react';
import {act,fireEvent,render,screen} from '@testing-library/react';
import {afterEach,beforeEach,expect,it,vi} from 'vitest';
import App from '../App';
import {api} from '../api';

vi.mock('../api',async importOriginal=>({...await importOriginal(),api:{
 status:vi.fn(),catalog:vi.fn(),states:vi.fn(),trajectories:vi.fn(),tasks:vi.fn(),runs:vi.fn(),
 task:vi.fn(),transferGraph:vi.fn(),transferStatus:vi.fn(),start:vi.fn(),
}}));

const transfer={schema_version:1,id:'mtc_workcell_transfer',name:'Table to UTM',description:'',layout:{},
 root:{id:'transfer',type:'MtcTransfer',label:'Transfer',params:{operation:'plan'},children:[]}};

beforeEach(()=>{
 localStorage.clear();
 vi.clearAllMocks();
 global.ResizeObserver=class {observe(){} unobserve(){} disconnect(){}};
 window.history.replaceState(null,'',`/?task=${transfer.id}`);
 api.status.mockResolvedValue({backend:{connected:true,ready:true,mode:'planning',message:''},active_run:null});
 api.catalog.mockResolvedValue({nodes:[]});
 api.states.mockResolvedValue({states:[]});
 api.trajectories.mockResolvedValue({trajectories:[]});
 api.tasks.mockResolvedValue({tasks:[]});
 api.runs.mockResolvedValue({runs:[]});
 api.task.mockResolvedValue({task:transfer,revision:1});
 api.transferGraph.mockResolvedValue(null);
 api.transferStatus.mockResolvedValue({available:false});
});
afterEach(()=>window.history.replaceState(null,'','/'));

it('opens the linked MTC stage canvas without requesting a run',async()=>{
 render(<StrictMode><App/></StrictMode>);
 expect(await screen.findByRole('region',{name:'MTC stage canvas'})).toBeVisible();
 expect(api.task).toHaveBeenCalledExactlyOnceWith(transfer.id);
 expect(api.start).not.toHaveBeenCalled();
});

it('waits for a decision before replacing an unrelated unsaved draft',async()=>{
 const task={...transfer,id:'draft',name:'Unsaved draft',root:null};
 localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task,saved:null,revision:null}));
 render(<App/>);
 expect(await screen.findByRole('dialog',{name:'Unsaved changes'})).toBeVisible();
 expect(api.task).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole('button',{name:'Discard and continue'}));
 expect(await screen.findByRole('region',{name:'MTC stage canvas'})).toBeVisible();
});

it('refreshes a clean cached revision when opening the same linked task',async()=>{
 const task={...transfer,name:'Cached transfer'};
 localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task,saved:JSON.stringify(task),revision:2}));
 render(<StrictMode><App/></StrictMode>);
 expect(await screen.findByText('r1')).toBeVisible();
 expect(api.task).toHaveBeenCalledExactlyOnceWith(transfer.id);
});

it('preserves local edits when opening the same linked task',async()=>{
 const task={...transfer,name:'Unsaved transfer name'};
 localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task,saved:JSON.stringify(transfer),revision:1}));
 render(<App/>);
 expect(await screen.findByText('Unsaved transfer name')).toBeVisible();
 expect(api.task).not.toHaveBeenCalled();
});

it('opens a blank standalone MTC graph from the creation deep link',async()=>{
 window.history.replaceState(null,'','/?new=mtc');
 render(<StrictMode><App/></StrictMode>);
 expect(await screen.findByRole('region',{name:'MTC stage canvas'})).toBeVisible();
 expect(screen.getByText('Empty MTC task')).toBeVisible();
 expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
 expect(api.start).not.toHaveBeenCalled();
});

it('shows the requested ID while loading, then opens a standard MTC task directly',async()=>{
 const cached={...transfer,id:'previous',name:'Previous clean task'};
 localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task:cached,saved:JSON.stringify(cached),revision:1}));
 window.history.replaceState(null,'','/?task=printer-pick');
 let finish;api.task.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve;}));
 render(<StrictMode><App/></StrictMode>);
 expect(screen.getByRole('status')).toHaveTextContent('printer-pick');
 expect(screen.queryByText(cached.name)).not.toBeInTheDocument();
 const task={...transfer,id:'printer-pick',name:'Printer observation',root:{id:'root',type:'MtcTask',label:'MTC',params:{},children:[]}};
 await act(async()=>finish({task,revision:3}));
 expect(screen.getByRole('region',{name:'MTC stage canvas'})).toBeVisible();
 expect(api.start).not.toHaveBeenCalled();
});

it('identifies a missing linked task and can retry without showing the unrelated board',async()=>{
 api.task.mockRejectedValueOnce(new Error('Task not found'));
 render(<App/>);
 const alert=await screen.findByRole('alert');
 expect(alert).toHaveTextContent(transfer.id);
 expect(screen.queryByRole('region',{name:'Tree editor canvas'})).not.toBeInTheDocument();
 fireEvent.click(screen.getByRole('button',{name:'Retry'}));
 expect(await screen.findByRole('region',{name:'MTC stage canvas'})).toBeVisible();
 expect(api.start).not.toHaveBeenCalled();
});
