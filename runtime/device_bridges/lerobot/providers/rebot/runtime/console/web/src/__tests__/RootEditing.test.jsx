import React from 'react';
import {beforeEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,within} from '@testing-library/react';
import App from '../App';
import {api} from '../api';
vi.mock('../api',async original=>({...await original(),api:{status:vi.fn(),catalog:vi.fn(),states:vi.fn(),trajectories:vi.fn(),tasks:vi.fn(),runs:vi.fn(),save:vi.fn(),validate:vi.fn(),start:vi.fn()}}));
const task={schema_version:1,id:'task-root',name:'Root editing',description:'',root:{id:'root',type:'Sequence',label:'PLAY',params:{},children:[{id:'a',type:'Wait',label:'First wait',params:{seconds:1},children:[]},{id:'b',type:'Wait',label:'Second wait',params:{seconds:2},children:[]}]},layout:{}};
const cached=()=>JSON.parse(localStorage.getItem('rebot-console-draft-v1')).task;
beforeEach(()=>{
 localStorage.clear();vi.resetAllMocks();global.ResizeObserver=class{observe(){}unobserve(){}disconnect(){}};
 localStorage.setItem('ax4lab-console-locale-v1','en');localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task,revision:1,saved:JSON.stringify(task)}));
 api.status.mockResolvedValue({backend:{connected:true,ready:true,mode:'simulation',message:''},active_run:null});api.catalog.mockResolvedValue({nodes:['Sequence','Fallback','Repeat','Retry','Wait'].map(type=>({type}))});api.states.mockResolvedValue({states:[],available:true,message:''});api.trajectories.mockResolvedValue({trajectories:[],available:true,message:''});api.tasks.mockResolvedValue({tasks:[]});api.runs.mockResolvedValue({runs:[]});
});
it('changes and wraps the root through explicit controls while retaining the complete subtree',async()=>{
 render(<App/>);await screen.findByRole('button',{name:'Repeat Add node',exact:true});
 const type=screen.getByRole('combobox',{name:'Node type'});
 expect(within(type).getByRole('option',{name:'Repeat'})).toBeDisabled();
 fireEvent.change(type,{target:{value:'Fallback'}});expect(cached().root.type).toBe('Fallback');expect(cached().root.children.map(n=>n.id)).toEqual(['a','b']);
 fireEvent.change(screen.getByRole('combobox',{name:'Wrap with'}),{target:{value:'Repeat'}});
 expect(cached().root.type).toBe('Repeat');expect(cached().root.children[0].id).toBe('root');expect(cached().root.children[0].children.map(n=>n.id)).toEqual(['a','b']);
 fireEvent.click(screen.getByRole('button',{name:'Remove node, keep child'}));expect(cached().root.id).toBe('root');expect(cached().root.type).toBe('Fallback');
});
it('deletes the whole root explicitly, shows an empty draft, and creates a new root from the palette',async()=>{
 render(<App/>);await screen.findByRole('button',{name:'Repeat Add node',exact:true});
 fireEvent.click(screen.getByRole('button',{name:'Delete subtree'}));
 expect(screen.getByText('Add a node from the library to start a new tree.')).toBeVisible();expect(cached().root).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'Save',exact:true}));await waitFor(()=>expect(screen.getByRole('alert')).toHaveTextContent('Add a root node before saving, validating or running.'));expect(api.save).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole('button',{name:'Undo',exact:true}));expect(cached().root.children.map(n=>n.id)).toEqual(['a','b']);
 fireEvent.click(screen.getByRole('button',{name:'Redo',exact:true}));fireEvent.click(screen.getByRole('button',{name:'Wait Add node',exact:true}));
 expect(cached().root.type).toBe('Wait');expect(screen.getByRole('spinbutton',{name:'Wait time (s)'})).toHaveValue(1);
 expect(api.start).not.toHaveBeenCalled();
});
it('appends to a leaf root with an undoable Sequence wrapper',async()=>{
 const leafTask={...task,root:task.root.children[0]};
 localStorage.setItem('rebot-console-draft-v1',JSON.stringify({task:leafTask,revision:1,saved:JSON.stringify(leafTask)}));
 render(<App/>);
 fireEvent.click(await screen.findByRole('button',{name:'Wait Add node',exact:true}));
 expect(cached().root.type).toBe('Sequence');
 expect(cached().root.children.map(node=>node.type)).toEqual(['Wait','Wait']);
 expect(cached().root.children[0]).toEqual(leafTask.root);
 expect(screen.getByRole('spinbutton',{name:'Wait time (s)'})).toHaveValue(1);
 fireEvent.click(screen.getByRole('button',{name:'Undo',exact:true}));
 expect(cached().root).toEqual(leafTask.root);
});
