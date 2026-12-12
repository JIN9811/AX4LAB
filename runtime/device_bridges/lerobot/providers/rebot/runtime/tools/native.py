#!/usr/bin/env python3
"""Start/stop the official LeRobot teleoperate process; never opens CAN."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()

import signal
import subprocess
import time

ROOT=Path(__file__).resolve().parents[1]
RUNTIME=_rebot_paths.work_root/'lerobot-vr'
from lerobot_environment import lerobot_python
PYTHON=lerobot_python()


def status():
    try:
        value=json.loads((RUNTIME/'session.json').read_text())
        pid=int(value['pid']);proc=Path(f'/proc/{pid}')
        alive=proc.exists() and proc.joinpath('stat').read_text().rsplit(')',1)[1].split()[0]!='Z'
        value['alive']=alive;value['fresh']=0<=time.time()-value['timestamp']<3
        return value
    except (OSError,ValueError,KeyError):return {'alive':False,'ready':False}


def stop():
    value=status()
    if not value.get('alive') or value.get('stopped'):return
    # Validate identity before signalling a PID that may have been reused.
    args=Path(f"/proc/{value['pid']}/cmdline").read_bytes()
    if b'lerobot_teleoperate' not in args and b'lerobot-teleoperate' not in args:
        raise RuntimeError('Session PID identity changed; no signal sent')
    os.kill(value['pid'],signal.SIGINT)
    deadline=time.monotonic()+120
    while status().get('alive') and time.monotonic()<deadline:time.sleep(.1)
    if status().get('alive'):raise RuntimeError('LeRobot cleanup still running; not force-killing it')


def start():
    RUNTIME.mkdir(parents=True,exist_ok=True)
    with (RUNTIME/'launch.lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        current=status()
        if current.get('alive') and not current.get('stopped'):
            if current.get('ready') and current.get('fresh'):return current
            raise RuntimeError('A LeRobot session is starting or unresponsive; inspect rebot-vr logs')
        env=os.environ.copy()
        for name in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):env[name]='1'
        args=[str(PYTHON),'-u','-m','lerobot.scripts.lerobot_teleoperate',
              '--teleop.type=quest3','--teleop.id=quest3','--robot.type=rebot_vr',
              '--robot.id=bi_follower_vr','--fps=30','--display_data=false']
        with (RUNTIME/'teleop.log').open('a') as log:
            proc=subprocess.Popen(args,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        deadline=time.monotonic()+240
        while time.monotonic()<deadline:
            if proc.poll() is not None:raise RuntimeError('LeRobot exited; inspect rebot-vr logs')
            value=status()
            if value.get('pid')==proc.pid and value.get('ready') and value.get('fresh'):return value
            time.sleep(.2)
        raise RuntimeError('LeRobot startup still pending; inspect rebot-vr logs before retrying')


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=('start','stop','status','logs'));a=p.parse_args()
    if a.action=='stop':stop();print('LeRobot session stopped. No torque OFF command requested.');return
    if a.action=='logs':
        path=RUNTIME/'teleop.log';print('\n'.join(path.read_text(errors='replace').splitlines()[-35:]) if path.exists() else 'No native session log');return
    print(json.dumps(start() if a.action=='start' else status(),indent=2))

if __name__=='__main__':
    try:main()
    except (RuntimeError,OSError,subprocess.SubprocessError) as exc:raise SystemExit(str(exc))
