#!/usr/bin/env python3
"""Manage only the search UI/worker. Does not start motors or reset errors."""
import argparse,json,os,signal,subprocess,sys,time
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()
# Host-side diagnostics can run without a sourced ROS workspace.
sys.path.append(str(Path(__file__).resolve().parents[1] / 'src/rebot_vr_mock'))
from rviz_window import find_rviz_pid
from grasp_surface_selection import SURFACE_LABELS
from grasp_lifecycle import freshness, process_info, read_json, reap_owned, search_pending
ROOT=Path(__file__).resolve().parents[1]
# Container-only RViz helpers import this module from /workspace. parent.parent
# remains valid at the filesystem root; parents[1] did not.
OUT=ROOT/'.runtime/grasp-search';WORK=_rebot_paths.work_root

def process(name,needle):
    p=OUT/(name+'.pid')
    try:pid=int(p.read_text())
    except (OSError,ValueError):return None
    info=process_info(pid)
    if info and needle in info['args']:return pid
    return None


def wait_search_ready(timeout=180., include_tracking=True, *, require_models=True, expected_pid=None):
    """Host-side readiness: fresh status, selected models/planner and pinned streams."""
    deadline=time.monotonic()+timeout
    while True:
        pid=process('search',str(ROOT/'tools/grasp_search.py'))
        if not pid:
            if expected_pid and process_info(expected_pid) and time.monotonic()<deadline:
                time.sleep(.1);continue
            raise RuntimeError('Search worker is not running; see '+str(OUT/'search.log'))
        if expected_pid and pid!=expected_pid:
            raise RuntimeError('Search worker changed during startup; no second worker started')
        state=read_json(OUT/'status.json')
        pending=search_pending(state,pid,now=time.time(),require_models=require_models)
        if include_tracking and (OUT/'tracking.enabled').is_file():
            tracker=process('tracking',str(ROOT/'tools/d555_specimen_tracker.py'))
            health=read_json(OUT/'tracking-camera.json')
            if not tracker or not freshness(health.get('last_frame_at'),time.time()):
                pending.append('D555: '+(health.get('error') or 'enabled stream unavailable'))
        if not pending:return state
        if time.monotonic()>=deadline:
            raise RuntimeError('Search readiness timed out: '+'; '.join(pending))
        time.sleep(.2)


def _stop_process(name, needle, *, timeout=45.):
    pid=process(name,needle)
    if not pid:return None
    try:os.kill(pid,signal.SIGINT)
    except ProcessLookupError:return pid
    deadline=time.monotonic()+timeout
    while process(name,needle)==pid:
        if time.monotonic()>=deadline:
            raise RuntimeError(f'{name} still exiting after {timeout:g}s; see {OUT/(name+".log")}')
        time.sleep(.1)
    return pid


def stop_tracking(*, preserve=True):
    """Stop the camera owner while retaining the configured choice on planning stop."""
    import fcntl
    OUT.mkdir(parents=True,exist_ok=True)
    flag=OUT/'tracking.enabled'
    with (OUT/'tracking.lock').open('ab') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        enabled=flag.is_file()
        flag.unlink(missing_ok=True)
        try:
            _stop_process('tracking',str(ROOT/'tools/d555_specimen_tracker.py'),timeout=12.)
        finally:
            if preserve and enabled:flag.touch()


def stop_search(preserve_tracking=True):
    """Aggregate auxiliary teardown failures without touching motor ownership."""
    errors=[]
    try:stop_tracking(preserve=preserve_tracking)
    except Exception as exc:errors.append(f'D555: {exc}')
    try:
        pid=_stop_process('search',str(ROOT/'tools/grasp_search.py'))
        report=read_json(OUT/'shutdown.json')
        if pid and report.get('worker_pid')!=pid:
            errors.append('Search worker exited without cleanup acknowledgement; inspect owned children and search.log')
        if not pid or report.get('worker_pid')==pid:
            if report.get('owned',{}).get('complete'):
                reap_owned(report['owned'])
                report.update(errors=[],cleanup_verified_at=time.time())
                temp=OUT/'shutdown.tmp';temp.write_text(json.dumps(report,indent=2));temp.replace(OUT/'shutdown.json')
            else:
                errors.extend(report.get('errors',[]))
    except Exception as exc:errors.append(f'search: {exc}')
    try:stop_rviz()
    except Exception as exc:errors.append(f'RViz: {exc}')
    if errors:raise RuntimeError('Search cleanup incomplete: '+'; '.join(errors))
    return {'stopped':True,'tracking_enabled':(OUT/'tracking.enabled').is_file()}

def spawn(name,args):
    OUT.mkdir(parents=True,exist_ok=True)
    env={**os.environ,'ROS_DOMAIN_ID':'73','ROS_AUTOMATIC_DISCOVERY_RANGE':'LOCALHOST','OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1'}
    import shlex
    local_ros=WORK/'grasp-search-ros/root/opt/ros/jazzy'
    env['PYTHONPATH']=str(local_ros/'lib/python3.12/site-packages')+':'+env.get('PYTHONPATH','')
    env['LD_LIBRARY_PATH']=str(local_ros/'lib')+':'+env.get('LD_LIBRARY_PATH','')
    command='source /opt/ros/jazzy/setup.bash\nexport PYTHONPATH='+shlex.quote(str(ROOT/'src/rebot_vr_mock'))+':${PYTHONPATH:-}\nexec '+shlex.join(args)
    if name=='tracking':
        # Match the locally installed pyrealsense2 to its SDK, ahead of the
        # different patch release that the Jazzy setup script adds to the path.
        command=command.replace('\nexec ', '\nexport LD_LIBRARY_PATH=/usr/local/lib:${LD_LIBRARY_PATH:-}\nexec ',1)
    with open(OUT/(name+'.log'),'a') as log:p=subprocess.Popen(['bash','-c',command],stdout=log,stderr=subprocess.STDOUT,env=env,start_new_session=True)
    (OUT/(name+'.pid')).write_text(str(p.pid));return p

def owner_status_path():
    root = _rebot_paths.state_root if WORK == _rebot_paths.work_root else WORK/'rs-observer'
    return root/'hardware-sink-status.json'


def restart_search_worker():
    """Recover an idle search after motor recovery; never change torque or RViz."""
    node=str(ROOT/'tools/grasp_search.py')
    pid=process('search',node)
    if not pid:raise RuntimeError('Search worker is not running')
    state=json.loads((OUT/'status.json').read_text())
    if state.get('busy') is not False:raise RuntimeError('Search worker busy; finish/stop before recovery')

    def ready():
        s=json.loads(owner_status_path().read_text())
        if (not 0<=time.time()-s.get('timestamp',0)<.75 or not s.get('enabled')
                or not s.get('gravity_ready') or s.get('fault') or s.get('hold_requested')
                or s.get('feedback_errors') or s.get('released_sides')
                or s.get('tracking')!={'left':False,'right':False}):
            raise RuntimeError('Motor owner not ready/idle; recover planning before restarting search')
    ready()
    # The region may have been dragged without Save. Preserve the visible placement.
    region=OUT/'session-region.json'
    temp=region.with_suffix('.tmp')
    temp.write_text(json.dumps({'frame':'world','region':state['region']},indent=2));temp.replace(region)
    os.kill(pid,signal.SIGINT)
    deadline=time.monotonic()+15
    while process('search',node) and time.monotonic()<deadline:time.sleep(.1)
    if process('search',node):raise RuntimeError('Search still exiting; no second worker started')
    ready()
    p=spawn('search',['/usr/bin/python3',node,'--arm',state['arm'],
        '--grasp-backend',state['grasp_backend'],'--region',str(region),
        '--status',str(owner_status_path()),
        '--runtime',str(WORK/'graspnet-spike')])
    deadline=time.monotonic()+20
    while time.monotonic()<deadline:
        if p.poll() is not None:raise RuntimeError('Search recovery failed: '+str(OUT/'search.log'))
        current=json.loads((OUT/'status.json').read_text())
        if current.get('worker_pid')==p.pid and current.get('recovery_required') is False:
            return
        time.sleep(.1)
    raise RuntimeError('Search recovery status unavailable: '+str(OUT/'search.log'))

def trigger_service(operation):
    # Called by the ROS-enabled child below. The public CLI also works in shells
    # where the Jazzy Python packages have not been sourced.
    import rclpy
    from std_srvs.srv import Trigger
    rclpy.init(args=[])
    node = rclpy.create_node('grasp_model_cli_' + str(os.getpid()))
    try:
        client = node.create_client(Trigger, '/grasp_search/' + operation)
        if not client.wait_for_service(timeout_sec=5.):
            raise RuntimeError(f'Grasp service {operation} unavailable. Check the search worker.')
        future = client.call_async(Trigger.Request())
        rclpy.spin_until_future_complete(node, future, timeout_sec=250. if operation == 'models/load' else 15.)
        if not future.done():
            raise RuntimeError('No acknowledgement; inspect rebot-grasp status before issuing another request')
        result = future.result()
        if not result.success:
            raise RuntimeError(result.message)
        print(json.dumps(json.loads(result.message), indent=2) if operation.startswith('models/') else result.message)
    finally:
        node.destroy_node()
        rclpy.shutdown()


def show_saved_plan(folder):
    import rclpy
    from rcl_interfaces.msg import Parameter, ParameterType, ParameterValue
    from rcl_interfaces.srv import SetParametersAtomically
    rclpy.init(args=[])
    n=rclpy.create_node('grasp_display_cli_'+str(os.getpid()))
    try:
        client=n.create_client(SetParametersAtomically,'/grasp_search/show_plan')
        if not client.wait_for_service(timeout_sec=5.):raise RuntimeError('Search display worker unavailable')
        value=ParameterValue(type=ParameterType.PARAMETER_STRING,string_value=str(Path(folder).resolve()))
        future=client.call_async(SetParametersAtomically.Request(parameters=[Parameter(name='capture',value=value)]))
        rclpy.spin_until_future_complete(n,future,timeout_sec=20.)
        if not future.done():raise RuntimeError('No display acknowledgement')
        result=future.result().result
        if not result.successful:raise RuntimeError(result.reason)
        print('Published capture-matched cloud and plan to RViz')
    finally:
        n.destroy_node();rclpy.shutdown()


def _wait_tracking(timeout=20., *, expected_pid=None):
    deadline=time.monotonic()+timeout
    while True:
        pid=process('tracking',str(ROOT/'tools/d555_specimen_tracker.py'))
        if not pid:
            if expected_pid and process_info(expected_pid) and time.monotonic()<deadline:
                time.sleep(.1);continue
            raise RuntimeError('D555 tracker exited; see '+str(OUT/'tracking.log'))
        if expected_pid and pid!=expected_pid:
            raise RuntimeError('D555 tracker changed during startup')
        health=read_json(OUT/'tracking-camera.json')
        if freshness(health.get('last_frame_at'),time.time()):
            return {'state':'streaming',**health}
        if time.monotonic()>=deadline:
            raise RuntimeError('D555 stream not ready: '+(health.get('error') or 'no fresh camera frames'))
        time.sleep(.2)


def ensure_tracking():
    """Preserve disabled policy; reuse a healthy stream or restore an enabled one."""
    if not (OUT/'tracking.enabled').is_file():return {'state':'disabled'}
    pid=process('tracking',str(ROOT/'tools/d555_specimen_tracker.py'))
    health=read_json(OUT/'tracking-camera.json')
    if pid and freshness(health.get('last_frame_at'),time.time()):
        return {'state':'streaming',**health}
    return tracking(True,reconnect=True,ensure=True)


def tracking(enable, *, reconnect=False, ensure=False):
    if not enable:
        stop_tracking(preserve=False)
        return {'state':'disabled'}
    import fcntl
    OUT.mkdir(parents=True,exist_ok=True)
    script=str(ROOT/'tools/d555_specimen_tracker.py')
    flag=OUT/'tracking.enabled'
    with (OUT/'tracking.lock').open('ab') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if reconnect and not flag.is_file():return {'state':'disabled'}
        if enable and not process('search',str(ROOT/'tools/grasp_search.py')):
            raise RuntimeError('Start the search display first')
        pid=process('tracking',script)
        health=read_json(OUT/'tracking-camera.json')
        if ensure and pid and freshness(health.get('last_frame_at'),time.time()):
            return {'state':'streaming',**health}
        if reconnect and pid:
            flag.unlink(missing_ok=True)
            try:_stop_process('tracking',script,timeout=12.)
            finally:flag.touch()
            pid = None
        flag.touch()
        expected_pid=None
        if not pid:
            # A previous worker's recent frame cannot certify the new owner.
            (OUT/'tracking-camera.json').unlink(missing_ok=True)
            (OUT/'tracking-surfaces.json').unlink(missing_ok=True)
            expected_pid=spawn('tracking',['/usr/bin/python3',script]).pid
        return _wait_tracking(expected_pid=expected_pid)


def _container_rviz_stop():
    pids=[]
    for folder in Path('/proc').glob('[0-9]*'):
        info=process_info(folder.name)
        if (info and Path(info['args'][0]).name=='rviz2'
                and '/workspace/config/grasp-search.rviz' in info['args']):
            pids.append(info)
    for info in pids:
        try:os.kill(info['pid'],signal.SIGINT)
        except ProcessLookupError:pass
    deadline=time.monotonic()+10.
    def same_owner(info):
        current=process_info(info['pid'])
        return current and current['started']==info['started'] and current['args']==info['args']
    while any(same_owner(info) for info in pids):
        if time.monotonic()>=deadline:raise RuntimeError('RViz still exiting; no forced restart')
        time.sleep(.1)


def stop_rviz():
    inspected=subprocess.run(['docker','inspect','--format','{{.State.Running}}','rebot-planning'],
                             capture_output=True,text=True,timeout=5)
    if inspected.returncode:
        if 'No such object' in inspected.stderr or 'No such container' in inspected.stderr:return
        raise RuntimeError(inspected.stderr.strip() or 'Cannot inspect planning container')
    if inspected.stdout.strip()!='true':return
    result=subprocess.run(['docker','exec','rebot-planning','python3',
                           '/workspace/tools/grasp_search_cli.py','_rviz-stop'],
                          capture_output=True,text=True,timeout=15)
    if result.returncode:raise RuntimeError(result.stderr.strip() or result.stdout.strip())


def _container_rviz_ready():
    """Runs only inside the sourced container; the host API has no ROS import."""
    import rclpy
    from grasp_lifecycle import wait_rviz
    rclpy.init(args=[])
    node=rclpy.create_node('grasp_rviz_readiness_'+str(os.getpid()))
    started=time.monotonic();seen=None;visible_at=None
    def probe():
        nonlocal seen,visible_at
        pid=find_rviz_pid()
        info=process_info(pid) if pid else None
        if not info:
            if seen or time.monotonic()-started>3:
                try:detail=(OUT/'rviz.log').read_text(errors='replace')[-2500:]
                except OSError:detail='See docker logs rebot-planning'
                return {'error':'process exited or unavailable. '+detail}
            return {'ready':False}
        if seen is not None and seen!=info:
            return {'error':'process changed during startup; no automatic restart'}
        seen=info
        rclpy.spin_once(node,timeout_sec=.1)
        if 'grasp_search_rviz' in node.get_node_names():
            if visible_at is None:visible_at=time.monotonic()
        else:visible_at=None
        return {'pid':pid,'ready':visible_at is not None and time.monotonic()-visible_at>=2.}
    try:print(json.dumps(wait_rviz(probe)))
    finally:
        node.destroy_node()
        rclpy.shutdown()


def wait_rviz_ready():
    result=subprocess.run(['docker','exec','-e','ROS_DOMAIN_ID=73','rebot-planning','bash','-ec',
        'source /opt/ros/jazzy/setup.bash\nsource /workspace/install/setup.bash\nexec python3 /workspace/tools/grasp_search_cli.py _rviz-ready'],
        capture_output=True,text=True,timeout=35)
    if result.returncode:raise RuntimeError(result.stderr.strip() or result.stdout.strip() or 'RViz readiness failed')
    return json.loads(result.stdout.strip().splitlines()[-1])

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('command',choices=['start','stop','status','utm-status','rviz','locate-scale','load','unload','model-status','mtc-observe-plan','mtc-pick-plan','mtc-pick','track','track-stop','track-reconnect','track-ensure','show-plan','surface','surfaces','refresh-beds']);parser.add_argument('--arm',choices=['left','right'])
    parser.add_argument('surface_name',nargs='?',choices=list(SURFACE_LABELS),help='Support for the surface command')
    parser.add_argument('--capture',type=Path,help='Registered capture directory for show-plan')
    parser.add_argument('--no-preload', action='store_true', help='Start with all models unloaded')
    parser.add_argument('--preserve-tracking',action='store_true',help='Retain the D555 enabled preference on stop')
    parser.add_argument('--grasp-backend',choices=['yolo_obb','yolo_foundationpose','graspnet'],default='yolo_foundationpose');a=parser.parse_args()
    node=str(ROOT/'tools/grasp_search.py');cfg=str(ROOT/'config/grasp-search.rviz')
    if (a.command=='surface') != (a.surface_name is not None):
        parser.error('Use surface NAME to select a search surface')
    if a.command=='utm-status':
        from utm_status import utm_status
        print(json.dumps(utm_status(ROOT), indent=2, allow_nan=False))
        return
    if a.command=='refresh-beds':
        from grasp_bed_refresh import sync_bed_heights
        print(sync_bed_heights(ROOT))
        return
    if a.command=='track-ensure':
        print(json.dumps(ensure_tracking()));return
    if a.command in ('track','track-stop','track-reconnect'):
        tracking(a.command!='track-stop', reconnect=a.command=='track-reconnect');return
    if a.command=='show-plan':
        if not a.capture:parser.error('show-plan requires --capture DIRECTORY')
        env={**os.environ,'ROS_DOMAIN_ID':'73','ROS_AUTOMATIC_DISCOVERY_RANGE':'LOCALHOST'}
        subprocess.run(['bash','-c','source /opt/ros/jazzy/setup.bash && exec /usr/bin/python3 "$@"',
                        'show-plan',str(Path(__file__).resolve()),'_show-plan',str(a.capture.resolve())],env=env,check=True)
        return
    if a.command.startswith('mtc-') and not a.arm:
        parser.error('Select --arm right or --arm left for a specimen pick')
    a.arm=a.arm or 'left'
    if a.command in ('load', 'unload', 'model-status','mtc-observe-plan','mtc-pick-plan','mtc-pick','surfaces','surface'):
        if a.command in ('surface','surfaces'):
            op='surfaces/'+(a.surface_name or 'list')
        elif a.command.startswith('mtc-'):
            op = a.arm + '/' + {'mtc-observe-plan':'mtc_observe_plan','mtc-pick-plan':'graspnet_mtc_plan','mtc-pick':'graspnet_mtc_pick'}[a.command]
        else:
            op = 'models/' + ('status' if a.command=='model-status' else a.command)
        env = {**os.environ, 'ROS_DOMAIN_ID': '73', 'ROS_AUTOMATIC_DISCOVERY_RANGE': 'LOCALHOST'}
        result = subprocess.run(['bash', '-c',
            'source /opt/ros/jazzy/setup.bash && exec /usr/bin/python3 "$@"',
            'grasp-model-cli', str(Path(__file__).resolve()), '_grasp-service', op], env=env)
        raise SystemExit(result.returncode)
    if a.command=='locate-scale':
        script=str(ROOT/'tools/scale_localize.py')
        if process('scale-localization',script):raise RuntimeError('Scale localization already running')
        state=OUT/'status.json'
        if process('search',node) and state.exists() and json.loads(state.read_text()).get('busy'):
            raise RuntimeError('Search busy; finish it before locating scale')
        p=spawn('scale-localization',['/usr/bin/python3',script]);code=p.wait()
        if code:raise RuntimeError('Scale localization failed; see '+str(OUT/'scale-localization.log'))
        print('Scale localized and scene updated; see '+str(OUT/'scale-localization.log'));return
    if a.command=='start':
        if process('search',node):
            state=json.loads((OUT/'status.json').read_text())
            if state.get('arm','left')!=a.arm:raise RuntimeError('Search already running for '+state.get('arm','left')+'; finish the idle worker before switching arms')
            if state.get('grasp_backend','graspnet')!=a.grasp_backend:raise RuntimeError('Search already running with a different grasp backend; select the backend in the grasp model console')
            wait_search_ready(include_tracking=False,require_models=not a.no_preload)
            print('Search already running and ready; no motion');return
        (OUT/'shutdown.json').unlink(missing_ok=True)
        p=spawn('search',['/usr/bin/python3',node,'--arm',a.arm,'--grasp-backend',a.grasp_backend,'--status',str(owner_status_path()),'--runtime',str(WORK/'graspnet-spike'), *(['--no-preload'] if a.no_preload else [])])
        wait_search_ready(include_tracking=False,require_models=not a.no_preload,expected_pid=p.pid)
        print('Search UI started. No robot movement. Run rebot-grasp rviz; choose Left/Right arm, then 3-view scan or 3-view scan and PICK in the region menu.')
    elif a.command=='rviz':
        import fcntl
        OUT.mkdir(parents=True,exist_ok=True)
        rviz_lock=(OUT/'rviz.lock').open('ab')
        fcntl.flock(rviz_lock,fcntl.LOCK_EX)
        # Reuse the running physical Planning RViz parameters (URDF/SRDF/kinematics).
        import shlex
        probe = r"""import pathlib,json
fallback=[]
for entry in pathlib.Path('/proc').glob('[0-9]*/cmdline'):
 try: args=entry.read_bytes().decode().split('\0')
 except (OSError,UnicodeError): continue
 if not args: continue
 paths=[args[i+1] for i,arg in enumerate(args[:-1]) if arg=='--params-file']
 if pathlib.Path(args[0]).name=='rviz2' and '/workspace/.runtime/planning/planning.rviz' in args:
  print(json.dumps(paths));break
 if pathlib.Path(args[0]).name=='move_group': fallback=paths[:1]
else:
 if not fallback: raise SystemExit('Physical MoveIt parameters unavailable')
 print(json.dumps(fallback))
"""
        # A viewer request can arrive while ROS launch is still writing
        # parameters. Recheck discovery only, never restart the stack here.
        deadline=time.monotonic()+20
        while True:
            try:
                params=json.loads(subprocess.check_output(['docker','exec','rebot-planning','python3','-c',probe],
                                                          text=True,stderr=subprocess.PIPE))
                break
            except subprocess.CalledProcessError as exc:
                if 'Physical MoveIt parameters unavailable' not in (exc.stderr or '') or time.monotonic()>=deadline:
                    raise RuntimeError((exc.stderr or 'RViz parameters unavailable').strip()) from exc
                time.sleep(.3)
        if not params:raise RuntimeError('Physical Planning RViz has no parameter files')
        from planning_operator import start as start_planning_operator
        from rviz_mtc_browser import start as start_mtc_browser
        start_planning_operator()
        start_mtc_browser()
        # Both MotionPlanning displays publish the same interactive-marker server.
        # Keep one window; stop only the default RViz, never the planning nodes.
        close_default = r"""import pathlib,os,signal,time
pids=[]
for entry in pathlib.Path('/proc').glob('[0-9]*/cmdline'):
 try: args=entry.read_bytes().decode().split('\0')
 except (OSError,UnicodeError): continue
 if args and pathlib.Path(args[0]).name=='rviz2' and '/workspace/.runtime/planning/planning.rviz' in args:
  pid=int(entry.parent.name);os.kill(pid,signal.SIGINT);pids.append(pid)
for _ in range(50):
 if not any(pathlib.Path(f'/proc/{pid}').exists() for pid in pids):break
 time.sleep(.1)
else:raise SystemExit('Default RViz still exiting; no second window started')
"""
        subprocess.run(['docker','exec','rebot-planning','python3','-c',close_default],check=True)
        existing=r"""import sys,pathlib
sys.path.insert(0,'/workspace/tools')
from rviz_window import find_rviz_pid
pid=find_rviz_pid()
if pid:
 p=pathlib.Path('/workspace/.runtime/grasp-search/rviz-container.pid');p.parent.mkdir(parents=True,exist_ok=True);p.write_text(str(pid))
 print(pid)
"""
        if subprocess.check_output(['docker','exec','rebot-planning','python3','-c',existing],text=True).strip():
            wait_rviz_ready()
            print('Search/place RViz ready; no duplicate started');return
        params.append('/workspace/config/warehouse.yaml')
        params.append('/workspace/config/rviz-ik.yaml')
        parameter_args=shlex.join([item for path in params for item in ['--params-file',path]])
        cmd="source /opt/ros/jazzy/setup.bash; source /workspace/install/setup.bash; if test -f /workspace/.runtime/grasp-search/rviz-container.pid && kill -0 $(cat /workspace/.runtime/grasp-search/rviz-container.pid) 2>/dev/null && grep -azq '/workspace/config/grasp-search.rviz' /proc/$(cat /workspace/.runtime/grasp-search/rviz-container.pid)/cmdline 2>/dev/null; then exit 0; fi; rviz2 -d /workspace/config/grasp-search.rviz --ros-args -r __node:=grasp_search_rviz "+parameter_args+" > /workspace/.runtime/grasp-search/rviz.log 2>&1 & echo $! > /workspace/.runtime/grasp-search/rviz-container.pid; wait"
        subprocess.Popen(['docker','exec','-e','ROS_DOMAIN_ID=73','rebot-planning','bash','-c',cmd],start_new_session=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        wait_rviz_ready()
        print('Search RViz process and ROS node ready in existing planning container')
    elif a.command=='status':
        print('worker',process('search',node),'rviz',process('rviz',cfg))
        f=OUT/'status.json';print(f.read_text() if f.exists() else 'No status yet')
    else:
        stop_search(preserve_tracking=a.preserve_tracking)
        print('Search stopped; existing planning/motor owner unchanged; no torque OFF')
if __name__=='__main__':
    try:
        if len(sys.argv)==2 and sys.argv[1]=='_rviz-stop':_container_rviz_stop()
        elif len(sys.argv)==2 and sys.argv[1]=='_rviz-ready':_container_rviz_ready()
        elif len(sys.argv)==3 and sys.argv[1]=='_show-plan':show_saved_plan(sys.argv[2])
        elif len(sys.argv) == 3 and sys.argv[1] == '_grasp-service' and sys.argv[2] in (
                *('surfaces/'+name for name in [*SURFACE_LABELS,'list']),
                'models/load','models/unload','models/status','left/mtc_observe_plan','right/mtc_observe_plan','left/graspnet_mtc_plan','right/graspnet_mtc_plan',
                'left/graspnet_mtc_pick','right/graspnet_mtc_pick'):
            trigger_service(sys.argv[2])
        else:
            main()
    except Exception as e:print('rebot-grasp:',e,file=sys.stderr);sys.exit(1)
