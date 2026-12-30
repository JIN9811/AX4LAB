"""Readiness and ownership of planning's host-side companion services."""
import json
import os
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()

import signal
import subprocess
import sys
import time
import uuid
from urllib.request import urlopen

from rviz_mtc_browser import ensure_editor_running

PROC=Path('/proc')

def read_state(root):
    path=Path(root)/'.runtime/planning/services.json'
    try:
        data=json.loads(path.read_text())
    except FileNotFoundError:
        data={}
    if not isinstance(data,dict) or not isinstance(data.get('owned',{}),dict):
        raise RuntimeError('Invalid planning service ownership record')
    return dict(data,owned=dict(data.get('owned',{})))


def update_state(root,**updates):
    state=read_state(root);state.update(updates,timestamp=time.time())
    path=Path(root)/'.runtime/planning/services.json';path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(state,indent=2));temp.replace(path)
    return state


def scene_root(root):
    root=Path(root).resolve()
    # Standalone checkouts keep their scene alongside the robot. Never
    # launch the installed workcell on behalf of a different workspace.
    sibling = root.parent/'workcell'
    default = (_rebot_paths.workcell_root if root==_rebot_paths.runtime_root
               else sibling if sibling.is_dir() else root.parent/'ax4lab-workcell')
    return Path(os.environ.get('AX4LAB_WORKCELL') or os.environ.get('AX4LAB_SCENE_ASSETS') or default).resolve()


def service_identity(root,name):
    """Only identify this workspace's process; PID reuse and zombies are not ownership."""
    root=Path(root).resolve()
    try:
        saved=None
        if name=='scene':
            pid=int(json.loads((root/'.runtime/workcell-scene/server-process.json').read_text())['pid'])
            token=os.fsencode(scene_root(root)/'server.py');cwd=scene_root(root)
        elif name=='gateway':
            saved=json.loads((root/'.runtime/target-gateway/pid').read_text())
            pid=saved if type(saved) is int else int(saved['pid'])
            token=b'rebot_tasks.target_gateway';cwd=root/'console'
        else:raise ValueError('Unknown shared planning service')
        proc=PROC/str(pid);args=(proc/'cmdline').read_bytes().split(b'\0')
        stat=(proc/'stat').read_text().rsplit(')',1)[1].split()
        if pid<=1 or token not in args or stat[0]=='Z' or (proc/'cwd').resolve()!=cwd:return None
        if isinstance(saved,dict) and (str(saved.get('start_time'))!=stat[19]
                or saved.get('workspace')!=str(root)):return None
        return dict(pid=pid,start=int(stat[19]))
    except (OSError,ValueError,KeyError,IndexError):return None


def scene_running():
    try:
        with urlopen('http://127.0.0.1:8795/api/layout',timeout=1) as response:
            return json.load(response)['layout']['schema']=='ax4lab.layout.v1'
    except (OSError,ValueError,KeyError,TypeError):return False


def scene_started_here(identity,token):
    try:
        return os.fsencode('REBOT_PLANNING_SERVICE_OWNER='+token) in (
            PROC/str(identity['pid'])/'environ').read_bytes().split(b'\0')
    except (OSError,KeyError,TypeError):return False


def ensure_services(root):
    root=Path(root);state=read_state(root);owned=state['owned'];components={};errors=[]
    token=uuid.uuid4().hex;started_gateway=False
    before={name:service_identity(root,name) for name in ('scene','gateway')}
    # An independent replacement is never inherited by a previous session lease.
    for name,identity in before.items():
        if name in owned and owned[name]!=identity:owned.pop(name)
    # Reopening the viewer must not overwrite the planning lifecycle.
    if state.get('phase')=='starting':
        update_state(root,owned=owned,phase='starting_services')
    def start_scene():
        if scene_running():return
        if before['scene']:
            raise RuntimeError('Scene server is alive but not responding; no duplicate started')
        subprocess.run([sys.executable,str(scene_root(root)/'scene_cli.py'),'start'],
                       check=True,capture_output=True,text=True,timeout=15,
                       env=os.environ|{'REBOT_PLANNING_SERVICE_OWNER':token})
    for label,start in [('Workcell scene',start_scene),('MTC editor',lambda:ensure_editor_running(planning=True))]:
        try:
            result=start()
            if label=='MTC editor':started_gateway=bool((result or {}).get('gateway_started'))
            components[label]=dict(ready=True,error='')
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as error:
            detail=(getattr(error,'stderr',None) or str(error)).strip()
            errors.append(f'{label} could not start: {detail}')
            components[label]=dict(ready=False,error=detail)
        finally:
            # Record newly spawned shared children even when their readiness failed.
            for name,identity in before.items():
                current=service_identity(root,name)
                created=started_gateway if name=='gateway' else scene_started_here(current,token)
                if identity is None and current is not None and created:owned[name]=current
            update_state(root,owned=owned,components=components,errors=errors)
    return errors


def scene_problem(root,*,now=None):
    try:
        s=json.loads((Path(root)/'.runtime/workcell-scene/moveit-status.json').read_text())
        age=(time.time() if now is None else now)-s['timestamp']
        if not 0<=age<5:return 'Workcell scene status is stale'
        # Live UTM/scale serial is not required: retained model state remains valid.
        if s.get('revision') is None or s.get('revision')!=s.get('source_revision'):
            return s.get('message') or 'Workcell geometry has not been applied'
        if s.get('state')!='connected' and not (
                s.get('state')=='pending' and s.get('message')=='Applying printer beds'):
            return s.get('message') or 'Workcell scene is not ready'
        if not s.get('objects'):return 'Workcell geometry is missing'
        return None
    except (OSError,ValueError,KeyError,TypeError):return 'Workcell scene status unavailable'


def stop_editor():
    from rviz_mtc_browser import stop_editor as stop
    return stop()


def stop_search():
    from grasp_search_cli import stop_search as stop
    return stop(preserve_tracking=True)


def stop_browser():
    from rviz_mtc_browser import stop
    return stop()


def stop_operator():
    from planning_operator import stop
    return stop()


def stop_gateway():
    from rviz_mtc_browser import stop_gateway as stop
    return stop()


def stop_scene(root,identity):
    if service_identity(root,'scene')!=identity:return
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'console'))
    from rebot_tasks.process_handle import terminate_owned
    terminate_owned(identity['pid'], lambda: service_identity(root,'scene')==identity)
    deadline=time.monotonic()+5
    while service_identity(root,'scene')==identity and time.monotonic()<deadline:time.sleep(.05)
    if service_identity(root,'scene')==identity:raise RuntimeError('Scene server did not exit')
    # Unlike scene_cli stop, do not stop unrelated Isaac/MoveIt connectors.


def stop_services(root,*,model_refresh=False):
    root=Path(root);state=read_state(root);owned=state['owned'];errors=[]
    # A retained-HOLD model refresh is not a session shutdown. Keep GUI requests,
    # the host rearm server and shared scene/gateway alive while ROS reloads.
    actions=([('Vision workers',stop_search)] if model_refresh else
             [('MTC editor',stop_editor),('Vision workers',stop_search),
              ('MTC browser',stop_browser),('Planning operator',stop_operator)])
    for name,stop in actions:
        try:stop()
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:errors.append(f'{name}: {exc}')
    shared=[] if model_refresh else [('gateway',stop_gateway),('scene',lambda:stop_scene(root,owned['scene']))]
    for name,stop in shared:
        if name not in owned:continue
        try:
            if service_identity(root,name)==owned[name]:stop()
            owned.pop(name)
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:errors.append(f'{name}: {exc}')
    update_state(root,owned=owned,phase='cleanup_failed' if errors else 'auxiliary_stopped',errors=errors)
    return errors
