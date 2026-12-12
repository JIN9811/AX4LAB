#!/usr/bin/env python3
"""Owned-process lifecycle for isolated Isaac/MoveIt/AX4LAB execution."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()

import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.request
from scene_setup import ROOT, LAB, STATE

NAMES=('ax4lab-isaac-console','ax4lab-isaac-moveit','ax4lab-isaac-search')
ENV={'ROS_DOMAIN_ID':'75','ROS_AUTOMATIC_DISCOVERY_RANGE':'LOCALHOST',
     'ROS_STATIC_PEERS':'127.0.0.1','FASTDDS_BUILTIN_TRANSPORTS':'UDPv4',
     'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1'}
HERE=Path(__file__).resolve().parent

@contextmanager
def lifecycle_lock():
    STATE.mkdir(parents=True,exist_ok=True)
    with (STATE/'lifecycle.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('Isaac start/stop/reconnect is already in progress.') from exc
        yield

def run(args,check=True):
    return subprocess.run(list(map(str,args)),check=check,capture_output=True,text=True).stdout.strip()

def owned_pid():
    try:
        group=int((STATE/'pid').read_text())
        for process in Path('/proc').iterdir():
            if not process.name.isdigit():continue
            try:
                stat=(process/'stat').read_text().split(') ',1)[1].split()
                if stat[0]!='Z' and int(stat[2])==group and str(HERE/'run_sim.py').encode() in (process/'cmdline').read_bytes():
                    return group
            except (OSError,ValueError,IndexError):continue
    except (OSError,ValueError):pass

def stop():
    for name in NAMES:
        info=run(['docker','inspect','--format','{{index .Config.Labels "ax4lab.simulation"}}',name],False)
        if info=='1':run(['docker','rm','-f',name])
    pid=owned_pid()
    if pid:
        os.killpg(pid,signal.SIGTERM)
        deadline=time.monotonic()+20
        while owned_pid() and time.monotonic()<deadline:time.sleep(.2)
        if owned_pid():
            os.killpg(pid,signal.SIGKILL)
            wait_for(lambda:not owned_pid(),5,'Isaac process group termination')
    (STATE/'pid').unlink(missing_ok=True)

def retire_interrupted_runs():
    """Retain unknown outcomes after this simulation's executor is confirmed stopped."""
    if owned_pid() or any(run(['docker','inspect','--format','{{.State.Running}}',name],False)=='true' for name in NAMES):
        raise RuntimeError('Cannot reconcile a running simulation executor')
    from datetime import datetime,timezone
    for file in (STATE/'tasks/runs').glob('*.json'):
        value=json.loads(file.read_text())
        if value.get('status') in ('SUCCEEDED','FAILED','CANCELED'):continue
        value.update(interrupted_status=value.get('status'),status='FAILED',
                     finished_at=datetime.now(timezone.utc).isoformat(),
                     error='Outcome unknown: simulated executor stopped during reconnect. Execution completion was not confirmed.')
        temporary=file.with_suffix('.tmp');temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2));temporary.replace(file)

def container(name,command,*,search=False):
    args=['docker','run','-d','--init','--name',name,'--label','ax4lab.simulation=1',
          '--user',f'{os.getuid()}:{os.getgid()}','--network','host','--ipc','host',
          '--cap-drop','ALL','--security-opt','no-new-privileges',
          '-e','HOME=/tmp/isaac-'+name,'-e','REBOT_TASKS_MODE=planning',
          '-e','ROS_LOCALHOST_ONLY=0','-e','AX4LAB_SCENE_ASSETS='+str(LAB),'--entrypoint','bash']
    for k,v in ENV.items():args+=['-e',k+'='+v]
    for source,target,mode in [(ROOT,'/workspace','ro'),(ROOT.parent,ROOT.parent,'ro'),(STATE,'/sim','rw')]:
        args+=['-v',f'{source}:{target}:{mode}']
    if search:
        shadow=STATE/'search-runtime'
        for directory in ('grasp-search','task-console','workcell-scene'):(shadow/directory).mkdir(parents=True,exist_ok=True)
        (STATE/'search').mkdir(exist_ok=True)
        work=_rebot_paths.work_root
        args+=['--gpus','all','-e','NVIDIA_DRIVER_CAPABILITIES=compute,utility',
               '-e','AX4LAB_WORKCELL='+str(LAB),
               '-v',f'{shadow}:/workspace/.runtime:rw',
               '-v',f'{shadow}/task-console:/data:rw',
               '-v',f'{work}:{work}:ro']
        # The existing model venvs reference their conda base interpreters.
        # Preserve those read-only dependencies; never rewrite the host venvs.
        bases={python.resolve().parent.parent for python in
               (work/runtime/'venv/bin/python' for runtime in ('graspnet-spike','yolo-grasp','foundationpose-spike'))
               if python.exists()}
        for base in sorted(bases):
            if not base.is_relative_to(work) and base not in (Path('/usr'),Path('/')):
                args+=['-v',f'{base}:{base}:ro']
        stls=ROOT/'.runtime/task-console/stls'
        if stls.is_dir():args+=['-v',f'{stls}:/workspace/.runtime/task-console/stls:ro']
    args+=['ax4lab-isaac-search:jazzy' if search else 'rebot-tasks:jazzy','-c',command]
    return run(args)

def start_search():
    run(['docker','build','-f',HERE/'Dockerfile.search','-t','ax4lab-isaac-search:jazzy',HERE])
    work=_rebot_paths.work_root
    import shlex
    command=('source /opt/ros/jazzy/setup.bash; source /workspace/install/setup.bash; '
             'source /opt/rebot-bt/install/setup.bash; '
             'exec python3 /workspace/integrations/isaac_sim/search.py --runtime '+shlex.quote(str(work/'graspnet-spike'))+
             ' > /sim/search.log 2>&1')
    (STATE/'search.log').unlink(missing_ok=True)
    started=time.time()
    ident=container(NAMES[2],command,search=True)
    def ready():
        if run(['docker','inspect','--format','{{.State.Running}}',NAMES[2]],False)!='true':
            raise RuntimeError('Isaac perception worker exited; see '+str(STATE/'search.log'))
        ack=json.loads((STATE/'search-runtime/workcell-scene/moveit-status.json').read_text())
        return ('AX4LAB_ISAAC_SEARCH_READY' in (STATE/'search.log').read_text()
                and started<=ack['timestamp'] and 0<=time.time()-ack['timestamp']<3)
    wait_for(ready,60,'existing Search/MTC worker')
    return ident

def wait_for(check,seconds,what):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        try:
            if check():return
        except (OSError,ValueError):pass
        time.sleep(.5)
    raise RuntimeError('Timed out waiting for '+what+'; inspect '+str(STATE))

def status():
    result={'environment':'isaac_sim','domain':75,'pid':owned_pid(),'console':'http://127.0.0.1:8789',
            'physical_hardware':False}
    try:
        value=json.loads((STATE/'status.json').read_text())
        result['physics']=value
        result['feedback_age_s']=time.time()-value['timestamp']
    except (OSError,ValueError):pass
    try:
        with urllib.request.urlopen('http://127.0.0.1:8789/api/status',timeout=2) as f:result['tasks']=json.load(f)
    except OSError:pass
    return result

def start(args):
    if owned_pid():raise RuntimeError('Isaac execution is already running; use status or restart')
    STATE.mkdir(parents=True,exist_ok=True)
    retire_interrupted_runs()
    # MTC editing stays at :8787. This target stores only execution snapshots
    # supplied by the common router, never another editable task catalogue.
    (STATE/'tasks/tasks').mkdir(parents=True,exist_ok=True)
    sys.path.insert(0,str(ROOT/'console'))
    database=STATE/'warehouse.sqlite3'
    if not database.exists():
        candidates=[ROOT/'.runtime/warehouse/moveit.sqlite3']
        candidates=[p for p in candidates if p.is_file()]
        if candidates:
            with sqlite3.connect(candidates[0].as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(database) as dst:src.backup(dst)
    for file in ('status.json','planning-scene-ready.json'):(STATE/file).unlink(missing_ok=True)
    isaac=Path(os.environ.get('ISAAC_SIM_PATH',Path.home()/'IsaacSim-6.2.0'))
    command=[str(isaac/'python.sh'),str(HERE/'run_sim.py'),'--cameras',args.cameras]
    if not args.gui:command+=['--headless']
    if args.specimen:command+=['--specimen']
    if args.printer_specimen:command+=['--printer-specimen',args.printer_specimen]
    with (STATE/'isaac.log').open('w') as log:
        proc=subprocess.Popen(command,env=os.environ|ENV,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    (STATE/'pid').write_text(str(proc.pid))
    wait_for(lambda:status().get('feedback_age_s',100)<2,150,'PhysX feedback')
    container(NAMES[1],'source /opt/ros/jazzy/setup.bash; source /workspace/install/setup.bash; source /opt/rebot-bt/install/setup.bash; exec ros2 launch /workspace/integrations/isaac_sim/planning.launch.py > /sim/moveit.log 2>&1')
    wait_for(lambda:(STATE/'planning-scene-ready.json').exists(),60,'MoveIt collision scene')
    container(NAMES[0],'exec bash /workspace/integrations/isaac_sim/console.sh')
    wait_for(lambda:status().get('tasks',{}).get('backend',{}).get('ready'),60,'native MTC execution')
    if args.cameras=='all':start_search()
    from rebot_tasks.gateway_control import start as start_gateway
    start_gateway()
    print('Isaac Sim + MoveIt + MTC: http://127.0.0.1:8787/?target=isaac (ROS 75)')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=['start','stop','restart','status'])
    p.add_argument('--gui',action='store_true');p.add_argument('--cameras',choices=['off','front','all'],default='front')
    p.add_argument('--specimen',action='store_true')
    p.add_argument('--printer-specimen',choices=['printer_left','printer_right'])
    args=p.parse_args()
    if args.command=='status':print(json.dumps(status(),indent=2));return
    with lifecycle_lock():
        if args.command in ('stop','restart'):stop()
        if args.command in ('start','restart'):
            already_running=owned_pid()
            try:start(args)
            except BaseException:
                if not already_running:stop()
                raise

if __name__=='__main__':main()
