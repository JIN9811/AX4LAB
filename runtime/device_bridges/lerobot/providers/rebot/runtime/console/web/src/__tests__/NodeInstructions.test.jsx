import {render,screen,fireEvent,waitFor} from '@testing-library/react';
import {expect,it,vi} from 'vitest';
import {request} from '../api';
import PhysicalSkills from '../components/PhysicalSkills';
import {createFaceTransferSpec} from '../mtcSpec';
vi.mock('../api',()=>({request:vi.fn()}));

it('arms selected cameras and a revision-specific node instruction independently of task edits',async()=>{
 const transfer=id=>({id,type:'MtcTransfer',label:id,params:{arm:id,mtc:createFaceTransferSpec(label=>label)},children:[]});
 const task={id:'two-arms',name:'Pick',root:{type:'Fallback',id:'auto',params:{},children:[transfer('left'),transfer('right')]}};
 const original=structuredClone(task);
 request.mockImplementation(async (_,opts)=>opts.body?{state:'warming'}:{state:'idle'});
 render(<PhysicalSkills task={task} revision={4} workspace={{visible:true}} physical/>);
 const arm=screen.getByRole('button',{name:'Arm recording'});
 await waitFor(()=>expect(arm).toBeEnabled());
 const path='right/utm-specimen/utm-close';
 fireEvent.change(screen.getByLabelText('Instruction for '+path),{target:{value:'Grip with right arm.'}});
 expect(screen.getByLabelText('Instruction for left/utm-specimen/utm-close').value).not.toBe('Grip with right arm.');
 fireEvent.click(screen.getByLabelText(/Left wrist/));
 fireEvent.change(screen.getByLabelText('Pre-roll'),{target:{value:'2'}});
 fireEvent.click(arm);
 const posts=request.mock.calls.filter(([,options])=>options.body);
 expect(posts).toHaveLength(1);
 expect(posts[0][1].body).toMatchObject({command:'arm',revision:4,cameras:['front','right_wrist'],pre_seconds:2,node_instructions:{[path]:'Grip with right arm.'}});
 expect(task).toEqual(original);
 await screen.findByText('Warming');
});
