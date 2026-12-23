import {act,fireEvent,render,screen,within} from '@testing-library/react';
import {afterEach,beforeEach,expect,it,vi} from 'vitest';
import GraspModels from '../components/GraspModels';
import {LocaleProvider} from '../i18n';
import {api} from '../api';

vi.mock('../api',()=>({api:{graspModelStatus:vi.fn(),changeGraspModel:vi.fn(),selectGraspBackend:vi.fn()}}));

const backends={graspnet:['graspnet'],yolo_obb:['yolo'],yolo_foundationpose:['yolo','foundationpose']};
const unloaded={loaded:false,pid:null,version:null};
const snapshot=(overrides={})=>({
 available:true, backend:'yolo_obb', state:'ready', backends, error:'',
 models:{graspnet:{...unloaded},yolo:{loaded:true,pid:123,version:'best-obb.pt'},foundationpose:{...unloaded}},
 ...overrides,
});
const show=(props={})=>render(<LocaleProvider><GraspModels {...props}/></LocaleProvider>);
const button=name=>screen.getByRole('button',{name});
const row=name=>screen.getByRole('rowheader',{name}).closest('tr');

beforeEach(()=>{vi.resetAllMocks();localStorage.setItem('ax4lab-console-locale-v1','en');});
afterEach(()=>vi.unstubAllGlobals());

it('loads and unloads one model independently after worker acknowledgement',async()=>{
 let finish;
 const initial=snapshot();
 const loaded=snapshot({models:{...initial.models,graspnet:{loaded:true,pid:456,version:'graspnet.tar'}}});
 api.graspModelStatus.mockResolvedValue(initial);
 api.changeGraspModel.mockReturnValueOnce(new Promise(resolve=>{finish=resolve;})).mockResolvedValueOnce(initial);
 show();
 await screen.findByRole('columnheader',{name:'Version'});
 expect(within(row('YOLO')).getByText('best-obb.pt')).toBeVisible();
 expect(within(row('GraspNet')).getByText('Not reported')).toBeVisible();
 fireEvent.click(button('Load GraspNet'));
 expect(screen.getByText('Waiting for the worker to finish loading…')).toBeVisible();
 expect(within(row('GraspNet')).getByText('Unloaded')).toBeVisible();
 expect(button('Unload YOLO')).toBeDisabled();
 await act(()=>finish(loaded));
 expect(within(row('GraspNet')).getByText('456')).toBeVisible();
 fireEvent.click(button('Unload GraspNet'));
 await screen.findByRole('button',{name:'Load GraspNet'});
 expect(within(row('YOLO')).getByText('Resident')).toBeVisible();
 expect(api.changeGraspModel.mock.calls).toEqual([['load','graspnet'],['unload','graspnet']]);
});

it('applies a backend explicitly, keeping partially loaded dependencies visible',async()=>{
 const partial=snapshot({backend:'yolo_foundationpose',state:'partial'});
 api.graspModelStatus.mockResolvedValue(snapshot());
 api.selectGraspBackend.mockResolvedValue(partial);
 show();
 const select=await screen.findByLabelText('Choose backend');
 expect([...select.options].map(option=>option.text)).toEqual(['GraspNet','YOLO OBB','YOLO + FoundationPose']);
 fireEvent.change(select,{target:{value:'yolo_foundationpose'}});
 expect(api.selectGraspBackend).not.toHaveBeenCalled();
 expect(screen.getByText('YOLO OBB',{selector:'dd'})).toBeVisible();
 fireEvent.click(button('Apply backend'));
 expect(await screen.findByText('Partially loaded')).toBeVisible();
 expect(screen.getByText('YOLO + FoundationPose',{selector:'dd'})).toBeVisible();
 expect(within(row('FoundationPose')).getByText('Unloaded')).toBeVisible();
 expect(button('Load active backend models')).toBeEnabled();
 expect(button('Unload active backend models')).toBeEnabled();
 expect(api.selectGraspBackend).toHaveBeenCalledWith('yolo_foundationpose');
 expect(api.changeGraspModel).not.toHaveBeenCalled();
});

it('retains group load and unload for legacy workers',async()=>{
 const legacy={available:true,backend:'yolo_obb',state:'unloaded',models:{yolo:unloaded}};
 api.graspModelStatus.mockResolvedValue(legacy);
 api.changeGraspModel.mockResolvedValueOnce({...legacy,state:'ready',models:{yolo:{loaded:true,pid:123}}})
  .mockResolvedValueOnce(legacy);
 show();
 await screen.findByText('This worker supports group controls only.');
 expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
 expect(screen.queryByRole('button',{name:'Load YOLO'})).not.toBeInTheDocument();
 fireEvent.click(button('Load active backend models'));
 expect(await screen.findByText('Resident')).toBeVisible();
 fireEvent.click(button('Unload active backend models'));
 expect(await screen.findByText('Model unload completed.')).toBeVisible();
 expect(api.changeGraspModel.mock.calls).toEqual([['load'],['unload']]);
});

it.each([
 ['rejected',()=>Promise.reject(new Error('Worker failed')),'Worker failed'],
 ['loading',()=>Promise.resolve(snapshot({state:'loading'})),'Worker did not confirm the requested model state.'],
 ['wrong model state',()=>Promise.resolve(snapshot()),'Worker did not confirm the requested model state.'],
])('does not announce completion for a %s mutation',async(_reason,response,diagnostic)=>{
 api.graspModelStatus.mockResolvedValue(snapshot());
 api.changeGraspModel.mockImplementation(response);
 show();
 fireEvent.click(await screen.findByRole('button',{name:'Load GraspNet'}));
 expect(await screen.findByRole('alert')).toHaveTextContent(diagnostic);
 expect(screen.queryByText('Model load completed.')).not.toBeInTheDocument();
});

it('leaves backend and model changes disabled during a workflow and when offline',async()=>{
 api.graspModelStatus.mockResolvedValue(snapshot());
 const first=show({activeRun:{id:'run'}});
 await screen.findByRole('rowheader',{name:'YOLO'});
 expect(screen.getByLabelText('Choose backend')).toBeDisabled();
 expect(button('Unload YOLO')).toBeDisabled();
 expect(button('Unload active backend models')).toBeDisabled();
 first.unmount();
 api.graspModelStatus.mockResolvedValue({available:false,message:'Worker offline'});
 show();
 await screen.findByText('Worker offline');
 expect(button('Load active backend models')).toBeDisabled();
 expect(button('Unload active backend models')).toBeDisabled();
});

it('shows inactive worker transitions and blocks competing changes',async()=>{
 const initial=snapshot();
 api.graspModelStatus.mockResolvedValue(snapshot({models:{...initial.models,graspnet:{...unloaded,state:'loading'}}}));
 show();
 await screen.findByRole('rowheader',{name:'GraspNet'});
 expect(within(row('GraspNet')).getByText('Loading')).toBeVisible();
 expect(button('Unload YOLO')).toBeDisabled();
 expect(screen.getByLabelText('Choose backend')).toBeDisabled();
});

it('shows a model error while confirming an independent model change',async()=>{
 const initial=snapshot();
 const models={...initial.models,yolo:{...unloaded,state:'error',error:'Model worker exited'}};
 const failure=snapshot({state:'error',error:'yolo: Model worker exited',models});
 api.graspModelStatus.mockResolvedValue(failure);
 api.changeGraspModel.mockResolvedValue({...failure,models:{...models,graspnet:{loaded:true,pid:456,state:'ready'}}});
 show();
 fireEvent.click(await screen.findByRole('button',{name:'Load GraspNet'}));
 expect(await screen.findByText('Model load completed.')).toBeVisible();
 expect(within(row('GraspNet')).getByText('456')).toBeVisible();
 expect(within(row('YOLO')).getByText('Model worker exited')).toBeVisible();
});

it('uses the saved Korean locale for model status and individual actions',async()=>{
 localStorage.setItem('ax4lab-console-locale-v1','ko');
 api.graspModelStatus.mockResolvedValue(snapshot({backend:'yolo_foundationpose',state:'partial'}));
 show();
 expect(await screen.findByRole('columnheader',{name:'버전'})).toBeVisible();
 expect(screen.getByText('일부 로드됨')).toBeVisible();
 expect(button('FoundationPose 로드')).toBeEnabled();
 expect(screen.getByRole('link',{name:'카메라'})).toHaveAttribute('href','#vision');
 expect(screen.getByRole('link',{name:'작업 편집기'})).toHaveAttribute('href','#');
});

it('sends scoped and group mutations to their HTTP endpoints',async()=>{
 const {api:client}=await vi.importActual('../api');
 const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({token:'test'})});
 vi.stubGlobal('fetch',fetch);
 await client.changeGraspModel('load','foundationpose');
 await client.changeGraspModel('unload','graspnet');
 await client.selectGraspBackend('yolo_obb');
 await client.changeGraspModel('unload');
 const requests=fetch.mock.calls.slice(1).map(([url,options])=>[url,options.method,JSON.parse(options.body)]);
 expect(requests).toEqual([
  ['/api/grasp/models/foundationpose/load','POST',{}],['/api/grasp/models/graspnet/unload','POST',{}],
  ['/api/grasp/models/backend','POST',{backend:'yolo_obb'}],['/api/grasp/models/unload','POST',{}],
 ]);
});
