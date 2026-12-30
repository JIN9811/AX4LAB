import {fireEvent,render,screen} from '@testing-library/react';
import {expect,it,vi} from 'vitest';
import {api} from '../api';
import {VlaFields,LiveInstruction} from '../components/VlaFields';

vi.mock('../api',()=>({api:{
 vlaOptions:async()=>({state:'ready',targets:{compute:'Compute',gpu:'Remote GPU'},managed:['gpu'],models:[]}),
 recordingCatalog:async()=>({instruction_presets:[{instruction:'X PICK'},{instruction:'Y PICK'},{instruction:'HOMEPOSE'}],
  takes:[{package:'r1',metadata:{instruction_source:'task',split:'train',instruction:'Move to tray'}},
         {package:'r2',metadata:{instruction_source:'task',split:'holdout',instruction:'Unseen task'}}]}),
 instruction:vi.fn(async (_,data)=>data),
}}));

it('reuses the same instructions on a playback node without switching models or executing',async()=>{
 const update=vi.fn();
 const params={operation:'play',target:'local',model:'',duration_s:15,task_instruction:'Other'};
 render(<VlaFields params={params} update={update}/>);
 await screen.findByRole('option',{name:'Move to tray'});
 expect(screen.queryByText('Unseen task')).toBeNull();
 const menu=screen.getByLabelText('Recording instructions');
 fireEvent.change(menu,{target:{value:'X PICK'}});
 fireEvent.change(menu,{target:{value:'Y PICK'}});
 expect(update.mock.calls).toEqual([[{task_instruction:'X PICK'}],[{task_instruction:'Y PICK'}]]);
 fireEvent.change(menu,{target:{value:'HOMEPOSE'}});
 expect(update).toHaveBeenLastCalledWith({task_instruction:'HOMEPOSE'});
 expect(api.instruction).not.toHaveBeenCalled();
});

it('changes compute host without binding a robot or carrying a local model over',async()=>{
 const update=vi.fn();
 const params={operation:'load',target:'local',model:'/example/model.safetensors'};
 const {rerender}=render(<VlaFields params={params} update={update}/>);
 await screen.findByRole('option',{name:'Compute'});
 fireEvent.change(screen.getByLabelText('Inference server'),{target:{value:'compute'}});
 expect(update).toHaveBeenCalledWith({target:'compute',model:''});
 rerender(<VlaFields params={{...params,...update.mock.calls[0][0]}} update={update}/>);
 expect(screen.queryByLabelText('Model file')).toBeNull();
 rerender(<VlaFields params={{...params,target:'gpu',model:''}} update={update}/>);
 fireEvent.change(screen.getByLabelText('Model file'),{target:{value:'/data/model.safetensors'}});
 expect(update).toHaveBeenLastCalledWith({model:'/data/model.safetensors'});
});

it('sends a live instruction only to the current playback',async()=>{
 const vla={node_id:'a',play_id:'p1',task_instruction:'pick'};
 render(<LiveInstruction run={{id:'r',vla}}/>);
 fireEvent.change(await screen.findByLabelText('Recording instructions'),{target:{value:'Y PICK'}});
 expect(screen.getByLabelText('Live instruction')).toHaveValue('Y PICK');
 expect(api.instruction).not.toHaveBeenCalled();
 fireEvent.change(screen.getByLabelText('Live instruction'),{target:{value:'place'}});
 fireEvent.click(screen.getByText('Apply instruction'));
 await screen.findByText('Instruction accepted');
 expect(api.instruction).toHaveBeenCalledWith('r',{...vla,task_instruction:'place'});
 expect(vla.task_instruction).toBe('pick');
});
