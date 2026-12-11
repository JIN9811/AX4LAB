import {fireEvent,render,screen,within} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import GraspCameras from '../components/GraspCameras';
import {api} from '../api';
vi.mock('../api',()=>({api:{cameraStatus:vi.fn(),configureCamera:vi.fn()}}));
const ids=['d555','d405_left','d405_right'];
const labels=['상부 D555','왼손목 D405','오른손목 D405'];
const snapshot=()=>({available:true,busy:false,timestamp:Date.now()/1000,cameras:Object.fromEntries(ids.map(id=>[id,{mode:'connected',state:'streaming',last_frame_at:Date.now()/1000-.2,error:'',in_use:false}]))});
beforeEach(()=>vi.resetAllMocks());
it('shows Vision with live frames and independent disconnect/reconnect',async()=>{
 const state=snapshot();api.cameraStatus.mockResolvedValue(state);
 api.configureCamera.mockImplementation(async(id,mode)=>({...state,cameras:{...state.cameras,[id]:{mode,state:mode==='disabled'?'disabled':'connecting',last_frame_at:null}}}));
 render(<GraspCameras/>);
 expect(await screen.findByRole('heading',{name:'비전'})).toBeVisible();
 for(const label of labels){
  const row=screen.getByRole('rowheader',{name:label}).closest('tr');
  expect(within(row).getByText(/수신 중/)).toBeVisible();
  expect(within(row).getByRole('button',{name:`${label} 카메라 해제`})).toBeEnabled();
 }
 fireEvent.click(screen.getByRole('button',{name:'왼손목 D405 카메라 해제'}));
 const connect=screen.getByRole('button',{name:'왼손목 D405 카메라 연결'});
 await vi.waitFor(()=>expect(connect).toBeEnabled());
 expect(api.configureCamera).toHaveBeenLastCalledWith('d405_left','disabled');
 fireEvent.click(connect);
 await vi.waitFor(()=>expect(api.configureCamera).toHaveBeenLastCalledWith('d405_left','connected'));
 expect(await screen.findByText('연결 중')).toBeVisible();
});
it('keeps all camera rows visible when status is unavailable',async()=>{
 api.cameraStatus.mockResolvedValue({available:false,message:'Worker offline'});render(<GraspCameras/>);
 await screen.findByText('Worker offline');
 for(const label of labels){
  const row=screen.getByRole('rowheader',{name:label}).closest('tr');
  expect(within(row).getByText('상태 수신 끊김')).toBeVisible();
  expect(within(row).getByRole('button',{name:`${label} 카메라 연결`})).toBeDisabled();
 }
});
it('reports errors and permits connection retry',async()=>{
 const state=snapshot();state.cameras.d405_right.state='error';state.cameras.d405_right.error='USB disconnected';
 api.cameraStatus.mockResolvedValue(state);render(<GraspCameras/>);
 expect(await screen.findByText('USB disconnected')).toBeVisible();
 expect(screen.getByRole('button',{name:'오른손목 D405 카메라 연결'})).toBeEnabled();
});
it('locks connection changes during an active workflow',async()=>{
 api.cameraStatus.mockResolvedValue(snapshot());render(<GraspCameras activeRun={{id:'running'}}/>);
 await screen.findByRole('rowheader',{name:'상부 D555'});
 for(const label of labels)expect(screen.getByRole('button',{name:`${label} 카메라 해제`})).toBeDisabled();
});
