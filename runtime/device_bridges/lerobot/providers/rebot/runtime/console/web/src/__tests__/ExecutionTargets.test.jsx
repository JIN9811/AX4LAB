import {render,screen} from '@testing-library/react';
import {it,expect} from 'vitest';
import ExecutionTargets from '../components/ExecutionTargets';
import ExecutionDock from '../components/ExecutionDock';
it('permits reconnecting a disconnected Isaac run, never a live physical run',()=>{
 render(<ExecutionTargets targets={{isaac:{backend:{connected:false},active_run:{status:'UNKNOWN'}},physical:{backend:{connected:true},active_run:{status:'RUNNING'}}}} target="isaac"/>);
 expect(screen.getByRole('button',{name:'Isaac Sim Retry'})).toBeEnabled();
 expect(screen.getByRole('button',{name:'Robot Retry'})).toBeDisabled();
});
it('keeps a physical history result physical after target changes',()=>{
 render(<ExecutionDock environment="isaac_sim" localEvents={[]} runs={[]} run={{id:'r',execution_target:'physical',mode:'planning',status:'SUCCEEDED',task_name:'test',revision:1}}/>);
 expect(screen.getByText('Robot')).toBeInTheDocument();
 expect(screen.queryByText('Isaac Sim')).not.toBeInTheDocument();
});
