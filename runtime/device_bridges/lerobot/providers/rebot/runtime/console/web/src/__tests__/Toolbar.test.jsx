import React from 'react';
import {it,expect,vi} from 'vitest';
import {render,screen,fireEvent} from '@testing-library/react';
import Toolbar from '../components/Toolbar';
const props=()=>({busy:false,dirty:false,revision:2,canUndo:false,canRedo:false,backend:{connected:true,ready:true,mode:'simulation'},activeRun:null,validated:true,onNew:vi.fn(),onSave:vi.fn(),onImport:vi.fn(),onExport:vi.fn(),onValidate:vi.fn(),onRun:vi.fn(),onPause:vi.fn(),onResume:vi.fn(),onCancel:vi.fn(),onUndo:vi.fn(),onRedo:vi.fn(),onLayout:vi.fn()});
it('blocks unsaved execution and wires explicit validation',()=>{
 const p=props(); render(<Toolbar {...p} dirty/>);
 expect(screen.getByRole('button',{name:'동작 모의 실행'})).toBeDisabled();
 fireEvent.click(screen.getByRole('button',{name:'검증'})); expect(p.onValidate).toHaveBeenCalledOnce();
 expect(p.onRun).not.toHaveBeenCalled();
});
it('labels planning as physical execution and only starts on explicit click',()=>{
 const p=props(); render(<Toolbar {...p} backend={{connected:true,ready:true,mode:'planning'}}/>);
 expect(p.onRun).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole('button',{name:'실제 로봇 실행'})); expect(p.onRun).toHaveBeenCalledOnce();
});
it('uses plan readiness independently of physical execution readiness',()=>{
 const p={...props(),planOnly:true,taskId:'transfer',backend:{connected:true,ready:false,plan_ready:true,mode:'planning'}};
 const {rerender}=render(<Toolbar {...p} validated={false}/>);
 expect(screen.getByRole('button',{name:'MTC 계획'})).toBeDisabled();
 rerender(<Toolbar {...p}/>);
 fireEvent.click(screen.getByRole('button',{name:'MTC 계획'}));
 expect(p.onRun).toHaveBeenCalledOnce();
 rerender(<Toolbar {...p} activeRun={{status:'RUNNING',task_id:'transfer',revision:2}}/>);
 expect(screen.getByRole('button',{name:'MTC 계획 중'})).toBeDisabled();
 rerender(<Toolbar {...p} planOnly={false}/>);
 expect(screen.getByRole('button',{name:'실제 로봇 실행'})).toBeDisabled();
 rerender(<Toolbar {...p} backend={{...p.backend,ready:true,plan_ready:false}}/>);
 expect(screen.getByRole('button',{name:'MTC 계획'})).toBeDisabled();
});
it('waits for the runtime to acknowledge the pause and keeps cancel available',()=>{
 const p=props();const run={id:'r1',status:'RUNNING',pause_state:'RUNNING'};
 const {rerender}=render(<Toolbar {...p} activeRun={run}/>);
 fireEvent.click(screen.getByRole('button',{name:'일시정지'}));expect(p.onPause).toHaveBeenCalledOnce();
 rerender(<Toolbar {...p} activeRun={{...run,pause_state:'PAUSING'}}/>);
 expect(screen.getByRole('button',{name:'일시정지 대기 중'})).toBeDisabled();
 expect(screen.getByRole('button',{name:'취소 요청'})).toBeEnabled();
 rerender(<Toolbar {...p} activeRun={{...run,pause_state:'PAUSED'}}/>);
 expect(screen.getByRole('button',{name:'취소 요청'})).toBeEnabled();
 expect(screen.getByRole('button',{name:'동작 모의 실행'})).toBeDisabled();
 fireEvent.click(screen.getByRole('button',{name:'재개'}));expect(p.onResume).toHaveBeenCalledOnce();
 rerender(<Toolbar {...p} activeRun={{...run,status:'CANCELING',pause_state:'PAUSED'}}/>);
 expect(screen.queryByRole('button',{name:'재개'})).not.toBeInTheDocument();
});
it('keeps cancel pending and prevents starting replacement until terminal state',()=>{
 const p=props(); const {rerender}=render(<Toolbar {...p} activeRun={{id:'r1',status:'RUNNING'}}/>);
 expect(screen.getByRole('button',{name:'동작 모의 실행'})).toBeDisabled();
 fireEvent.click(screen.getByRole('button',{name:'취소 요청'})); expect(p.onCancel).toHaveBeenCalledOnce();
 rerender(<Toolbar {...p} activeRun={{id:'r1',status:'CANCELING'}}/>);
 expect(screen.getByRole('button',{name:'취소 확인 중'})).toBeDisabled();
 expect(screen.getByRole('button',{name:'동작 모의 실행'})).toBeDisabled();
 rerender(<Toolbar {...p} activeRun={{id:'r1',status:'CANCELED'}}/>);
 expect(screen.getByRole('button',{name:'동작 모의 실행'})).toBeEnabled();
});
it('allows a cancel request for an unknown active run while still blocking replacement',()=>{
 const p=props();render(<Toolbar {...p} activeRun={{id:'r1',status:'UNKNOWN'}}/>);
 expect(screen.getByRole('button',{name:'동작 모의 실행'})).toBeDisabled();
 const cancel=screen.getByRole('button',{name:'취소 요청'});
 expect(cancel).toBeEnabled();
 fireEvent.click(cancel);expect(p.onCancel).toHaveBeenCalledOnce();
});

it('provides both explicit execution targets for the same task',()=>{
 const p=props();const backend={connected:true,ready:true,mode:'planning'};
 render(<Toolbar {...p} targets={{physical:{backend},isaac:{backend:{...backend,environment:'isaac_sim'}}}}/>);
 fireEvent.click(screen.getByRole('button',{name:'Isaac Sim 실행'}));expect(p.onRun).toHaveBeenCalledWith('isaac');
 fireEvent.click(screen.getByRole('button',{name:'실제 로봇 실행'}));expect(p.onRun).toHaveBeenCalledWith('physical');
});
it('disables only the disconnected target and never substitutes another',()=>{
 const p=props();const backend={connected:true,ready:true,mode:'planning'};
 render(<Toolbar {...p} targets={{physical:{backend},isaac:{backend:{...backend,connected:false,ready:false}}}}/>);
 expect(screen.getByRole('button',{name:'Isaac Sim 실행'})).toBeDisabled();
 expect(screen.getByRole('button',{name:'실제 로봇 실행'})).toBeEnabled();
});
