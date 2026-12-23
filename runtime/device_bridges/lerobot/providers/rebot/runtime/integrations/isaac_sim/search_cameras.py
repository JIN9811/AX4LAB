"""Wrist capture interface backed by fresh RTX frames, never a USB pipeline."""
import json
import time
from pathlib import Path
import numpy as np
from PIL import Image
from perception_inputs import deproject, feedback
from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS
from wrist_capture_session import WristCaptureSession


class Wrist:
    def __init__(self, owner, side):
        self.owner,self.side=owner,side
        self.error='';self.last=None

    def status(self, now):
        return ('streaming' if self.last is not None and now-self.last < 3 else 'standby', self.last,self.error)

    def wait_ready(self,canceled):
        if canceled():raise InterruptedError('Capture canceled')
        if not self.owner.client.wait_for_service(timeout_sec=5):
            raise RuntimeError('Isaac RTX capture service unavailable')

    def capture(self,args,timeout,canceled):
        from std_srvs.srv import Trigger
        self.wait_ready(canceled)
        output=Path(args[args.index('--output')+1]);started=time.time();deadline=time.monotonic()+timeout
        _,q0=feedback(json.loads((self.owner.folder.parent/'status.json').read_text()),started)
        folder=self.owner.folder;prefix=self.side+'_wrist'
        while time.monotonic()<deadline:
            if canceled():raise InterruptedError('Capture canceled')
            result=self.owner.node.await_future(self.owner.client.call_async(Trigger.Request()),5)
            if not result.success:raise RuntimeError(result.message)
            meta=json.loads((folder/(prefix+'.json')).read_text())
            if (meta.get('simulation') is not True or meta.get('domain')!=75):
                raise RuntimeError('Expected isolated RTX capture')
            if started <= meta['feedback_time'] <= meta['received_at'] <= time.time():break
            time.sleep(.1)
        else:raise RuntimeError('No new RTX frame after capture request')
        rgb=np.asarray(Image.open(folder/(prefix+'.png'))).copy()
        xyz,mask=deproject(np.load(folder/(prefix+'-depth.npy')),meta['K'])
        if rgb.shape != xyz.shape:raise ValueError('RGB and depth resolutions differ')
        while time.monotonic()<deadline:
            if canceled():raise InterruptedError('Capture canceled')
            after,q1=feedback(json.loads((folder.parent/'status.json').read_text()),time.time())
            if max(abs(q1[k]-q0[k]) for k in q0) > .005:
                raise RuntimeError('Arm moved during RTX snapshot; hold still and recapture')
            if after['timestamp'] >= meta['received_at']:break
            time.sleep(.02)
        else:raise RuntimeError('No PhysX feedback after RTX frame arrival')
        k=meta['K']
        observation=dict(side=self.side,serial=CAMERA_SERIALS[self.side],
            camera_identity='logical_'+self.side+'_wrist',source='isaac_rtx',simulation=True,domain=75,
            time=time.time(),frame_received_time=meta['received_at'],feedback_time=after['timestamp'],frame=self.side+'_camera_color_optical_frame',
            joints=q1,world_camera=meta['world_from_optical'],hardware_fault=after.get('fault'),
            calibrated=False,extrinsics_source='rendered USD camera pose',depth_scale_m=1.,
            intrinsics=[k[0],k[4],k[2],k[5]],valid_points=int(mask.sum()),sim_time=meta['stamp_s'])
        output.mkdir(parents=True,exist_ok=True)
        np.savez(output/'rgbd.npz',xyz=xyz,color=rgb,mask=mask)
        Image.fromarray(rgb).save(output/'color.png')
        (output/'metadata.json').write_text(json.dumps(observation,indent=2))
        self.last=meta['received_at']

    def close(self):pass


class CameraControls:
    def __init__(self,folder):
        self.folder=Path(folder);self.node=None;self.client=None
        self.wrists={s:Wrist(self,s) for s in ('left','right')}
        self.modes=dict.fromkeys(self.wrists,'auto')
    def bind(self,node):
        from std_srvs.srv import Trigger
        from rclpy.callback_groups import ReentrantCallbackGroup
        self.node=node;self.client=node.create_client(Trigger,'/isaac/cameras/capture',callback_group=ReentrantCallbackGroup())
    def start_pinned(self):pass
    def open_session(self,sides,log):
        if not set(sides)<=self.wrists.keys():raise ValueError('Unknown simulated wrist')
        return WristCaptureSession(None,sides,log,resident=self.wrists)
    def finish_session(self,session):session.close()
    def recover_d555(self,**kwargs):return False
    def d555_enabled(self):return False
    def status(self,session=None,using_side=None):
        now=time.time();rows={}
        for side,cam in self.wrists.items():
            state,stamp,error=cam.status(now)
            rows['d405_'+side]=dict(mode='auto',state=state,last_frame_at=stamp,error=error,in_use=using_side==side)
        return dict(available=True,simulation=True,timestamp=now,cameras=rows)
    def configure(self,ident,mode):raise ValueError('RTX camera lifecycle is managed by the Isaac connection')
    def close(self):
        if self.client is not None:self.node.destroy_client(self.client)
