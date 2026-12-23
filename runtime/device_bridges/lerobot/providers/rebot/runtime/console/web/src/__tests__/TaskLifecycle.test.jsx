import React from 'react';
import {beforeEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,within} from '@testing-library/react';
import App from '../App';
import {api,ApiError} from '../api';
vi.mock('../api',async original=>({...await original(),api:{status:vi.fn(),catalog:vi.fn(),states:vi.fn(),trajectories:vi.fn(),tasks:vi.fn(),runs:vi.fn(),task:vi.fn(),save:vi.fn(),archive:vi.fn(),restore:vi.fn(),remove:vi.fn(),validate:vi.fn(),start:vi.fn(),cancel:vi.fn()}}));
const task={schema_version:1,id:'task-a',name:'Assembly A',description:'',root:{id:'root',type:'Sequence',label:'Start',params:{},children:[{id:'wait',type:'Wait',label:'Wait',params:{seconds:1},children:[]}]},layout:{}};
const other={...task,id:'task-b',name:'Assembly B'};
const archivedTask={...task,id:'task-old',name:'Retired assembly'};
const envelope=(task,revision=1,archived_at=null)=>({task,revision,archived_at,updated_at:'2026-11-17T00:00:00Z'});
beforeEach(()=>{
 localStorage.clear();vi.resetAllMocks();global.ResizeObserver=class {observe(){} unobserve(){} disconnect(){}};
 localStorage.setItem('ax4lab-console-locale-v1','en');
 localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task,revision:1,saved:JSON.stringify(task)}));
 api.status.mockResolvedValue({backend:{connected:true,ready:true,mode:'simulation',message:''},active_run:null});
 api.catalog.mockResolvedValue({nodes:[{type:'Wait',defaults:{seconds:1}}]});api.states.mockResolvedValue({states:[],available:true,message:''});api.trajectories.mockResolvedValue({trajectories:[],available:true,message:''});api.runs.mockResolvedValue({runs:[]});
 api.tasks.mockResolvedValue({tasks:[{id:task.id,name:task.name,revision:1,archived_at:null},{id:other.id,name:other.name,revision:1,archived_at:null},{id:archivedTask.id,name:archivedTask.name,revision:2,archived_at:'2026-11-16T00:00:00Z'}]});
 api.task.mockImplementation(async id=>id===archivedTask.id?envelope(archivedTask,2,'2026-11-16T00:00:00Z'):envelope(id===other.id?other:task));
});
it('offers a named draft directly from the untouched blank task',async()=>{
 localStorage.removeItem('rebot-console-draft-v1');render(<App/>);
 fireEvent.click(screen.getByRole('button',{name:'New task',exact:true}));
 const dialog=screen.getByRole('dialog',{name:'New task'});
 expect(screen.queryByRole('dialog',{name:'Unsaved changes'})).not.toBeInTheDocument();
 fireEvent.change(within(dialog).getByRole('textbox',{name:'Task name'}),{target:{value:'Quality check'}});
 fireEvent.click(within(dialog).getByRole('button',{name:'Create draft'}));
 expect(screen.getByRole('textbox',{name:'Task name'})).toHaveValue('Quality check');
 expect(screen.getByText('Draft · unsaved')).toBeVisible();expect(api.save).not.toHaveBeenCalled();
});
it('keeps the current edits on same-task selection and saves before switching tasks',async()=>{
 render(<App/>);const source=await screen.findByRole('button',{name:'Assembly A',exact:true});
 fireEvent.change(screen.getByRole('textbox',{name:'Task name'}),{target:{value:'Edited assembly'}});
 fireEvent.click(source);expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
 fireEvent.click(screen.getByRole('button',{name:'Assembly B',exact:true}));
 api.save.mockImplementation(async draft=>envelope(draft,2));
 fireEvent.click(screen.getByRole('button',{name:'Save and continue'}));
 await waitFor(()=>expect(screen.getByRole('textbox',{name:'Task name'})).toHaveValue('Assembly B'));
 expect(api.save).toHaveBeenCalledWith(expect.objectContaining({name:'Edited assembly'}),1);
});
it('keeps the unsaved-change dialog and draft on failed save',async()=>{
 render(<App/>);await screen.findByRole('button',{name:'Assembly B',exact:true});
 fireEvent.change(screen.getByRole('textbox',{name:'Task name'}),{target:{value:'My unsaved changes'}});
 fireEvent.click(screen.getByRole('button',{name:'Assembly B',exact:true}));api.save.mockRejectedValue(new ApiError('Revision conflict',409));
 fireEvent.click(screen.getByRole('button',{name:'Save and continue'}));
 await waitFor(()=>expect(within(screen.getByRole('dialog',{name:'Unsaved changes'})).getByRole('alert')).toHaveTextContent('Revision conflict'));
 expect(screen.getByRole('textbox',{name:'Task name'})).toHaveValue('My unsaved changes');expect(api.task).not.toHaveBeenCalled();
});
it('names a duplicate without modifying or saving its source',async()=>{
 render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Duplicate',exact:true}));
 const dialog=screen.getByRole('dialog',{name:'Duplicate task'});expect(within(dialog).getByRole('textbox')).toHaveValue('Assembly A copy');
 fireEvent.change(within(dialog).getByRole('textbox'),{target:{value:'Assembly variant'}});fireEvent.click(within(dialog).getByRole('button',{name:'Create draft'}));
 expect(screen.getByRole('textbox',{name:'Task name'})).toHaveValue('Assembly variant');
 const draft=JSON.parse(localStorage.getItem('rebot-console-draft-v1'));expect(draft.task.id).not.toBe(task.id);expect(draft.task.root).toEqual(task.root);expect(draft.revision).toBeNull();expect(api.save).not.toHaveBeenCalled();
});
it('archives the selected task, makes it read-only, and restores it for editing',async()=>{
 render(<App/>);await screen.findByRole('button',{name:'Assembly B',exact:true});
 expect(screen.queryByRole('button',{name:'Delete permanently'})).not.toBeInTheDocument();
 fireEvent.click(screen.getByRole('button',{name:'Archive',exact:true}));
 api.archive.mockResolvedValue(envelope(task,2,'2026-11-17T01:00:00Z'));
 fireEvent.click(within(screen.getByRole('dialog',{name:'Archive task'})).getByRole('button',{name:'Archive',exact:true}));
 await waitFor(()=>expect(screen.getByRole('textbox',{name:'Task name'})).toBeDisabled());
 expect(screen.getByRole('button',{name:'Save',exact:true})).toBeDisabled();expect(screen.getByRole('button',{name:'Simulate'})).toBeDisabled();
 await waitFor(()=>expect(screen.getByRole('button',{name:/Archived/,pressed:true})).toBeVisible());
 api.restore.mockResolvedValue(envelope(task,3));fireEvent.click(screen.getByRole('button',{name:'Restore',exact:true}));
 await waitFor(()=>expect(screen.getByRole('textbox',{name:'Task name'})).toBeEnabled());expect(api.remove).not.toHaveBeenCalled();
});
it('filters archived tasks and retains permanent-delete confirmation on API failure',async()=>{
 render(<App/>);fireEvent.click(await screen.findByRole('button',{name:/Archived/}));
 fireEvent.click(screen.getByRole('button',{name:'Retired assembly',exact:true}));await waitFor(()=>expect(screen.getByRole('textbox',{name:'Task name'})).toHaveValue('Retired assembly'));
 fireEvent.click(screen.getByRole('button',{name:'Delete permanently'}));
 const dialog=screen.getByRole('dialog',{name:'Delete task permanently'});expect(dialog).toHaveTextContent('Retired assembly');expect(dialog).toHaveTextContent('cannot be undone');expect(dialog).toHaveTextContent('Run history is kept');
 api.remove.mockRejectedValue(new ApiError('Revision conflict',409));fireEvent.click(within(dialog).getByRole('button',{name:'Delete permanently'}));
 await waitFor(()=>expect(within(dialog).getByRole('alert')).toHaveTextContent('Revision conflict'));expect(dialog).toBeVisible();
});
