"""Shared LeRobot session; local RPC for joints, one owner of RGB-D and preview."""
import fcntl
import copy
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.hardware_gripper import GripperControlConfig
from rebot_vr_mock.media_core import FrameHub
from rebot_vr_mock.media_service import Cameras
from rebot_vr_mock.media_video import QuestVideo
from rebot_vr_mock.joint_interpolation import InterpolationConfig

_sessions={}


def get_session(root):
    path=Path(root).resolve()
    if path not in _sessions:_sessions[path]=Session(path)
    return _sessions[path]


class Session:
    def __init__(self,root):
        sys.path.insert(0, str(root))
        from rebot_paths import resolve_paths
        paths = resolve_paths(root)
        self.root=root;self.runtime=paths.work_root/'lerobot-vr'
        self.media_runtime=paths.work_root/'vr-media'
        self.refs=0;self.ticket=None;self.sock=None;self.reader=None;self.lock=None
        self.camera_lock=None;self.capture=None;self.video=None;self.hub=None;self.last_report=0
        self.cfg={};self.rpc_lock=threading.Lock();self.ready=False
        self.interpolation=InterpolationConfig()
        self.gripper_control=GripperControlConfig()

    def configure_interpolation(self,config: InterpolationConfig):
        # LeRobot constructs both devices before connecting either device.
        # Pass startup arguments to the existing owner; no new ROS service or
        # change to measured-pose synchronization / torque / activation order.
        if self.refs and config!=self.interpolation:
            raise RuntimeError('Configure interpolation before connecting the VR devices')
        self.interpolation=config

    def configure_gripper_control(self,config):
        if self.refs and config!=self.gripper_control:
            raise RuntimeError("Configure gripper control before connecting the VR devices")
        self.gripper_control=config

    def rpc(self,req):
        if self.sock is None:raise RuntimeError('LeRobot ROS bridge disconnected')
        with self.rpc_lock:
            self.sock.settimeout(10. if req.get('op') in ('synchronize','activate','translation_scale') else 3.)
            self.sock.sendall(json.dumps(req,allow_nan=False).encode()+b'\n')
            line=self.reader.readline(65537)
            if not line or len(line)>65536:raise RuntimeError('Invalid/closed LeRobot ROS bridge')
            reply=json.loads(line)
        if not reply['ok']:raise RuntimeError(reply['error'])
        return reply['result']

    def attach(self):
        if self.refs:self.refs+=1;return
        self.runtime.mkdir(parents=True,exist_ok=True)
        self.lock=(self.runtime/'session.lock').open('w')
        try:fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close();self.lock=None;raise RuntimeError('A native LeRobot VR session already owns the robot')
        try:
            self.write_status({'ready':False})
            command=['/usr/bin/python3',str(self.root/'tools/physical.py'),'_prepare-lerobot']
            if self.interpolation.mode!='none':
                command+=['--command-interpolation',self.interpolation.mode,
                          '--command-interpolation-duration-s',str(self.interpolation.duration_s)]
            if self.gripper_control!=GripperControlConfig():command+=self.gripper_control.cli_args()
            subprocess.run(command,check=True,timeout=180)
            self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.settimeout(3.)
            self.sock.connect(str(self.runtime/'broker.sock'));self.reader=self.sock.makefile('rb')
            # A bound local socket can precede DDS discovery of motor status.
            deadline=time.monotonic()+10
            while True:
                try:self.rpc({'op':'status'});break
                except RuntimeError as exc:
                    if str(exc)!='motor owner status missing/stale' or time.monotonic()>=deadline:raise
                    time.sleep(.1)
            self.refs=1
        except BaseException:self.detach(force=True);raise

    def detach(self,force=False):
        self.refs=max(0,self.refs-1)
        if self.refs and not force:return
        try:
            if self.sock is not None:
                try:self.rpc({'op':'hold'})
                except Exception:pass
                if self.reader:self.reader.close()
                self.sock.close()
        finally:
            self.ready=False
            self.sock=self.reader=None;self.ticket=None
            try:
                if self.lock:
                    subprocess.run(['/usr/bin/python3',str(self.root/'tools/physical.py'),
                                    '_close-lerobot'],check=True,timeout=90)
            finally:
                try:self.write_status({'ready':False,'stopped':True})
                finally:
                    if self.lock:self.lock.close();self.lock=None

    def start_video(self,config):
        if self.camera_lock is not None:
            raise RuntimeError('Camera resources already owned or still stopping')
        self.ready=False
        self.cfg=copy.deepcopy(config)
        # Native Robot takes over only an idle standalone recorder.
        sys.path.insert(0,str(self.root/'tools'))
        from media import stop_idle
        stop_idle(runtime=self.media_runtime)
        self.media_runtime.mkdir(parents=True,exist_ok=True)
        self.camera_lock=(self.media_runtime/'daemon.lock').open('w')
        try:fcntl.flock(self.camera_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            self.camera_lock.close();self.camera_lock=None;raise RuntimeError('Another process owns the RGB-D cameras')
        if self.cfg.get('dds_interface_ip'):os.environ['LEROBOT_REALSENSE_DDS_IP']=self.cfg['dds_interface_ip']
        self.hub=FrameHub();self.capture=Cameras(self.cfg['cameras'],self.hub)
        self.video=QuestVideo(self.hub,self.cfg.get('listen_host','0.0.0.0'),self.cfg.get('listen_port',13579),self.cfg.get('preview_encoder','auto'))
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            with self.hub.lock:errors=dict(self.hub.errors)
            if errors:raise RuntimeError('Camera startup failed: '+str(errors))
            if len(self.hub.snapshot())==len(self.cfg['cameras']):
                self.frames();self.report(force=True);return
            time.sleep(.1)
        raise RuntimeError('Camera startup timed out')

    def finish_connect(self,enable_torque=True):
        """Enable measured-pose HOLD once per robot connection, after cameras.

        Keep the owner's manual-enable gate: Quest reconnect/X and ordinary
        action packets must never undo an explicit torque OFF. Only a new
        Robot.connect (or the existing torque command) requests enable.
        """
        # Shared Robot.connect hook, independent of teleoperate/record/policy
        # caller and of whether torque enable was requested. Reuse of a live
        # RViz/JTC graph must never reuse its previous command pose or tickets.
        self.ready=False;self.ticket=None
        self.rpc({'op':'synchronize'})
        if enable_torque:
            hardware=self.rpc({'op':'status'})['hardware']
            if hardware.get('fault'):raise RuntimeError('motor owner fault: '+hardware['fault'])
            # Reuse the acknowledged service, including fresh measured pose,
            # fault refusal and partial-start HOLD. Never retry or roll back OFF.
            subprocess.run(['/usr/bin/python3',str(self.root/'tools/physical.py'),
                            'torque','on','--arm','both'],check=True,timeout=15)
            # HOLD enable may settle the physical joints. Refresh the virtual
            # seed from post-enable feedback before allowing action tickets.
            self.rpc({'op':'synchronize'})
        self.rpc({'op':'activate'})
        self.ready=True
        try:self.report(force=True)
        except BaseException:
            self.ready=False
            raise

    def frames(self):
        return self.frames_with_times()[0]

    def frames_with_times(self):
        result={};times={};frames=self.hub.snapshot();now=time.monotonic()
        for name in self.cfg['cameras']:
            frame=frames.get(name)
            if frame is None or not 0<=now-frame.time<=.5:raise RuntimeError(f'{name}: RGB-D frame missing/stale')
            result[name]=frame.rgb;result[name+'_depth']=frame.depth
            times['camera.'+name]=frame.time
        return result,times

    def stop_video(self):
        # HOLD before potentially slow camera teardown; never call torque OFF.
        self.ready=False
        if self.sock is not None:
            try:self.rpc({'op':'hold'})
            except Exception:pass
        errors=[]
        for attr in ('video','capture'):
            resource=getattr(self,attr)
            if resource is None:continue
            try:resource.close()
            except Exception as exc:errors.append(exc)
            else:setattr(self,attr,None)
        # Retain the lock and failed resource for another cleanup attempt;
        # a timed join is not proof that a camera pipeline has stopped.
        if errors:raise RuntimeError('Media cleanup incomplete; ownership retained: '+str(errors))
        self.hub=None
        if self.camera_lock:self.camera_lock.close();self.camera_lock=None

    def write_status(self,status):
        status.update(pid=os.getpid(),timestamp=time.time())
        path=self.runtime/'session.json';tmp=path.with_suffix('.tmp')
        tmp.write_text(json.dumps(status));tmp.replace(path)

    def report(self,force=False):
        now=time.monotonic()
        if not force and now-self.last_report<.5:return
        self.last_report=now;frames=self.hub.snapshot()
        self.write_status({'ready':self.ready,'side_schema':self.cfg['side_schema'],
            'listen_port':self.cfg.get('listen_port',13579),
            'cameras':{n:{'age_ms':round((now-f.time)*1000,1),'serial':self.cfg['cameras'][n]['serial_number_or_name'],
                          'rgb_shape':list(f.rgb.shape),'rgb_dtype':str(f.rgb.dtype),
                          'depth_shape':list(f.depth.shape),'depth_dtype':str(f.depth.dtype),'depth_unit':'m'} for n,f in frames.items()},
            'video':self.video.status(),'broker':self.rpc({'op':'status'})})
