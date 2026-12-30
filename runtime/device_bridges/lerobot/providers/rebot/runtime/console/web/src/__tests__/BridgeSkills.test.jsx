import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import {BridgeSkills} from '../bridgeSkills';
import {api,request} from '../api';

vi.mock('../api',()=>({api:{tasks:vi.fn(),task:vi.fn(),status:vi.fn(),start:vi.fn(),run:vi.fn()},request:vi.fn()}));
const row={id:'pick',name:'Pick specimen',revision:3};
const button=name=>screen.getByRole('button',{name});
const props=()=>({visible:true,selection:{id:'pick',revision:3},summary:vi.fn(),handoff:vi.fn(),editorUrl:'/manipulation/tasks/'});
beforeEach(()=>{
 vi.resetAllMocks();
 api.tasks.mockResolvedValue({tasks:[row,{...row,id:'old',archived_at:'2026-12-29'}],
  projects:{folders:[{id:'xyz',name:'XYZ'}],assignments:{pick:'xyz'}}});
 api.task.mockResolvedValue({revision:3,task:{...row,root:{id:'x',type:'MoveTo',params:{},children:[]}}});
 api.status.mockResolvedValue({backend:{connected:true,mode:'planning',ready:true}});
 let state={state:'idle'};
 request.mockImplementation(async (_path,{body}={})=>{
  if(body?.command==='arm')state={state:'armed',task_id:body.task_id,revision:body.revision};
  if(body?.command==='preview')return {images:{}};
  return state;
 });
});
it.each(['x','y'])('gets a %s suggestion from node parameters after the saved revision loads',async axis=>{
 const presets=['x','y'].map(key=>({instruction:key.toUpperCase()+' PICK',match:{'mtc.table_regrasp.axis':key}}));
 request.mockResolvedValue({state:'idle',instruction_presets:presets});
 const root={id:'worker',type:'MtcTransfer',params:{mtc:{table_regrasp:{axis},branches:[]}},children:[]};
 api.task.mockResolvedValue({revision:3,task:{...row,root}});
 render(<BridgeSkills {...props()}/>);
 await waitFor(()=>expect(screen.getByLabelText('Task instruction')).toHaveValue(axis.toUpperCase()+' PICK'));
 expect(screen.getByLabelText('LeRobot task')).toHaveValue('task');
 fireEvent.change(screen.getByLabelText('Task instruction'),{target:{value:'Place gently'}});
 fireEvent.click(button('Arm recording'));
 await waitFor(()=>expect(request).toHaveBeenCalledWith('/skills',expect.objectContaining({body:
  expect.objectContaining({command:'arm',instruction_source:'task',instruction:'Place gently'})})));
 expect(api.start).not.toHaveBeenCalled();
});
it('shows a HOME recording window and preserves the pickup prompt for a saved transfer',async()=>{
 const presets=[{instruction:'X PICK',match:{'mtc.table_regrasp.axis':'x'}},{instruction:'HOMEPOSE'}];
 const root={id:'sequence',type:'Sequence',params:{},children:[
  {id:'grasp',type:'MtcTransfer',params:{source:'printer_right',destination:'held_home',mtc:{start_from_home:true,branches:[]}},children:[]},
  {id:'transfer',type:'MtcTransfer',params:{mtc:{table_regrasp:{axis:'x'},branches:[]}},children:[]},
 ]};
 api.task.mockResolvedValue({revision:3,task:{...row,root}});
 request.mockResolvedValue({state:'idle',instruction_presets:presets});
 render(<BridgeSkills {...props()}/>);
 await waitFor(()=>expect(screen.getByLabelText('Task instruction')).toHaveValue('X PICK'));
 expect(screen.queryByLabelText('Pre-roll')).toBeNull();
 expect(screen.getByText(/Recording starts at HOME/)).toHaveTextContent(/route is ready.*final return to HOME/);
 const source=screen.getByLabelText('LeRobot task');
 expect(screen.getByText(/final empty return uses HOMEPOSE/)).toBeVisible();
 fireEvent.change(source,{target:{value:'segment'}});
 expect(screen.getByText(/uses its segment instruction/)).toBeVisible();
 expect(screen.queryByText(/final empty return uses HOMEPOSE/)).toBeNull();
 fireEvent.change(source,{target:{value:'task'}});
 fireEvent.click(button('Arm recording'));
 const arm=request.mock.calls.find(([,options])=>options.body?.command==='arm')[1].body;
 expect(arm).toMatchObject({instruction:'X PICK',instruction_source:'task',cameras:['front','left_wrist','right_wrist']});
 expect(arm).not.toHaveProperty('pre_seconds');
 expect(api.start).not.toHaveBeenCalled();
});
it('shows route preparation without offering to start a second run',async()=>{
 request.mockResolvedValue({state:'armed',start_from_home:true,id:'run',task_id:'pick',revision:3,frames:0,
  message:'Waiting for route and HOME.'});
 render(<BridgeSkills {...props()}/>);
 await screen.findByText('Waiting for route and HOME.');
 expect(screen.queryByText(/Ready to record the next run/)).toBeNull();
 expect(screen.queryByRole('button',{name:'Run robot'})).toBeNull();
 expect(button('Disarm')).toBeEnabled();
});

it('arms and runs the current vision task once per click with five shared skill labels',async()=>{
 const root={id:'sequence',type:'Sequence',params:{},children:[
  {id:'pick-first',type:'MtcTransfer',params:{source:'printer_left',mtc:{start_from_home:true,branches:[]}},children:[]},
  {id:'transfer',type:'MtcTransfer',params:{destination:'utm_platen',mtc:{grasp_profile:'weigh_transfer',table_regrasp:{axis:'y'},branches:[]}},children:[]},
 ]};
 const prompts=['PRINTER PICK','WEIGH','TABLE PLACE','Y PICK','HOMEPOSE'];
 const groups=['printer_pick','weigh','table_place','axis_pick','home'];
 let state={state:'idle',auto_export:true,projects:{xyz:{num_episodes:10,saved:2}},
  instruction_presets:prompts.map((instruction,i)=>({instruction,group:groups[i],...(i===3?{match:{'mtc.table_regrasp.axis':'y'}}:{})}))};
 api.task.mockResolvedValue({revision:3,task:{...row,root}});
 let packet;
 request.mockImplementation(async (_,{body}={})=>{
  if(body?.command==='preview')return {images:{}};
  if(body?.command==='arm'){
   packet=body;
   state={...state,state:'warming',arm_id:'clicked',task_id:body.task_id,revision:body.revision};
  }else if(state.state==='warming')state={...state,state:'armed'};
  return state;
 });
 api.start.mockResolvedValue({id:'run',task_id:'pick',status:'SUCCEEDED'});
 render(<BridgeSkills {...props()}/>);
 await waitFor(()=>expect(button('Next episode →')).toBeEnabled());
 expect(screen.getByLabelText('LeRobot task')).toHaveValue('grouped');
 expect(screen.getByLabelText('Episode count')).toHaveValue(10);
 expect(screen.queryByLabelText('Filter nodes')).toBeNull();
 expect([...screen.getByRole('group',{name:'Skill instructions'}).querySelectorAll('input')].map(x=>x.value)).toEqual(prompts);
 expect(api.start).not.toHaveBeenCalled();
 fireEvent.click(button('Next episode →'));
 await waitFor(()=>expect(api.start).toHaveBeenCalledTimes(1));
 expect(packet).toMatchObject({auto_export:true,action:'next',num_episodes:10,instruction_source:'grouped',
  group_instructions:Object.fromEntries(groups.map((k,i)=>[k,prompts[i]]))});
 expect(api.start).toHaveBeenCalledWith('pick',3,'planning','physical',undefined,undefined);
});

it('does not run a robot when reopening an armed one-click recording',async()=>{
 request.mockImplementation(async(_,{body}={})=>body?.command==='preview'?{images:{}}:
  {state:'armed',auto_export:true,arm_id:'another_tab',task_id:'pick',revision:3});
 render(<BridgeSkills {...props()}/>);
 await screen.findByRole('button',{name:'Run robot'});
 expect(api.start).not.toHaveBeenCalled();
});
it('links the saved project and revision, and only dispatches after an explicit run',async()=>{
 render(<BridgeSkills {...props()}/>);
 await waitFor(()=>expect(button('Arm recording')).toBeEnabled());
 expect(screen.getByLabelText('Project')).toHaveValue('xyz');
 expect(screen.getByLabelText('Saved task').options).toHaveLength(2);
 fireEvent.click(button('Arm recording'));
 const start=await screen.findByRole('button',{name:'Run robot'});
 await waitFor(()=>expect(start).toBeEnabled());
 expect(api.start).not.toHaveBeenCalled();
 api.start.mockResolvedValue({id:'run',task_id:'pick',status:'SUCCEEDED'});
 fireEvent.click(start);
 await waitFor(()=>expect(api.start).toHaveBeenCalledWith('pick',3,'planning','physical',undefined,undefined));
 expect(api.start).toHaveBeenCalledTimes(1);
});
it('preserves a stale editor revision until the operator selects the latest',async()=>{
 render(<BridgeSkills {...props()} selection={{id:'pick',revision:2}}/>);
 const latest=await screen.findByRole('button',{name:'Use latest · r3'});
 expect(button('Arm recording')).toBeDisabled();
 fireEvent.click(latest);
 await waitFor(()=>expect(button('Arm recording')).toBeEnabled());
 expect(api.start).not.toHaveBeenCalled();
});
it('switches project and task inside the page and keeps the next recording controls visible',async()=>{
 const remember=vi.fn();
 api.tasks.mockResolvedValue({tasks:[row,{...row,id:'p1',name:'First'},{...row,id:'p2',name:'Second'}],
  projects:{folders:[{id:'xyz',name:'XYZ'},{id:'more',name:'More'}],assignments:{pick:'xyz',p1:'more',p2:'more'}}});
 request.mockResolvedValue({state:'idle',auto_export:true,datasets:[]});
 render(<BridgeSkills {...props()} remember={remember}/>);
 await waitFor(()=>expect(button('Start recording')).toBeEnabled());
 expect(button('Next episode →')).toBeDisabled();
 const select=(label,name)=>{
  fireEvent.mouseDown(screen.getByLabelText(label),{button:0});
  fireEvent.click(button(name));
 };
 select('Project','More');
 select('Saved task','Second · r3');
 select('Project','XYZ');
 select('Project','More');
 expect(screen.getByLabelText('Saved task')).toHaveValue('p2');
 expect(remember).toHaveBeenLastCalledWith({project:'more',id:'p2',revision:3});
 expect(api.start).not.toHaveBeenCalled();
});

it('selects the complete project dataset after a single recording click without starting training',async()=>{
 const p=props();
 const dataset={repo_id:'skills-train/project-a',project_id:'xyz',cameras:['front'],ready:true,split:'train',total_frames:120,total_episodes:1};
 const item={id:'recorded',project_id:'xyz',task_id:'pick',state:'review',dataset_id:dataset.repo_id,
  profile:{arm:'right'},metadata:{split:'train'},label_revision:1,package:'/demo/r1',segments:[],frames:0};
 const initial={state:'idle',auto_export:true};
 let station=initial;
 request.mockImplementation(async (_,{body}={})=>{
  if(body?.command==='arm'){
   expect(body).toMatchObject({task_id:'pick',action:'start',auto_export:true,split:'train'});
   station={...initial,state:'armed',task_id:'pick',arm_id:'click',revision:3};
  }
  if(body?.command==='preview')return {images:{}};
  if(body?.command==='detail')return item;
  return station;
 });
 api.start.mockImplementation(async()=>{
  station={...initial,projects:{xyz:{saved:1}},datasets:[dataset],takes:[item]};
  return {id:item.id,task_id:'pick',status:'SUCCEEDED'};
 });
 render(<BridgeSkills {...p}/>);
 await waitFor(()=>expect(button('Start recording')).toBeEnabled());
 fireEvent.click(button('Start recording'));
 await screen.findByText('Ready for training',{}, {timeout:4000});
 await waitFor(()=>expect(p.handoff).toHaveBeenCalledWith('prepare',dataset));
 expect(button('Next episode →')).toBeEnabled();
 fireEvent.click(button('Use for training'));
 expect(p.handoff).toHaveBeenLastCalledWith('train',dataset);
 expect(api.start).toHaveBeenCalledTimes(1);
});

it('updates a selected episode when reviewed instructions arrive after export',async()=>{
 let revision=1;
 const take=()=>({id:'demo',task_id:'pick',state:'review',profile:{arm:'left'},
  metadata:{split:'train',instruction_source:'grouped'},label_revision:revision,
  frames:30,segments:[],groups:[{skill:'home',start:0,end:30,
   instruction:revision===1?'HOMEPOSE':'Return the left arm to HOMEPOSE.'}]});
 request.mockImplementation(async(_,{body}={})=>{
  if(body?.command==='detail')return take();
  if(body?.command==='frame')return {image:'frame'};
  return {state:'idle',collection:{active:true},takes:[take()]};
 });
 render(<BridgeSkills {...props()}/>);
 expect(await screen.findByDisplayValue('HOMEPOSE')).toBeInTheDocument();
 revision=2;
 expect(await screen.findByDisplayValue('Return the left arm to HOMEPOSE.',{}, {timeout:3500})).toBeInTheDocument();
 expect(api.start).not.toHaveBeenCalled();
});

it.each(['train','holdout'])('hands off the saved %s export without starting training',async split=>{
 const p=props();
 const item={id:'demo',task_id:'pick',state:'review',profile:{arm:'right'},metadata:{split},
  label_revision:2,package:'/demo/r2',segments:[],frames:0};
 request.mockImplementation(async (_,{body})=>body?.command==='detail'?item:{state:'idle',takes:[item]});
 render(<BridgeSkills {...p}/>);
 fireEvent.click(await screen.findByRole('button',{name:'Open in Dataset Manage'}));
 expect(p.handoff).toHaveBeenCalledWith('datasets',item);
 if(split==='train'){
  fireEvent.click(button('Use for training'));
  expect(p.handoff).toHaveBeenCalledWith('train',item);
 }else expect(screen.queryByText('Use for training')).toBeNull();
 expect(api.start).not.toHaveBeenCalled();
});

it('links each incoming recording to a reset for its own bed without dispatching a manual run',async()=>{
 const route=(source,destination)=>({source,destination});
 const l='printer_left',r='printer_right',u='utm_platen';
 api.tasks.mockResolvedValue({projects:{folders:[{id:'abc',name:'Training'}],assignments:{pick:'abc',y:'abc'}},
  tasks:[{...row,transfer:route(l,u)},{...row,id:'y',name:'Pick Y',transfer:route(r,u)},
   {...row,id:'r',name:'Reset right',transfer:route(u,r)},{...row,id:'l',name:'Reset left',transfer:route(u,l)},
   {...row,id:'rescue',name:'Recover',transfer:route('table',u)}]});
 const idle={state:'idle',auto_export:true,projects:{abc:{saved:1,num_episodes:4}}};
 request.mockResolvedValue(idle);
 render(<BridgeSkills {...props()}/>);
 fireEvent.click(await screen.findByLabelText('Auto Reset'));
 fireEvent.click(button('Add next task'));
 expect(screen.getByLabelText('Reset to Right bed')).toHaveValue('r');
 expect(screen.getByLabelText('After a missed table pickup')).toHaveValue('rescue');
 fireEvent.click(screen.getByLabelText('Reset before first episode'));
 fireEvent.click(button('Start auto collection'));
 await waitFor(()=>expect(request).toHaveBeenCalledWith('/skills',expect.objectContaining({body:expect.objectContaining({
  command:'auto_start',reset_first:true,table_recovery:{task_id:'rescue',revision:3},sequence:[
   {task_id:'pick',revision:3,reset:{task_id:'l',revision:3}},
   {task_id:'y',revision:3,reset:{task_id:'r',revision:3}}]})})));
 expect(api.start).not.toHaveBeenCalled();
});
