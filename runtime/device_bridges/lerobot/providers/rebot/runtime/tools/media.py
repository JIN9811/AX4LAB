#!/usr/bin/env python3
"""Manage camera/video/recording only. No calls to the robot lifecycle or torque API."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()

import shlex
import signal
import socket
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
RUNTIME=_rebot_paths.work_root/'vr-media'
CONFIG=ROOT/'config/media.json'
from lerobot_environment import lerobot_python
PYTHON=lerobot_python()


def rpc(req,runtime=RUNTIME):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
        sock.settimeout(4);sock.connect(str(runtime/'control.sock'))
        sock.sendall(json.dumps(req).encode()+b'\n');data=b''
        while b'\n' not in data:
            block=sock.recv(16384)
            if not block:raise RuntimeError('media service closed without reply')
            data+=block
            if len(data)>262144:raise RuntimeError('media response too large')
        result=json.loads(data)
    if not result['ok']:raise RuntimeError(result['error'])
    return result['status']


def stop_idle(runtime=RUNTIME):
    """Atomic native-session takeover; never discards an active episode."""
    try:rpc({'op':'stop-if-idle'},runtime=runtime)
    except (FileNotFoundError,ConnectionRefusedError):return
    deadline=time.monotonic()+65
    while (runtime/'control.sock').exists() and time.monotonic()<deadline:time.sleep(.1)
    if (runtime/'control.sock').exists():raise RuntimeError('Idle media cleanup still running')


def launch(config):
    RUNTIME.mkdir(parents=True,exist_ok=True)
    try:return rpc({'op':'status'})
    except (FileNotFoundError,ConnectionRefusedError):pass
    if not PYTHON.is_file():raise RuntimeError(f'Missing LeRobot environment: {PYTHON}')
    with (RUNTIME/'media.log').open('a') as log:
        proc=subprocess.Popen([str(PYTHON),'-u',str(Path(__file__).resolve()),'_serve','--config',str(config)],
                              stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        if proc.poll() is not None:raise RuntimeError('media failed to start; rebot-vr media logs')
        try:return rpc({'op':'status'})
        except (FileNotFoundError,ConnectionRefusedError):time.sleep(.15)
    raise RuntimeError('media startup timed out; inspect logs')


def serve(config):
    # Apply before importing NumPy/torch/native libraries so their threads inherit it.
    os.nice(10)
    for name in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):
        os.environ[name]='1'
    sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
    from rebot_vr_mock.media_service import MediaService
    import logging
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    RUNTIME.mkdir(parents=True,exist_ok=True)
    with (RUNTIME/'daemon.lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        # Only the lock owner may clear sockets left behind by a crashed daemon.
        for p in ('control.sock','telemetry.sock'):(RUNTIME/p).unlink(missing_ok=True)
        cfg=json.loads(Path(config).read_text())
        if cfg.get('dds_interface_ip'):
            os.environ['LEROBOT_REALSENSE_DDS_IP']=cfg['dds_interface_ip']
        observer=('source /opt/ros/jazzy/setup.bash && '
                  'export ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST && exec '+
                  shlex.join(['/usr/bin/python3',str(ROOT/'tools/media_observer.py'),
                              '--socket',str(RUNTIME/'telemetry.sock')]))
        service=MediaService(cfg,RUNTIME,['bash','-c',observer])
        def stop(*_):service.stop_event.set()
        signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
        try:service.run()
        finally:service.close()


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('group',choices=['media','record','_serve'])
    p.add_argument('action',nargs='?',choices=['start','stop','restart','status','logs','save','discard'])
    p.add_argument('--task');p.add_argument('--config',type=Path,default=CONFIG)
    a=p.parse_args(argv)
    if a.group=='_serve':serve(a.config);return
    if not a.action:p.error('action required')
    from native import status as native_status
    native=native_status()
    if native.get('alive') and not native.get('stopped'):
        if a.group=='media' and a.action in ('start','status'):
            print(json.dumps({'owner':'lerobot-teleoperate',**native},indent=2,ensure_ascii=False));return
        if a.group=='media' and a.action=='logs':
            path=_rebot_paths.work_root/'lerobot-vr/teleop.log'
            print('\n'.join(path.read_text(errors='replace').splitlines()[-40:]));return
        raise RuntimeError('Native LeRobot owns the cameras. Use rebot-vr stop/restart for the session; standalone recording is not available during native teleop.')
    if a.group=='media':
        if a.action not in ('start','stop','restart','status','logs'):p.error('invalid media action')
        if a.action=='logs':
            log=RUNTIME/'media.log'
            print('\n'.join(log.read_text(errors='replace').splitlines()[-40:]) if log.exists() else 'No media log')
            return
        if a.action in ('stop','restart'):
            try:rpc({'op':'stop'})
            except (FileNotFoundError,ConnectionRefusedError):pass
            deadline=time.monotonic()+60
            while (RUNTIME/'control.sock').exists() and time.monotonic()<deadline:time.sleep(.2)
            if (RUNTIME/'control.sock').exists():raise RuntimeError('media is still finalizing; inspect logs')
            if a.action=='stop':print('Media stopped; robot and torque untouched.');return
        state=launch(a.config) if a.action in ('start','restart') else rpc({'op':'status'})
    else:
        if a.action not in ('start','save','discard','status'):p.error('invalid record action')
        if a.action=='start' and not a.task:p.error('record start requires --task')
        state=rpc({'op':'status' if a.action=='status' else 'record-'+a.action,'task':a.task})
    print(json.dumps(state,indent=2,ensure_ascii=False))

if __name__=='__main__':
    try:main()
    except (RuntimeError,OSError,ValueError) as exc:raise SystemExit(f'rebot-vr media: {exc}')
