import {fireEvent,render,screen,waitFor,within} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import ProjectTasks from '../components/ProjectTasks';

const tasks=[{id:'a',name:'Pick left',revision:2},{id:'b',name:'Pick right',revision:4},
 {id:'c',name:'Previous pick',revision:5,archived_at:'2026-12-01'}];
const folders=[{id:'p',name:'Printer'},{id:'s',name:'Scale'}];
const projects={revision:1,folders,assignments:{a:'p',b:'p',c:'s'}};
const button=name=>screen.getByRole('button',{name});
const props=()=>({tasksAvailable:true,tasks,task:tasks[0],revision:2,dirty:true,projects,
 projectId:'p',onLoad:vi.fn(),onEditProjects:vi.fn(),query:'',setQuery:vi.fn()});
beforeEach(()=>{
 localStorage.clear();
 global.ResizeObserver=class {observe(){} disconnect(){}};
});

it('keeps the selected task visible when its project is removed',()=>{
 const p=props();
 const view=render(<ProjectTasks {...p}/>);
 expect(button('Printer').getAttribute('aria-expanded')).toBe('true');
 expect(button('Pick left').getAttribute('aria-current')).toBe('true');
 view.rerender(<ProjectTasks {...p} projectId="" projects={{revision:2,folders:[folders[1]],assignments:{c:'s'}}}/>);
 expect(button('Unfiled').getAttribute('aria-expanded')).toBe('true');
 expect(button('Pick left').getAttribute('aria-current')).toBe('true');
 expect(p.onLoad).not.toHaveBeenCalled();
});

it('moves only the visible active tasks by ID without reloading the current draft',async()=>{
 const p=props();
 p.onEditProjects.mockResolvedValue({...projects,revision:2});
 render(<ProjectTasks {...p}/>);
 fireEvent.click(button('Move tasks'));
 const modal=within(screen.getByRole('dialog'));
 fireEvent.change(modal.getByRole('textbox'),{target:{value:'printer'}});
 fireEvent.click(modal.getByText('Select visible'));
 fireEvent.change(modal.getByRole('combobox'),{target:{value:'s'}});
 fireEvent.click(modal.getByText('Move 2 tasks'));
 await waitFor(()=>expect(screen.queryByRole('dialog')).toBeNull());
 expect(p.onEditProjects).toHaveBeenCalledWith({action:'move',project_id:'s',task_ids:['a','b']});
 expect(p.onLoad).not.toHaveBeenCalled();
});
