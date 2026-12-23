import React from 'react';
import {it,expect,vi} from 'vitest';
import {render,screen,fireEvent} from '@testing-library/react';
import Toolbar from '../components/Toolbar';
const props=()=>({busy:false,dirty:false,revision:2,canUndo:false,canRedo:false,backend:{connected:true,ready:true,mode:'simulation'},activeRun:null,validated:true,onNew:vi.fn(),onSave:vi.fn(),onImport:vi.fn(),onExport:vi.fn(),onValidate:vi.fn(),onRun:vi.fn(),onPause:vi.fn(),onResume:vi.fn(),onCancel:vi.fn(),onUndo:vi.fn(),onRedo:vi.fn(),onLayout:vi.fn()});
it('runs an empty-hand fresh pick once with the displayed record and no modal',()=>{
 const p=props(), attachment='left_tcp:'+('a'.repeat(64));
 const backend={connected:true,ready:true,mode:'planning',attachment};
 const {rerender}=render(<Toolbar {...p} backend={backend} pickArm="left"/>);
 const run=screen.getByRole('button',{name:/^Run robot$|^실제 로봇 실행$/});
 expect(run.title).toMatch(/empty|시편을 들고 있지/);
 fireEvent.click(run);
 expect(p.onRun).toHaveBeenCalledExactlyOnceWith(undefined,attachment);
 expect(screen.queryByRole('dialog')).toBeNull();
 rerender(<Toolbar {...p} backend={backend}/>);
 fireEvent.click(screen.getByRole('button',{name:/^Run robot$|^실제 로봇 실행$/}));
 expect(p.onRun.mock.calls[1]).not.toContain(attachment);
});
it('blocks unsaved execution and wires explicit validation',()=>{
 const p=props(); render(<Toolbar {...p} dirty/>);
 expect(screen.getByRole('button',{name:'Simulate'})).toBeDisabled();
 fireEvent.click(screen.getByRole('button',{name:'Validate'})); expect(p.onValidate).toHaveBeenCalledOnce();
 expect(p.onRun).not.toHaveBeenCalled();
});
it('labels planning as physical execution and only starts on explicit click',()=>{
 const p=props(); render(<Toolbar {...p} backend={{connected:true,ready:true,mode:'planning'}}/>);
 expect(p.onRun).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole('button',{name:'Run robot'})); expect(p.onRun).toHaveBeenCalledOnce();
});
it('uses plan readiness independently of physical execution readiness',()=>{
 const p={...props(),planOnly:true,taskId:'transfer',backend:{connected:true,ready:false,plan_ready:true,mode:'planning'}};
 const {rerender}=render(<Toolbar {...p} validated={false}/>);
 expect(screen.getByRole('button',{name:'Plan with MTC'})).toBeDisabled();
 rerender(<Toolbar {...p}/>);
 fireEvent.click(screen.getByRole('button',{name:'Plan with MTC'}));
 expect(p.onRun).toHaveBeenCalledOnce();
 rerender(<Toolbar {...p} activeRun={{status:'RUNNING',task_id:'transfer',revision:2}}/>);
 expect(screen.getByRole('button',{name:'Planning with MTC'})).toBeDisabled();
 rerender(<Toolbar {...p} planOnly={false}/>);
 expect(screen.getByRole('button',{name:'Run robot'})).toBeDisabled();
 rerender(<Toolbar {...p} backend={{...p.backend,ready:true,plan_ready:false}}/>);
 expect(screen.getByRole('button',{name:'Plan with MTC'})).toBeDisabled();
});
it('waits for the runtime to acknowledge the pause and keeps cancel available',()=>{
 const p=props();const run={id:'r1',status:'RUNNING',pause_state:'RUNNING'};
 const {rerender}=render(<Toolbar {...p} activeRun={run}/>);
 fireEvent.click(screen.getByRole('button',{name:'Pause'}));expect(p.onPause).toHaveBeenCalledOnce();
 rerender(<Toolbar {...p} activeRun={{...run,pause_state:'PAUSING'}}/>);
 expect(screen.getByRole('button',{name:'Pausing'})).toBeDisabled();
 expect(screen.getByRole('button',{name:'Cancel run'})).toBeEnabled();
 rerender(<Toolbar {...p} activeRun={{...run,pause_state:'PAUSED'}}/>);
 expect(screen.getByRole('button',{name:'Cancel run'})).toBeEnabled();
 expect(screen.getByRole('button',{name:'Simulate'})).toBeDisabled();
 fireEvent.click(screen.getByRole('button',{name:'Resume'}));expect(p.onResume).toHaveBeenCalledOnce();
 rerender(<Toolbar {...p} activeRun={{...run,status:'CANCELING',pause_state:'PAUSED'}}/>);
 expect(screen.queryByRole('button',{name:'Resume'})).not.toBeInTheDocument();
});
it('keeps cancel pending and prevents starting replacement until terminal state',()=>{
 const p=props(); const {rerender}=render(<Toolbar {...p} activeRun={{id:'r1',status:'RUNNING'}}/>);
 expect(screen.getByRole('button',{name:'Simulate'})).toBeDisabled();
 fireEvent.click(screen.getByRole('button',{name:'Cancel run'})); expect(p.onCancel).toHaveBeenCalledOnce();
 rerender(<Toolbar {...p} activeRun={{id:'r1',status:'CANCELING'}}/>);
 expect(screen.getByRole('button',{name:'Canceling'})).toBeDisabled();
 expect(screen.getByRole('button',{name:'Simulate'})).toBeDisabled();
 rerender(<Toolbar {...p} activeRun={{id:'r1',status:'CANCELED'}}/>);
 expect(screen.getByRole('button',{name:'Simulate'})).toBeEnabled();
});
it('allows a cancel request for an unknown active run while still blocking replacement',()=>{
 const p=props();render(<Toolbar {...p} activeRun={{id:'r1',status:'UNKNOWN'}}/>);
 expect(screen.getByRole('button',{name:'Simulate'})).toBeDisabled();
 const cancel=screen.getByRole('button',{name:'Cancel run'});
 expect(cancel).toBeEnabled();
 fireEvent.click(cancel);expect(p.onCancel).toHaveBeenCalledOnce();
});

it('provides both explicit execution targets for the same task',()=>{
 const p=props();const backend={connected:true,ready:true,mode:'planning'};
 render(<Toolbar {...p} targets={{physical:{backend},isaac:{backend:{...backend,environment:'isaac_sim'}}}}/>);
 fireEvent.click(screen.getByRole('button',{name:'Run Isaac Sim'}));expect(p.onRun).toHaveBeenCalledWith('isaac');
 fireEvent.click(screen.getByRole('button',{name:'Run robot'}));expect(p.onRun).toHaveBeenCalledWith('physical');
});
it('disables only the disconnected target and never substitutes another',()=>{
 const p=props();const backend={connected:true,ready:true,mode:'planning'};
 render(<Toolbar {...p} targets={{physical:{backend},isaac:{backend:{...backend,connected:false,ready:false}}}}/>);
 expect(screen.getByRole('button',{name:'Run Isaac Sim'})).toBeDisabled();
 expect(screen.getByRole('button',{name:'Run robot'})).toBeEnabled();
});
