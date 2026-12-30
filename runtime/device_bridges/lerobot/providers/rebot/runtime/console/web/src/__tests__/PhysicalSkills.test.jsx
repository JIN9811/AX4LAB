import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import {LocaleProvider} from '../i18n';
import PhysicalSkills from '../components/PhysicalSkills';
import {request} from '../api';
vi.mock('../api',()=>({request:vi.fn()}));

const task={id:'transfer',name:'Transfer a specimen'};
const mount=()=>render(<LocaleProvider><PhysicalSkills task={task} revision={3} physical/></LocaleProvider>);
const click=name=>fireEvent.click(screen.getByRole('button',{name}));
beforeEach(()=>{vi.resetAllMocks();});

it('arms only the saved revision and never starts a robot run',async()=>{
 const state={state:'idle',slots:[{task_id:'transfer',seed_id:'S01',condition:'nominal',split:'train'}]};
 request.mockImplementation(async (_,opts)=>opts.body?{state:'warming'}:state);
 mount();
 click('Physical Skills');
 await screen.findByText('Idle');
 fireEvent.change(screen.getByLabelText('Dataset'),{target:{value:'S01'}});
 click('Arm recording');
 const calls=request.mock.calls.filter(([,options])=>options.body);
 expect(calls).toHaveLength(1);
 expect(calls[0][0]).toBe('/skills');
 expect(calls[0][1].body).toMatchObject({command:'arm',task_id:task.id,revision:3,seed_id:'S01'});
});

it('saves the chosen range as one prompt without merging its node annotations',async()=>{
 const segments=[{start:0,end:12,skill:'a',instruction:'Approach'},{start:12,end:27,skill:'b',instruction:'Lift'}];
 const item={id:'test',task_id:task.id,state:'review',profile:{arm:'right'},started_at:'2026-12-29T00:00:00Z',
  label_revision:1,frames:27,fps:30,pre_frames:3,metadata:{instruction:'Transfer',split:'train'},segments};
 const posts=[];
 request.mockImplementation(async (_,{body})=>{
  if(body?.command==='detail')return item;
  if(body?.command==='frame')return {image:'data:image/jpeg;base64,AA=='};
  if(body?.command==='label'){posts.push(body);return {...item,label_revision:2};}
  return {state:'idle',takes:[item]};
 });
 mount();click('Physical Skills');
 const slider=await screen.findByLabelText('Frame');
 fireEvent.change(slider,{target:{value:4}});click('Start here');
 fireEvent.change(slider,{target:{value:24}});click('End here');
 fireEvent.change(screen.getAllByLabelText('LeRobot task')[1],{target:{value:'task'}});
 fireEvent.change(screen.getByLabelText('Episode instruction'),{target:{value:'Move to tray'}});
 click('Save instructions');
 await waitFor(()=>expect(posts).toHaveLength(1));
 expect(posts[0]).toMatchObject({training_range:{start:4,end:25},instruction_source:'task',
  instruction:'Move to tray',segments,label_revision:1});
});

it('uses the recorded HOME setting when reviewing another task and keeps per-segment labels editable',async()=>{
 const item={id:'recorded',task_id:'other',state:'review',profile:{arm:'left'},started_at:'2026-12-29T00:00:00Z',
  label_revision:0,frames:45,fps:30,pre_frames:0,
  metadata:{instruction:'Y PICK',instruction_source:'task',start_from_home:true,split:'train'},
  segments:[{start:0,end:30,skill:'pick',instruction:'Grasp'},{start:30,end:45,skill:'home',instruction:'HOMEPOSE'}]};
 request.mockImplementation(async (_,{body})=>{
  if(body?.command==='detail')return item;
  if(body?.command==='frame')return {image:'data:image/jpeg;base64,AA=='};
  return {state:'idle',takes:[item]};
 });
 mount();click('Physical Skills');
 await screen.findByLabelText('Frame');
 expect(screen.getByLabelText('Pre-roll')).toHaveValue('1');
 expect(screen.getByLabelText('Episode instruction')).toHaveValue('Y PICK');
 expect(screen.getByText(/final empty return uses HOMEPOSE/)).toBeVisible();
 fireEvent.change(screen.getAllByLabelText('LeRobot task')[1],{target:{value:'segment'}});
 expect(screen.queryByText(/final empty return uses HOMEPOSE/)).toBeNull();
 expect(screen.getByLabelText('instruction 2')).toHaveValue('HOMEPOSE');
 expect(screen.getByLabelText('instruction 2')).toBeEnabled();
});

it('splits and relabels without changing the motion, then exports the saved annotation revision',async()=>{
 let item={id:'abc',task_id:task.id,state:'review',profile:{arm:'left'},started_at:'2026-12-28T00:00:00Z',
  label_revision:0,frames:60,fps:30,pre_frames:30,metadata:{instruction:'Pick',split:'holdout'},
  segments:[{start:0,end:60,skill:'pick',instruction:'Pick the specimen.'}]};
 const calls=[];
 request.mockImplementation(async (_,{body})=>{
  if(body)calls.push(body);
  if(body?.command==='detail')return item;
  if(body?.command==='frame')return {image:'data:image/jpeg;base64,AA=='};
  if(body?.command==='label'){item={...item,segments:body.segments,label_revision:1};return item;}
  return {state:'idle',takes:[item]};
 });
 mount();click('Physical Skills');
 const range=await screen.findByLabelText('Frame');
 fireEvent.change(range,{target:{value:30}});
 click('Split here');
 fireEvent.change(screen.getByLabelText('instruction 2'),{target:{value:'Withdraw the specimen.'}});
 expect(screen.getByText('Export LeRobot')).toBeDisabled();
 click('Save instructions');
 await waitFor(()=>expect(screen.getByText('Export LeRobot')).toBeEnabled());
 expect(calls.find(x=>x.command==='label').segments.map(s=>[s.start,s.end])).toEqual([[0,30],[30,60]]);
 click('Export LeRobot');
 expect(calls).toContainEqual({command:'export',id:'abc',label_revision:1});
});
