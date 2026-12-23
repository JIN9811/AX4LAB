import {fireEvent,render,screen,waitFor,within} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import {api} from '../api';
import GraspStls from '../components/GraspStls';
import {LocaleProvider} from '../i18n';

vi.mock('../api',()=>({api:{graspStls:vi.fn(),uploadGraspStl:vi.fn(),applyGraspStl:vi.fn(),deleteGraspStl:vi.fn()}}));

const first={id:'a', name:'specimen.stl', dimensions_m:[0.12,0.05,0.003], scale_to_m:0.001};
const second={id:'b', name:'시편 2.stl', dimensions_m:[0.1,0.02,0.003], scale_to_m:0.0256};
let catalog;
beforeEach(()=>{
 vi.resetAllMocks();
 localStorage.setItem('ax4lab-console-locale-v1','en');
 catalog={active_id:first.id,items:[first]};
 api.graspStls.mockImplementation(async()=>({...catalog,items:[...catalog.items]}));
});
function open(props={}) {return render(<LocaleProvider><GraspStls {...props}/></LocaleProvider>);}
function choose(name) {
 const file=new File([new Uint8Array([0,128,255])],name);
 fireEvent.change(screen.getByLabelText('STL file'),{target:{files:[file]}});
 return file;
}

it('uploads in the chosen units, shows the dimensions, and applies only on request',async()=>{
 api.uploadGraspStl.mockImplementation(async()=>{catalog.items.push(second);return second;});
 api.applyGraspStl.mockImplementation(async id=>{catalog.active_id=id;return {active_id:id,item:second};});
 open();
 await screen.findByText('120 × 50 × 3 mm');
 expect(screen.getByRole('button',{name:'Delete specimen.stl'})).toBeDisabled();
 expect(screen.getByLabelText('STL units')).toHaveValue('0.001');
 const file=choose(second.name);
 fireEvent.change(screen.getByLabelText('STL units'),{target:{value:'custom'}});
 const scale=screen.getByLabelText('Meters per STL unit');
 fireEvent.change(scale,{target:{value:'0'}});
 expect(screen.getByRole('button',{name:'Upload STL'})).toBeDisabled();
 fireEvent.change(scale,{target:{value:'0.0256'}});
 fireEvent.click(screen.getByRole('button',{name:'Upload STL'}));
 const apply=await screen.findByRole('button',{name:'Apply 시편 2.stl'});
 expect(api.uploadGraspStl).toHaveBeenCalledWith(file,0.0256);
 expect(api.applyGraspStl).not.toHaveBeenCalled();
 fireEvent.click(apply);
 await waitFor(()=>expect(screen.getByRole('button',{name:'Delete 시편 2.stl'})).toBeDisabled());
 expect(api.applyGraspStl).toHaveBeenCalledWith('b');
 expect(screen.getByRole('button',{name:'Delete specimen.stl'})).toBeEnabled();
});

it('requires confirmation to delete and reads the list again after a conflicting change',async()=>{
 catalog.items.push(second);
 api.deleteGraspStl.mockImplementation(async()=>{catalog.active_id=second.id;throw new Error('STL is active.');});
 open();
 const remove=await screen.findByRole('button',{name:'Delete 시편 2.stl'});
 fireEvent.click(remove);
 let dialog=screen.getByRole('dialog');
 expect(dialog).toHaveTextContent(second.name);
 fireEvent.click(within(dialog).getByRole('button',{name:'Cancel'}));
 expect(api.deleteGraspStl).not.toHaveBeenCalled();
 fireEvent.click(remove);
 dialog=screen.getByRole('dialog');
 fireEvent.click(within(dialog).getByRole('button',{name:'Delete permanently'}));
 await screen.findByText('STL is active.');
 await waitFor(()=>expect(remove).toBeDisabled());
 expect(api.deleteGraspStl).toHaveBeenCalledTimes(1);
});

it('recovers from a catalog error, rejects non-STL files, and blocks apply during a run',async()=>{
 api.graspStls.mockRejectedValueOnce(new Error('Offline'));
 catalog.active_id=null;
 open({activeRun:{id:'running'}});
 await screen.findByText('Offline');
 fireEvent.click(screen.getByRole('button',{name:'Refresh'}));
 const apply=await screen.findByRole('button',{name:'Apply specimen.stl'});
 expect(apply).toBeDisabled();
 choose('wrong.obj');
 expect(screen.getByRole('alert')).toHaveTextContent('Choose a file with the .stl extension.');
 expect(screen.getByRole('button',{name:'Upload STL'})).toBeDisabled();
});

it('locks the form during upload and preserves the file for a retry after an error',async()=>{
 let rejectUpload;
 api.uploadGraspStl.mockReturnValueOnce(new Promise((_,reject)=>{rejectUpload=reject;}));
 open();
 await screen.findByText('120 × 50 × 3 mm');
 const file=choose('sample.STL');
 fireEvent.click(screen.getByRole('button',{name:'Upload STL'}));
 expect(screen.getByLabelText('STL file')).toBeDisabled();
 expect(api.uploadGraspStl).toHaveBeenCalledWith(file,0.001);
 rejectUpload(new Error('Invalid geometry.'));
 await screen.findByText('Invalid geometry.');
 expect(screen.getByRole('button',{name:'Upload STL'})).toBeEnabled();
 expect(screen.getByLabelText('STL file').files[0]).toBe(file);
});
