import {useState} from 'react';
import {fireEvent,render,screen,within} from '@testing-library/react';
import {expect,it} from 'vitest';
import Inspector from '../components/Inspector';
import {DEFAULTS,historyReducer} from '../model';

const canonical=[
 ['pregrasp','ompl'],['grasp','cartesian'],['close','joint'],'attach',
 ['lift','cartesian'],'restore_source_collision',['carry','ompl'],['place','cartesian'],
 ['open','joint'],'detach',['retreat','cartesian'],
];
const defaultMtc={strategy:'fallbacks',branches:[{id:'candidate',name:'Candidate',stages:canonical.map((step,index)=>Array.isArray(step)
 ?{id:`stage-${index}`,name:step[0],target:step[0],solver:step[1]}
 :{id:`stage-${index}`,name:step,action:step})}]};
const task={id:'transfer-task',name:'Transfer task',layout:{},root:{id:'transfer',type:'MtcTransfer',label:'Transfer',params:{...DEFAULTS.MtcTransfer,operation:'run'},children:[]}};

function Harness({initialTask=task,showStageEditor=true}) {
 const [history,setHistory]=useState({past:[],present:initialTask,future:[]});
 const [selected,setSelected]=useState(null);
 const edit=operation=>{setHistory(previous=>historyReducer(previous,{type:'edit',operation}));return true;};
 const node=history.present.root;
 return <>
  <Inspector task={history.present} node={node} states={{states:['Drop 1'],available:true}} onEdit={edit} onSelect={()=>{}} mtcEditor={showStageEditor?{transferId:node.id,defaultMtc,selectedId:selected,select:setSelected}:null}/>
  <button onClick={()=>setHistory(previous=>historyReducer(previous,{type:'undo'}))}>Undo</button>
  <output aria-label="Task data">{JSON.stringify(node.params)}</output>
 </>;
}
const click=name=>fireEvent.click(screen.getByRole('button',{name}));
const change=(name,value)=>fireEvent.change(screen.getByRole('combobox',{name}),{target:{value}});
const params=()=>JSON.parse(screen.getByLabelText('Task data').textContent);
const addStage=preset=>{change('Stage to add',preset);click('Add stage');};

it('edits compression and the table point from the common transfer inspector, with undo',()=>{
 render(<Harness/>);
 expect(screen.queryByLabelText('Compression axis')).toBeNull();
 click('Load weighing and UTM transfer');
 change('Arm','left');
 const direct=params();
 expect(screen.getByLabelText('Compression axis')).toHaveValue('z');
 expect(direct.mtc).not.toHaveProperty('table_regrasp');
 change('Compression axis','x');
 expect(screen.getByLabelText('Table X (mm)')).toHaveValue(345);
 expect(screen.getByLabelText('Table Y (mm)')).toHaveValue(85);
 for(const [label,value] of [['Table X (mm)','430.5'],['Table Y (mm)','-105'],['Print yaw (°)','-12.5']]){
  fireEvent.change(screen.getByLabelText(label),{target:{value}});
 }
 click('Carry to table');
 expect(screen.getByLabelText('Target')).toHaveValue('table_carry');
 expect(screen.getByLabelText('Solver')).toHaveValue('seeded_ompl');
 fireEvent.change(screen.getByLabelText('Stage name'),{target:{value:'Table approach'}});
 const branches=params().mtc.branches;
 change('Compression axis','y');
 const lateral=params();
 expect(lateral.mtc.table_regrasp).toEqual({axis:'y',point_xy_m:[.4305,-.105],print_yaw_deg:-12.5});
 expect(lateral.mtc.branches).toEqual(branches);
 expect(lateral.operation).toBe('run');
 change('Compression axis','z');
 expect(params()).toEqual(direct);
 expect(screen.queryByLabelText('Print yaw (°)')).toBeNull();
 click('Undo');
 expect(params()).toEqual(lateral);
});

it.each(['printer_left','printer_right'])('can start from HOME for %s and undo without changing the route',source=>{
 const initialTask=structuredClone(task);
 Object.assign(initialTask.root.params,{source,destination:'table',arm:source.slice(8)});
 render(<Harness initialTask={initialTask} showStageEditor={false}/>);
 click('Load grasp and return home');
 const initial=params();
 const option=screen.getByRole('option',{name:'Return HOME before pickup'});
 change('During GraspNet',option.value);
 expect(params()).toEqual({...initial,mtc:{...initial.mtc,start_from_home:true}});
 change('During GraspNet','');
 expect(params()).toEqual(initial);
 click('Undo');
 expect(screen.getByLabelText('During GraspNet')).toHaveValue(option.value);
 change('Source','utm_platen');
 expect(params().mtc).not.toHaveProperty('start_from_home');
 expect(screen.queryByLabelText('During GraspNet')).toBeNull();
});

it('keeps UTM as the pickup source when loading a held-home route',()=>{
 const initialTask=structuredClone(task);
 Object.assign(initialTask.root.params,{source:'utm_platen',destination:'table',arm:'left'});
 render(<Harness initialTask={initialTask} showStageEditor={false}/>);
 click('Load grasp and return home');
 expect(params()).toMatchObject({source:'utm_platen',destination:'held_home',arm:'left',vision_backend:'graspnet'});
 expect(screen.getByRole('combobox',{name:'Source'}).value).toBe('utm_platen');
 expect(params()).not.toHaveProperty('through_home_to');
 change('Through HOME to','Drop 1');
 expect(params().through_home_to).toBe('Drop 1');
 change('Through HOME to','');
 expect(params()).not.toHaveProperty('through_home_to');
});

it('loads the UTM template on a saved plain transfer and undoes the route and template together',()=>{
 const initialTask=structuredClone(task);
 Object.assign(initialTask.root.params,{arm:'left',destination:'scale_pan',operation:'plan'});
 render(<Harness initialTask={initialTask} showStageEditor={false}/>);
 const preset = screen.getByText('Replace stages from preset');
 expect(preset.closest('details').open).toBe(false);
 fireEvent.click(preset);
 expect(preset.closest('details').open).toBe(true);
 click('Load proven UTM transfer');
 expect(params()).toEqual({arm:'auto',source:'table',destination:'utm_platen',operation:'plan',
  mtc:expect.objectContaining({grasp_profile:'specimen_faces'})});
 expect(screen.getByText('Specimen face grasp · Table → UTM platen')).toBeVisible();
 click('Undo');
 expect(params()).toEqual(initialTask.root.params);
});

it('keeps both arms and automatic assignment available for the UTM profile',()=>{
 render(<Harness showStageEditor={false}/>);
 click('Load proven UTM transfer');
 expect(screen.getByRole('combobox',{name:'Arm'})).toBeEnabled();
 expect(screen.getByRole('combobox',{name:'Source'})).toBeDisabled();
 expect(screen.getByRole('combobox',{name:'Destination'})).toBeDisabled();
 for(const arm of ['left','right','auto']){
  change('Arm',arm);
  expect(params().arm).toBe(arm);
  expect(params().mtc.grasp_profile).toBe('specimen_faces');
 }
});

it('shows the UTM procedure as individually editable stages and requires plan-only after reordering',()=>{
 render(<Harness/>);
 click('Load proven UTM transfer');
 expect(params().mtc.branches[0].stages.map(stage=>stage.action??[stage.target,stage.solver])).toEqual([
  ['pregrasp','seeded_ompl'],['grasp','cartesian'],['close','joint'],'attach',
  ['lift','cartesian'],'restore_source_collision',['carry','seeded_ompl'],['hover','cartesian'],
  ['place','cartesian'],['open','joint'],'detach',['retreat','cartesian'],['home','ompl'],
 ]);
 expect(params().operation).toBe('run');
 expect(screen.getByRole('combobox',{name:'Operation'})).toHaveValue('run');
 click('Pregrasp');
 expect(screen.getByRole('combobox',{name:'Solver'})).toHaveValue('seeded_ompl');
 change('Solver','ompl');
 expect(screen.getByText('Physical UTM transfer requires the verified stage order and solvers.')).toBeVisible();
 change('Solver','seeded_ompl');
 click('UTM specimen transfer');
 click('Hover above UTM');
 const hover=params().mtc.branches[0].stages[7];
 expect(screen.getByRole('combobox',{name:'Solver'})).toHaveValue('cartesian');
 click('Move stage later');
 expect(params().mtc.branches[0].stages[8]).toEqual(hover);
 click('Switch to plan only');
 expect(params().operation).toBe('plan');
 click('Delete stage');
 addStage('hover');
 expect(params().mtc.branches[0].stages.at(-1)).toMatchObject({target:'hover',solver:'cartesian'});
});

it('authors actual native branch and stage data through the inspector and keeps task undo',()=>{
 render(<Harness/>);
 const editor=screen.getByRole('region',{name:'Edit MTC stages'});
 expect(params().mtc).toBeUndefined();
 change('Branch strategy','alternatives');
 expect(params().mtc.strategy).toBe('alternatives');
 click('Candidate');
 click('Duplicate branch');
 expect(params().mtc.branches).toHaveLength(2);
 const copied=params().mtc.branches[1];
 expect(copied.id).not.toBe('candidate');
 expect(copied.stages.every((stage,index)=>stage.id!==defaultMtc.branches[0].stages[index].id)).toBe(true);
 const branchName=screen.getByRole('textbox',{name:'Branch name'});
 fireEvent.change(branchName,{target:{value:'Backup sequence'}});
 fireEvent.blur(branchName);
 expect(params().mtc.branches[1].name).toBe('Backup sequence');
 click('Move branch earlier');
 expect(params().mtc.branches[0].id).toBe(copied.id);
 addStage('pregrasp');
 const stageName=screen.getByRole('textbox',{name:'Stage name'});
 fireEvent.change(stageName,{target:{value:'Vertical inspection'}});
 fireEvent.blur(stageName);
 change('Target','lift');
 change('Solver','cartesian');
 const id=params().mtc.branches[0].stages.at(-1).id;
 expect(params().mtc.branches[0].stages.at(-1)).toEqual({id,name:'Vertical inspection',target:'lift',solver:'cartesian'});
 click('Move stage earlier');
 expect(params().mtc.branches[0].stages.at(-2).id).toBe(id);
 expect(screen.getByText('Physical transfer requires the default stage order.')).toBeVisible();
 click('Switch to plan only');
 expect(params().operation).toBe('plan');
 change('Stage type','scene');
 change('Scene action','detach');
 expect(params().mtc.branches[0].stages.at(-2)).toEqual({id,name:'Vertical inspection',action:'detach'});
 change('Move to branch','candidate');
 expect(params().mtc.branches[1].stages.at(-1).id).toBe(id);
 click('Delete stage');
 expect(params().mtc.branches[1].stages).toHaveLength(11);
 click('Undo');
 expect(params().mtc.branches[1].stages.at(-1).id).toBe(id);
 fireEvent.click(within(editor).getByRole('button',{name:'Branches'}));
 click('Restore default stages');
 expect(params().mtc).toBeUndefined();
});

it('can remove the last stage and branch and rebuild from the empty draft',()=>{
 const initialTask=structuredClone(task);
 initialTask.root.params.operation='plan';
 initialTask.root.params.mtc={strategy:'fallbacks',branches:[{id:'candidate',name:'Candidate',stages:[defaultMtc.branches[0].stages[0]]}]};
 render(<Harness initialTask={initialTask}/>);
 click('Candidate');click('pregrasp');click('Delete stage');
 expect(params().mtc.branches[0].stages).toEqual([]);
 expect(screen.getByText('Add at least one stage to each branch before saving.')).toBeVisible();
 click('Delete branch');
 expect(params().mtc.branches).toEqual([]);
 expect(screen.getByText('Add at least one branch before saving.')).toBeVisible();
 click('Add branch');
 expect(params().mtc.branches[0].stages).toEqual([]);
 addStage('open');
 addStage('detach');
 expect(params().mtc.branches[0].stages).toEqual([
  expect.objectContaining({target:'open',solver:'joint'}),
  expect.objectContaining({action:'detach'}),
 ]);
 const stage=params().mtc.branches[0].stages[1];
 click('Move to new branch');
 expect(params().mtc.branches.map(branch=>branch.stages.map(step=>step.id))).toEqual([
  [params().mtc.branches[0].stages[0].id],[stage.id],
 ]);
 expect(screen.getByRole('combobox',{name:'Scene action'})).toHaveValue('detach');
 expect(screen.queryByText('Add at least one stage to each branch before saving.')).not.toBeInTheDocument();
});
