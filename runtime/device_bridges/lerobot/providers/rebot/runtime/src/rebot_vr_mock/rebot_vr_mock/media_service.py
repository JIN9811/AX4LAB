"""Camera owner and local media service; explicitly contains no motor writes."""
import json
import logging
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import threading
import time
from .media_core import Frame, FrameHub, Telemetry, joint_vector, pack_sample
from .media_record import Recorder
from .media_video import QuestVideo
from .side_identity import SIDE_SCHEMA


def validate_cameras(cameras,minimum_fps=1):
    if set(cameras)!={'front','left_wrist','right_wrist'}:
        raise ValueError('front, left_wrist and right_wrist required')
    serials=[str(c['serial_number_or_name']) for c in cameras.values()]
    if len(set(serials))!=3:raise ValueError('duplicate camera serial')
    for c in cameras.values():
        if not c.get('use_rgb') or not c.get('use_depth'):
            raise ValueError('RGB and depth must both be enabled')
        if (c.get('fps') or 0)<minimum_fps or (c.get('width') or 0)<=0 or (c.get('height') or 0)<=0:
            raise ValueError('invalid camera size/rate')


def validate_config(cfg):
    fps=cfg.get('record_fps',30)
    if not isinstance(fps,int) or not 1<=fps<=30:raise ValueError('record_fps must be 1..30')
    validate_cameras(cfg['cameras'],minimum_fps=fps)
    return cfg


class TelemetryBuffer:
    def __init__(self):
        self.lock=threading.Lock();self.state=None;self.action=None;self.health=None

    def update(self,data,now):
        kind=data['kind']
        with self.lock:
            if kind in ('state','action'):
                stamp=float(data['time'])
                if not math.isfinite(stamp) or not 0<=now-stamp<=.2:
                    raise ValueError('invalid robot timestamp')
                value=(stamp,joint_vector(data['values'],kind=='action'))
                setattr(self,kind,value)
            elif kind=='health':self.health=(now,data)
            else:raise ValueError('unknown telemetry kind')

    def snapshot(self,now):
        with self.lock:
            if self.state is None or self.action is None or self.health is None:return None
            ht,h=self.health
            if not 0<=now-ht<=.6:return None
            enabled=bool(h.get('enabled') and not h.get('released_sides'))
            fault=h.get('fault','')
            if h.get('side_schema')!=SIDE_SCHEMA:
                fault='side naming migration pending: robot/camera names differ'
            if any(h.get('isolated_motors',{}).values()):fault=fault or 'isolated motor'
            return Telemetry(*[self.state[0],self.action[0],self.state[1],self.action[1]],enabled,fault)


class Cameras:
    def __init__(self,config,hub):
        self.config=config;self.hub=hub;self.stop_event=threading.Event()
        self.threads=[]
        self.bootstrap=threading.Thread(target=self._start,daemon=True)
        self.bootstrap.start()

    def _start(self):
        try:
            # Populate the installed backend's cached DDS context once, before
            # camera threads race to call lru_cache on an empty cache.
            from lerobot.cameras.realsense.camera_realsense import _create_rs_context
            self.context=_create_rs_context()
            for n,c in self.config.items():
                if self.stop_event.is_set():break
                thread=threading.Thread(target=self._run,args=(n,c),daemon=True,name='media-camera-'+n)
                self.threads.append(thread);thread.start()
        except Exception as exc:
            for n in self.config:self.hub.error(n,exc)
            logging.exception('Camera context initialization failed')

    def _run(self,name,config):
        camera=None
        try:
            from lerobot.cameras.realsense.camera_realsense import RealSenseCamera
            from lerobot.cameras.realsense.configuration_realsense import RealSenseCameraConfig
            cfg={k:v for k,v in config.items() if k!='type'}
            cfg['color_mode']='rgb'
            camera=RealSenseCamera(RealSenseCameraConfig(**cfg));camera.connect()
            previous=None
            while not self.stop_event.wait(.003):
                # Existing backend publishes RGB, depth and acquisition time under
                # one lock. Separate read_latest calls could cross a frame boundary.
                with camera.frame_lock:
                    stamp=camera.latest_timestamp
                    if stamp is None or stamp==previous:continue
                    rgb=camera.latest_color_frame.copy()
                    depth=camera.latest_depth_frame.copy()
                rgb.flags.writeable=False;depth.flags.writeable=False
                self.hub.put(name,Frame(stamp,rgb,depth));previous=stamp
        except Exception as exc:
            logging.exception('Camera %s failed',name);self.hub.error(name,exc)
        finally:
            if camera is not None and camera.is_connected:
                try:camera.disconnect()
                except Exception:logging.exception('Camera %s disconnect failed',name)

    def close(self):
        self.stop_event.set()
        self.bootstrap.join(12)
        if self.bootstrap.is_alive():raise RuntimeError('Camera bootstrap is still stopping; ownership retained')
        for thread in self.threads:thread.join(12)
        pending=[thread.name for thread in self.threads if thread.is_alive()]
        if pending:raise RuntimeError('Camera workers still stopping; ownership retained: '+', '.join(pending))


class MediaService:
    def __init__(self,cfg,runtime,observer_command):
        self.cfg=validate_config(cfg);self.runtime=Path(runtime)
        self.runtime.mkdir(parents=True,exist_ok=True)
        self.stop_event=threading.Event();self.hub=FrameHub();self.telemetry=TelemetryBuffer()
        self.cameras=None;self.video=None;self.recorder=None;self.observer=None
        self.control=None;self.telemetry_socket=None;self.threads=[]
        try:
            self.control=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            self.control.bind(str(self.runtime/'control.sock'));os.chmod(self.runtime/'control.sock',0o600)
            self.control.listen(4);self.control.settimeout(.2)
            self.telemetry_socket=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
            self.telemetry_socket.bind(str(self.runtime/'telemetry.sock'))
            os.chmod(self.runtime/'telemetry.sock',0o600);self.telemetry_socket.settimeout(.2)
            self.video=QuestVideo(self.hub,cfg.get('listen_host','0.0.0.0'),cfg.get('listen_port',13579),cfg.get('preview_encoder','auto'))
            root=Path(cfg['dataset_dir']).expanduser()/time.strftime('%Y%m%d-%H%M%S')
            self.recorder=Recorder(cfg['cameras'],root,cfg.get('record_fps',30))
            self.observer=subprocess.Popen(observer_command,start_new_session=True)
            self.cameras=Cameras(cfg['cameras'],self.hub)
            self.threads=[threading.Thread(target=f,daemon=True) for f in (self._receive,self._sample)]
            for thread in self.threads:thread.start()
        except BaseException:self.close();raise

    def _receive(self):
        while not self.stop_event.is_set():
            try:
                data=self.telemetry_socket.recv(16384)
                self.telemetry.update(json.loads(data),time.monotonic())
            except socket.timeout:pass
            except (ValueError,KeyError,TypeError):logging.warning('Invalid telemetry packet ignored')
            except OSError:break

    def _sample(self):
        period=1/self.recorder.fps;deadline=time.monotonic()
        while not self.stop_event.is_set():
            if self.recorder.status()['state']=='recording':
                now=time.monotonic()
                try:
                    f=pack_sample(self.hub.snapshot(),self.telemetry.snapshot(now),now,list(self.cfg['cameras']))
                    self.recorder.submit(f)
                except Exception as exc:self.recorder.fail(exc)
            deadline+=period
            if deadline<time.monotonic():deadline=time.monotonic()
            self.stop_event.wait(max(0,deadline-time.monotonic()))

    def status(self):
        now=time.monotonic();frames=self.hub.snapshot();telemetry=self.telemetry.snapshot(now)
        with self.hub.lock:errors=dict(self.hub.errors)
        try:pack_sample(frames,telemetry,now,list(self.cfg['cameras']));ready=True;reason=''
        except ValueError as exc:ready=False;reason=str(exc)
        return {'pid':os.getpid(),'record_ready':ready,'record_blocker':reason,
                'cameras':{n:{'age_ms':round((now-frames[n].time)*1000,1) if n in frames else None,
                              'error':errors.get(n,'')} for n in self.cfg['cameras']},
                'observer_alive':self.observer.poll() is None,'video':self.video.status(),
                'record':self.recorder.status(),'listen_port':self.cfg.get('listen_port',13579)}

    def command(self,req):
        op=req.get('op')
        if self.stop_event.is_set() and op not in ('status','stop','stop-if-idle'):
            raise RuntimeError('Media service is shutting down')
        if op=='record-start':
            status=self.status()
            if not status['record_ready']:raise RuntimeError(status['record_blocker'])
            self.recorder.start(req.get('task',''))
        elif op=='record-save':self.recorder.save()
        elif op=='record-discard':self.recorder.discard()
        elif op=='stop-if-idle':
            # Commands run serially: no record-start can slip between this
            # state check and shutting down the command loop.
            if self.recorder.status()['state']!='idle':
                raise RuntimeError('Standalone recording active; save/discard it before native teleop')
            self.stop_event.set()
        elif op=='stop':self.stop_event.set()
        elif op!='status':raise ValueError('unknown media command')
        return self.status()

    def run(self):
        while not self.stop_event.is_set():
            try:conn,_=self.control.accept()
            except socket.timeout:continue
            with conn:
                conn.settimeout(2.)
                try:
                    data=b''
                    while b'\n' not in data:
                        block=conn.recv(4096)
                        if not block:raise ValueError('incomplete command')
                        data+=block
                        if len(data)>8192:raise ValueError('command too long')
                    result={'ok':True,'status':self.command(json.loads(data))}
                except Exception as exc:result={'ok':False,'error':str(exc)}
                try:conn.sendall(json.dumps(result).encode()+b'\n')
                except OSError:pass

    def close(self):
        self.stop_event.set()
        for thread in self.threads:thread.join(2)
        errors=[]
        def cleanup(resource):
            if resource is None:return
            try:resource.close()
            except Exception as exc:errors.append(exc)
        cleanup(self.video)
        if self.observer and self.observer.poll() is None:
            try:
                self.observer.terminate()
                try:self.observer.wait(5)
                except subprocess.TimeoutExpired:
                    self.observer.kill();self.observer.wait(2)  # this process only subscribes
            except Exception as exc:errors.append(exc)
        cleanup(self.cameras)
        cleanup(self.recorder)
        for sock in (self.control,self.telemetry_socket):
            cleanup(sock)
        for path in ('control.sock','telemetry.sock'):(self.runtime/path).unlink(missing_ok=True)
        if errors:raise RuntimeError('Media cleanup failed: '+str(errors))
