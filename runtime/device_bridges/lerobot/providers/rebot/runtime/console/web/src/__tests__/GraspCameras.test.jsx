import {fireEvent,render,screen,within} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import GraspCameras from '../components/GraspCameras';
import {api} from '../api';
vi.mock('../api',()=>({api:{cameraStatus:vi.fn(),configureCamera:vi.fn()}}));
const ids=['d555','d405_left','d405_right'];
const labels=['Overhead D555','Left wrist D405','Right wrist D405'];
const snapshot=()=>({available:true,busy:false,timestamp:Date.now()/1000,cameras:Object.fromEntries(ids.map(id=>[id,{mode:'connected',state:'streaming',last_frame_at:Date.now()/1000-.2,error:'',in_use:false}]))});
beforeEach(()=>vi.resetAllMocks());
it('shows Vision with live frames and independent disconnect/reconnect',async()=>{
 const state=snapshot();api.cameraStatus.mockResolvedValue(state);
 api.configureCamera.mockImplementation(async(id,mode)=>({...state,cameras:{...state.cameras,[id]:{mode,state:mode==='disabled'?'disabled':'connecting',last_frame_at:null}}}));
 render(<GraspCameras/>);
 expect(await screen.findByRole('heading',{name:'Vision'})).toBeVisible();
 for(const label of labels){
  const row=screen.getByRole('rowheader',{name:label}).closest('tr');
  expect(within(row).getByText(/Receiving/)).toBeVisible();
  expect(within(row).getByRole('button',{name:`${label} Disconnect`})).toBeEnabled();
 }
 fireEvent.click(screen.getByRole('button',{name:'Left wrist D405 Disconnect'}));
 const connect=screen.getByRole('button',{name:'Left wrist D405 Connect'});
 await vi.waitFor(()=>expect(connect).toBeEnabled());
 expect(api.configureCamera).toHaveBeenLastCalledWith('d405_left','disabled');
 fireEvent.click(connect);
 await vi.waitFor(()=>expect(api.configureCamera).toHaveBeenLastCalledWith('d405_left','connected'));
 expect(await screen.findByText('Connecting')).toBeVisible();
});
it('keeps all camera rows visible when status is unavailable',async()=>{
 api.cameraStatus.mockResolvedValue({available:false,message:'Worker offline'});render(<GraspCameras/>);
 await screen.findByText('Worker offline');
 expect(screen.getByText(/check Vision workers/)).toBeVisible();
 const nav=screen.getByRole('navigation',{name:'Vision tools'});
 expect(within(nav).getByRole('link',{name:'Cameras'})).toHaveAttribute('aria-current','page');
 expect(within(nav).getAllByRole('link').map(a=>a.hash)).toEqual(['','#vision','#grasp-models','#grasp-stls']);
 expect(api.configureCamera).not.toHaveBeenCalled();
 for(const label of labels){
  const row=screen.getByRole('rowheader',{name:label}).closest('tr');
  expect(within(row).getByText('Status unavailable')).toBeVisible();
  expect(within(row).getByRole('button',{name:`${label} Connect`})).toBeDisabled();
 }
});
it('reports errors and permits connection retry',async()=>{
 const state=snapshot();state.cameras.d405_right.state='error';state.cameras.d405_right.error='USB disconnected';
 api.cameraStatus.mockResolvedValue(state);render(<GraspCameras/>);
 expect(await screen.findByText('USB disconnected')).toBeVisible();
 expect(screen.getByRole('button',{name:'Right wrist D405 Connect'})).toBeEnabled();
});
it('locks connection changes during an active workflow',async()=>{
 api.cameraStatus.mockResolvedValue(snapshot());render(<GraspCameras activeRun={{id:'running'}}/>);
 await screen.findByRole('rowheader',{name:'Overhead D555'});
 for(const label of labels)expect(screen.getByRole('button',{name:`${label} Disconnect`})).toBeDisabled();
});
