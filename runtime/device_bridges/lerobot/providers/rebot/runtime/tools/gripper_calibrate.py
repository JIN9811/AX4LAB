#!/usr/bin/env python3
"""Measure metal carriage width from cached owner feedback; never command motion."""
import argparse
from contextlib import ExitStack
import fcntl
import json
import math
import os
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()

import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.gripper_width import cad_carriage_width_mm,fit_width,load_maps
from rebot_vr_mock.side_identity import ADAPTER_SERIALS,SIDE_SCHEMA


def sample_from_statuses(rows,side,width_mm,now):
    if len(rows)<2 or not math.isfinite(width_mm) or not 0<width_mm<500:
        raise ValueError('Provide a measured metal-carriage outer width in mm')
    angles=[];frames=[];zeros=[];pids=[]
    for s in rows:
        if not 0<=now-s['timestamp']<=2. or s.get('side_schema')!=SIDE_SCHEMA or s['adapter_serials'].get(side)!=ADAPTER_SERIALS[side]:
            raise ValueError('Stale status or wrong arm/adapter identity')
        if s.get('fault') or s.get('feedback_errors',{}).get(side) or s.get('side_errors',{}).get(side) or s.get('tracking',{}).get(side):
            raise ValueError('Measurement requires healthy, stationary feedback')
        angles.append(s['raw'][side][6]);frames.append(s['feedback_frames']);pids.append(s['pid'])
        zeros.append(s['gripper_coordinates'][side]['zero_native_rad'])
    if not all(math.isfinite(q) for q in angles+zeros) or len(set(pids))!=1 or len(set(zeros))!=1:
        raise ValueError('Feedback owner/zero changed during capture')
    if frames[-1]<=frames[0] or max(angles)-min(angles)>.005:
        raise ValueError('Motor feedback is cached or gripper moved; measure again while stationary')
    return dict(serial=ADAPTER_SERIALS[side],motor_rad=sum(angles)/len(angles),width_mm=width_mm,
                zero_native_rad=zeros[0],timestamp=rows[-1]['timestamp'],samples=len(rows),
                angle_span_rad=max(angles)-min(angles))


def atomic_json(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,delete=False) as out:
            temporary=Path(out.name);json.dump(data,out,indent=2,allow_nan=False);out.write('\n');out.flush();os.fsync(out.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)


def active_consumers():
    found=[]
    for p in Path('/proc').glob('[0-9]*/cmdline'):
        try:args=p.read_bytes().split(b'\0')
        except (FileNotFoundError,PermissionError):continue
        if any(a.endswith((b'/hardware_sink.py',b'/hardware_vr.py')) for a in args):found.append(str(p.parent.name)+': motor owner')
    result=subprocess.run(['docker','ps','--format','{{.Names}}'],capture_output=True,text=True,timeout=5)
    if result.returncode:raise RuntimeError('Cannot confirm stopped control containers: '+result.stderr.strip())
    names={'rebot-planning','rebot-vr-physical','rebot-task-console'}
    found.extend(n for n in result.stdout.splitlines() if n in names)
    return found


def save_profile(path,serial,profile,consumers):
    if consumers:raise RuntimeError('Stop control/planning consumers before applying width calibration: '+', '.join(consumers))
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        data=json.loads(path.read_text()) if path.exists() else {'schema':'rebot.gripper-width.v1','adapters':{}}
        if data.get('schema')!='rebot.gripper-width.v1':raise ValueError('Invalid calibration schema')
        data['adapters'][serial]=profile;atomic_json(path,data)


def apply_profile(path,serial,profile,runtime):
    # Share the existing start/owner locks: no CAN socket or motor command.
    from rebot_vr_mock.motor_lifecycle import can_ownership
    with ExitStack() as stack:
        for name in ('planning-cli.lock','physical.lock','can-owner.lock'):
            stack.enter_context(can_ownership(Path(runtime)/name))
        save_profile(path,serial,profile,active_consumers())


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['show','sample','fit','apply','clear-samples'])
    p.add_argument('--arm',choices=['left','right'],required=True)
    p.add_argument('--width-mm',type=float,help='Outside-to-outside width of the MOVING METAL carriages, excluding fingers/screws/rail')
    a=p.parse_args(argv)
    if (a.action=='sample')!=(a.width_mm is not None):p.error('--width-mm is required only for sample')
    directory=ROOT/'.runtime/gripper-width';directory.mkdir(parents=True,exist_ok=True)
    draft=directory/(a.arm+'.json');config=ROOT/'config/gripper-width.json';zero_path=ROOT/'config/gripper-zero.json'
    serial=ADAPTER_SERIALS[a.arm];baseline=cad_carriage_width_mm()
    with (directory/'capture.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        data=json.loads(draft.read_text()) if draft.exists() else {'serial':serial,'baseline_mm':baseline,'samples':[]}
        if data['serial']!=serial or abs(data['baseline_mm']-baseline)>1e-6:raise ValueError('Measurement draft uses another adapter or CAD; clear-samples first')
        if a.action=='clear-samples':
            data['samples']=[];atomic_json(draft,data);print('Measurement samples cleared; active calibration unchanged');return
        if a.action=='sample':
            status=_rebot_paths.work_root/'rs-observer/hardware-sink-status.json';rows=[]
            for i in range(6):
                s=json.loads(status.read_text())
                if not 0<=time.time()-s['timestamp']<.5:raise ValueError('Motor owner status is stale')
                rows.append(s)
                if i<5:time.sleep(.15)
            sample=sample_from_statuses(rows,a.arm,a.width_mm,time.time())
            data['samples'].append(sample);atomic_json(draft,data)
            print(json.dumps({'captured':sample,'count':len(data['samples']),'active_conversion_changed':False},indent=2));return
        if a.action=='show':
            mapping=load_maps(config,zero_path)[a.arm]
            print(json.dumps({'arm':a.arm,'serial':serial,'measurement':'moving metal carriage outer width',
                'cad_zero_width_mm':baseline,'active_slope_m_per_rad':mapping.slope,'active_offset_m':mapping.offset,
                'calibrated':config.exists() and serial in json.loads(config.read_text())['adapters'],
                'samples':data['samples']},indent=2));return
        mapping=fit_width(data['samples'],baseline)
        zero=json.loads(zero_path.read_text())['adapters'][serial]['closed_native_deg']
        if any(abs(s['zero_native_rad']-math.radians(zero))>1e-9 for s in data['samples']):raise ValueError('Measurement zero reference changed; clear-samples and recapture')
        profile=dict(slope_m_per_rad=mapping.slope,offset_m=mapping.offset,closed_native_deg=zero,
                     baseline_mm=baseline,samples=data['samples'],measurement='metal_carriage_outer_width_mm')
        if a.action=='apply':
            apply_profile(config,serial,profile,_rebot_paths.state_root)
            print('Saved. Next normal start loads this calibration; no process restarted or motor commanded.')
        print(json.dumps(profile,indent=2))


if __name__=='__main__':
    try:main()
    except (ValueError,KeyError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
        raise SystemExit('gripper-calibrate: '+str(exc))
