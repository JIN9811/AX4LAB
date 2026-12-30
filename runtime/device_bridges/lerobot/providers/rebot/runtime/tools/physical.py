#!/usr/bin/env python3
"""Start/stop/restart the complete physical Quest VR stack on this workstation.

LeRobot Robot.connect enables measured-pose HOLD by default after camera startup.
Stop closes the session's motor process and CAN sockets without torque OFF.
Manual controls use the live session, or open/acknowledge/close once when idle.
"""
import argparse,fcntl,json,os,shlex,signal,subprocess,time,sys
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.side_identity import SIDE_SCHEMA
from rebot_vr_mock.hardware_gripper import GripperControlConfig
from rebot_vr_mock.joint_interpolation import InterpolationConfig
WORK=_rebot_paths.work_root
RUNTIME=_rebot_paths.state_root
SERVICE=WORK/'xrobotoolkit-runtime/service/opt/apps/roboticsservice'
PYTHON=RUNTIME/'venv/bin/python'
ADAPTER=ROOT/'tools/hardware_vr.py'
SDK=SERVICE/'SDK/arm64/libPXREARobotSDK.so'
OWNER=ROOT/'tools/hardware_sink.py'
XR_RUNTIME=WORK/'xrobotoolkit-runtime'
XR_PYTHON=XR_RUNTIME/'venv/bin/python'
BRIDGE=ROOT/'tools/xrobotoolkit_bridge.py'
TOKEN=WORK/'quest-access/token.txt'
BRIDGE_LOG=XR_RUNTIME/'bridge-placo-physical.log'
WEB_LOG=RUNTIME/'web-input.log'
PID=RUNTIME/'hardware-sink.pid'
STATUS=RUNTIME/'hardware-sink-status.json'
LOG=RUNTIME/'hardware-sink.log'
NAME='rebot-vr-physical'
NATIVE=ROOT/'tools/native.py'
BROKER=ROOT/'tools/lerobot_broker.py'
NATIVE_RUNTIME=WORK/'lerobot-vr'

def run(*args,**kwargs):
    return subprocess.run(args,check=True,text=True,**kwargs)

def matching_processes(path):
    result=[]
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():continue
        try:
            args=(p/'cmdline').read_bytes().split(b'\0')
            if os.fsencode(path) in args or (p/'exe').resolve()==Path(path).resolve():result.append(int(p.name))
        except (OSError,PermissionError):pass
    return result

def alive(pid):
    try:return Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[0]!='Z'
    except OSError:return False

def terminate(pids):
    for pid in pids:os.kill(pid,signal.SIGINT)
    end=time.monotonic()+12
    while any(alive(p) for p in pids) and time.monotonic()<end:time.sleep(.1)
    if any(alive(p) for p in pids):
        raise RuntimeError('Graceful stop did not finish. No forced kill sent; inspect the log before proceeding.')

def container():
    p=subprocess.run(['docker','inspect',NAME],capture_output=True,text=True)
    if p.returncode:return None
    c=json.loads(p.stdout)[0]
    if not any(m['Source']==str(ROOT) and m['Destination']=='/workspace' for m in c['Mounts']):
        raise RuntimeError('Container belongs to a different workspace')
    return c

def stop():
    # Native finally requests HOLD, closes cameras, then _close-lerobot. Do not
    # hold physical.lock here: that child needs it to close the motor process.
    run(sys.executable,str(NATIVE),'stop')
    with control_lock():close_stack()


def close_stack(*,keep_toolkit=False):
    """Close this workspace's session services; never command torque OFF.

    Stop the motor writer before removing its inputs. A failure leaves the
    remaining components intact and is reported instead of forcing a kill.
    """
    close_owner()
    terminate(matching_processes(BRIDGE))
    terminate(matching_processes(BROKER))
    if (c:=container()) and c['State']['Running']:
        run('docker','stop','--time','15',NAME,stdout=subprocess.DEVNULL)
    if not keep_toolkit:terminate(matching_processes(SERVICE/'RoboticsServiceProcess'))


def control_lock():
    from rebot_vr_mock.motor_lifecycle import can_ownership
    return can_ownership(RUNTIME/'physical.lock')


def close_owner():
    if matching_processes(ADAPTER):
        raise RuntimeError('Legacy direct controller is running; not terminating an unrelated controller')
    terminate(matching_processes(OWNER))
    PID.unlink(missing_ok=True)
    print('Motor-control process and CAN connections closed. No torque OFF command sent.')

def owner_state():
    try:
        state=json.loads(STATUS.read_text())
        if not 0 <= time.time()-state['timestamp'] <= 5:
            raise RuntimeError('Hardware status is stale; keeping the existing owner untouched.')
        return state
    except (OSError,ValueError,KeyError) as exc:
        raise RuntimeError(f'Hardware status unavailable: {STATUS}') from exc


def port_open(port):
    import socket
    try:
        with socket.create_connection(('127.0.0.1',port),timeout=.25):return True
    except OSError:return False


def spawn(args,log_path,**kwargs):
    log_path.parent.mkdir(parents=True,exist_ok=True)
    with log_path.open('a') as log:
        return subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,
                                start_new_session=True,**kwargs)


def wait_ready(check,description,proc=None,timeout=15):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f'{description} exited; use rebot-vr logs.')
        if check():return
        time.sleep(.15)
    raise RuntimeError(f'{description} not ready after {timeout}s; use rebot-vr logs. No torque command sent.')


def owner_command(interpolation=None,gripper_control=None):
    options=[] if interpolation is None else [
        '--command-interpolation',interpolation.mode,
        '--command-interpolation-duration-s',str(interpolation.duration_s)]
    if gripper_control is not None:options+=gripper_control.cli_args()
    return ('source /opt/ros/jazzy/setup.bash && '
            'export ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST && '
            'export PYTHONPATH='+shlex.quote(str(ROOT/'src/rebot_vr_mock'))+':"$PYTHONPATH" && exec '+
            shlex.join([str(PYTHON),'-u',str(OWNER),'--drive','--manual-enable','--input-source','lerobot',
                        '--isolated-telemetry',
                        '--status-file',str(STATUS),'--session-lock',str(NATIVE_RUNTIME/'session.lock'),*options]))


def ensure_owner(interpolation=None,gripper_control=None):
    if matching_processes(ADAPTER) or matching_processes(ROOT/'tools/read_hardware_state.py'):
        raise RuntimeError('Legacy hardware reader/controller is running; not opening a second CAN owner.')
    owners=matching_processes(OWNER)
    if len(owners)>1:raise RuntimeError('Multiple motor owners found; no new process started.')
    if owners:
        state=owner_state()
        if state.get('side_schema')!=SIDE_SCHEMA:
            raise RuntimeError('Side rename pending: existing motor owner uses old names. Keep HOLD; supported torque-OFF migration required before restarting the complete graph.')
        if state.get('input_source')!='lerobot':
            raise RuntimeError('Existing owner bypasses LeRobot; torque-OFF migration required.')
        if not state.get('manual_enable'):
            raise RuntimeError('Existing owner permits automatic enable; refusing to attach input.')
        # A new LeRobot session must get new sockets, including after USB replug.
        # The session.lock already prevents two native sessions preparing at once.
        close_owner()
    if not PYTHON.is_file():raise RuntimeError(f'Missing runtime: {PYTHON}')
    # A cold owner only reads feedback. X cannot enable motors; Robot.connect
    # later uses the same explicit torque service as the manual command.
    previous=STATUS.stat().st_mtime_ns if STATUS.exists() else None
    proc=spawn(['bash','-c',owner_command(interpolation,gripper_control)],LOG,cwd=ROOT)
    PID.write_text(str(proc.pid)+'\n')
    def ready():
        if not STATUS.exists() or STATUS.stat().st_mtime_ns==previous:return False
        s=owner_state()
        if s.get('pid')!=proc.pid or s.get('controller_running') is not True:return False
        if s.get('fault'):raise RuntimeError('Hardware reader fault: '+s['fault'])
        return set(s.get('raw',{}))=={'left','right'}
    wait_ready(ready,'Motor feedback owner',proc,25)


def ensure_graph():
    c=container()
    if c and c['State']['Running']:return
    s=owner_state()
    if s['enabled']:
        raise RuntimeError('Rebuilding the RViz/JTC graph requires explicit torque OFF first. Existing motor HOLD stays alive.')
    if s['fault']:raise RuntimeError('Cannot seed graph from faulted hardware: '+s['fault'])
    if c:run('docker','start',NAME,stdout=subprocess.DEVNULL)
    else:
        auth=Path(os.environ.get('XAUTHORITY',f'/run/user/{os.getuid()}/gdm/Xauthority'))
        if not auth.is_file():raise RuntimeError('RViz requires a local desktop XAUTHORITY file')
        run('docker','run','-d','--init','--name',NAME,'--network','host','--ipc','host',
            '--user',f'{os.getuid()}:{os.getgid()}','--cap-drop=ALL','--security-opt=no-new-privileges',
            '--gpus','all','-e','NVIDIA_DRIVER_CAPABILITIES=graphics,display,utility',
            '-e',f'DISPLAY={os.environ.get("DISPLAY",":1")}','-e','XAUTHORITY=/tmp/rebot.xauth',
            '-e','HOME=/tmp/rebot-home','-e','ROS_DOMAIN_ID=73','-e','ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST',
            '-v',f'{auth}:/tmp/rebot.xauth:ro','-v','/tmp/.X11-unix:/tmp/.X11-unix:ro',
            '-v',f'{ROOT}:/workspace','-v',f'{RUNTIME}:/runtime-state',
            'ax4lab-manipulation:jazzy','bash','-c',
            'source /workspace/install/setup.bash && exec ros2 launch rebot_vr_mock mock.launch.py '
            'rviz:=true measured_display:=true measured_start_file:=/runtime-state/hardware-sink-status.json',
            stdout=subprocess.DEVNULL)
    def ready():
        current=container()
        if not current or not current['State']['Running']:
            raise RuntimeError('ROS graph exited; use rebot-vr logs. Motor owner remains untouched.')
        # LeRobot starts producing references only after core preparation.
        # ensure_adapter subsequently verifies live supervisor/JTC feedback.
        state=owner_state();age=state.get('reference_age_ms')
        return state.get('input_source')=='lerobot' or (age is not None and 0<=age<100)
    wait_ready(ready,'Placo/JTC graph',timeout=30)


def ensure_service():
    service=SERVICE/'RoboticsServiceProcess'
    pids=matching_processes(service)
    if len(pids)>1:raise RuntimeError('Multiple Quest SDK services found.')
    if pids:
        wait_ready(lambda:port_open(60061),'Quest SDK service');return
    if port_open(60061):raise RuntimeError('Port 60061 belongs to another process; not starting SDK service.')
    if not service.is_file():raise RuntimeError(f'Missing SDK service: {service}')
    env=os.environ.copy();env['LD_LIBRARY_PATH']=':'.join(map(str,[SERVICE,SERVICE/'lib',SERVICE/'SDK/arm64',XR_RUNTIME/'icu/usr/lib/aarch64-linux-gnu']))
    proc=spawn([str(service)],RUNTIME/'quest-service.log',cwd=SERVICE,env=env)
    wait_ready(lambda:port_open(60061),'Quest SDK service',proc)


def web_pids():
    # Scope process discovery to this container, including a server started by hand.
    if not (c:=container()) or not c['State']['Running']:return []
    script="""from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()
import json
found=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:a=p.joinpath('cmdline').read_bytes().split(b'\\0')
 except OSError:continue
 if b'/workspace/install/rebot_vr_mock/lib/rebot_vr_mock/webxr_bridge' in a:found.append(int(p.name))
print(json.dumps(found))"""
    result=run('docker','exec',NAME,'python3','-c',script,capture_output=True,timeout=5)
    return json.loads(result.stdout)


def ensure_web():
    pids=web_pids()
    if len(pids)>1:raise RuntimeError('Multiple ROS input servers found.')
    if pids:
        wait_ready(lambda:port_open(8766),'ROS input server');return
    if port_open(8766):raise RuntimeError('Port 8766 already occupied by a different server.')
    token=TOKEN.read_text().strip()
    if not token:raise RuntimeError('Quest token file is empty')
    env=os.environ.copy();env['REBOT_VR_TOKEN']=token
    proc=spawn(['docker','exec','-e','REBOT_VR_TOKEN',NAME,'bash','-c',
                'source /workspace/install/setup.bash && exec ros2 run rebot_vr_mock webxr_bridge '
                '--host 127.0.0.1 --port 8766'],WEB_LOG,env=env)
    wait_ready(lambda:port_open(8766),'ROS input server',proc)


def wait_web_backend():
    # A listening socket can precede DDS discovery. Wait for fresh supervisor
    # status before the SDK adapter performs its acknowledged HOLD handshake.
    script = r'''import asyncio,json,os,time
import websockets
async def check():
 async with websockets.connect('ws://127.0.0.1:8766') as ws:
  await ws.send(json.dumps({'type':'auth','token':os.environ['REBOT_VR_TOKEN']}))
  reply=json.loads(await asyncio.wait_for(ws.recv(),3))
  if not reply.get('ok'):raise RuntimeError('Input server already occupied or token mismatch')
  end=time.monotonic()+10
  while time.monotonic()<end:
   await ws.send(json.dumps({'type':'status'}))
   reply=json.loads(await asyncio.wait_for(ws.recv(),3));s=reply.get('status',{})
   ages=s.get('feedback_age_ms',{})
   if s.get('backend')=='mock' and 0<=time.monotonic()-s.get('_received',-1e9)<.5 and len(ages)==2 and all(v is not None and 0<=v<100 for v in ages.values()):return
   await asyncio.sleep(.1)
  raise RuntimeError('Fresh VR supervisor/feedback unavailable')
asyncio.run(check())
'''
    env=os.environ.copy();env['REBOT_VR_TOKEN']=TOKEN.read_text().strip()
    result=subprocess.run([str(XR_PYTHON),'-c',script],env=env,capture_output=True,text=True,timeout=15)
    if result.returncode:
        raise RuntimeError('ROS input backend not ready: '+result.stderr.strip().splitlines()[-1])


def ensure_adapter():
    pids=matching_processes(BRIDGE)
    if len(pids)>1:raise RuntimeError('Multiple Quest input adapters found.')
    if pids:return
    for p in (XR_PYTHON,SDK,TOKEN):
        if not p.is_file():raise RuntimeError(f'Missing Quest runtime: {p}')
    wait_web_backend()
    offset=BRIDGE_LOG.stat().st_size if BRIDGE_LOG.exists() else 0
    proc=spawn([str(XR_PYTHON),'-u',str(BRIDGE),'--sdk',str(SDK),
                '--token-file',str(TOKEN),'--url','ws://127.0.0.1:8766'],BRIDGE_LOG,cwd=ROOT)
    (XR_RUNTIME/'bridge.pid').write_text(str(proc.pid)+'\n')
    def ready():
        with BRIDGE_LOG.open() as log:
            log.seek(offset);return 'Authenticated mock bridge.' in log.read()
    wait_ready(ready,'Quest input adapter (authenticated HOLD)',proc,15)


def migrate_off_owner():
    owners=matching_processes(OWNER)
    if not owners:return
    state=owner_state()
    if state.get('side_schema')==SIDE_SCHEMA and state.get('input_source')=='lerobot':return
    if state['enabled']:
        raise RuntimeError('Existing motor owner needs replacement, but torque is ON. Keep supported HOLD; explicitly turn OFF before migration.')
    # An OFF owner is allowed to exit normally. Never signal an active hold owner.
    terminate(matching_processes(BRIDGE))
    terminate(matching_processes(BROKER))
    if (c:=container()) and c['State']['Running']:
        run('docker','stop','--time','15',NAME,stdout=subprocess.DEVNULL)
    terminate(owners)


def ensure_broker():
    import socket
    def ready():
        # Reboot can leave an old socket inode before the new broker binds.
        # A PID/file alone does not mean the client can connect yet.
        try:
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as probe:
                probe.settimeout(.25)
                probe.connect(str(NATIVE_RUNTIME/'broker.sock'))
            return True
        except OSError:return False
    pids=matching_processes(BROKER)
    if len(pids)>1:raise RuntimeError('Multiple LeRobot brokers found')
    if pids:
        wait_ready(ready,'LeRobot broker',timeout=10);return
    NATIVE_RUNTIME.mkdir(parents=True,exist_ok=True)
    command=('source /opt/ros/jazzy/setup.bash && '
             'export ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST && '
             'export PYTHONPATH='+shlex.quote(str(ROOT/'src/rebot_vr_mock'))+':"$PYTHONPATH" && exec '+
             shlex.join(['/usr/bin/python3','-u',str(BROKER),'--socket',str(NATIVE_RUNTIME/'broker.sock')]))
    proc=spawn(['bash','-c',command],NATIVE_RUNTIME/'broker.log',cwd=ROOT)
    wait_ready(ready,'LeRobot broker',proc,10)


def refresh_workspace():
    """Refresh installed ROS entry points/resources from this checkout each session."""
    print('Updating ROS install from current workspace...',flush=True)
    run('docker','run','--rm','--init','--network','none',
        '--user',f'{os.getuid()}:{os.getgid()}','--cap-drop=ALL',
        '--security-opt=no-new-privileges','-e','HOME=/tmp/rebot-home',
        '-v',f'{ROOT}:/workspace','-w','/workspace',
        'ax4lab-manipulation:jazzy','bash','-c',
        'source /opt/ros/jazzy/setup.bash && colcon build --symlink-install --packages-up-to rebot_vr_mock')


def prepare(interpolation=None,gripper_control=None):
    # Repair missing links, even when the real motor owner is already holding.
    migrate_off_owner()
    # The native session lock is held: rebuild dependencies once per session.
    # This also replaces services left by older versions after an update.
    close_stack(keep_toolkit=True)
    try:
        refresh_workspace()
        standalone('startup-reset','both')
        if gripper_control is not None:ensure_owner(interpolation,gripper_control)
        elif interpolation is None:ensure_owner()
        else:ensure_owner(interpolation)
        ensure_graph()
        ensure_service()
        ensure_web()
        ensure_adapter()
        ensure_broker()
    except BaseException:
        close_stack(keep_toolkit=True)
        raise
    print('Core connections ready. LeRobot will enable measured-pose HOLD after cameras are ready (default).')
    print('Quest: Send ON, release both grips, Y then X. Motion still requires grip input.')
    status()


def start():
    run(sys.executable,str(NATIVE),'start')


def status():
    owners=matching_processes(OWNER)
    print('Motor owner PIDs:',owners)
    c=container();print('RViz/Placo:',bool(c and c['State']['Running']))
    print('Quest SDK service PIDs:',matching_processes(SERVICE/'RoboticsServiceProcess'))
    print('ROS input server PIDs:',web_pids())
    print('Quest adapter PIDs:',matching_processes(BRIDGE))
    print('LeRobot broker PIDs:',matching_processes(BROKER))
    try:
        if not owners:raise RuntimeError('No motor-control process. Stored output is not a live torque measurement.')
        s=owner_state()
        print(json.dumps({k:s.get(k) for k in ('side_schema','adapter_serials','input_source','reference_topic','enabled','released_sides','off_unconfirmed','manual_enable','fault',
             'hold_requested','vr_mode','vr_allowed','tracking','reference_age_ms')},ensure_ascii=False,indent=2))
    except RuntimeError as exc:print(str(exc))
    print('These are process/controller states, not confirmation of live Quest tracking. Logs: rebot-vr logs')


def torque(state,arm):
    """Use the live session, or perform one acknowledged standalone transaction."""
    if state not in ('on','off') or arm not in ('left','right','both'):
        raise ValueError('Explicit on/off and left/right/both required')
    owners=matching_processes(OWNER)
    if not owners:
        return standalone('torque-'+state,arm)
    if len(owners)>1:raise RuntimeError('Multiple motor owners found')
    if arm!='both' and owner_state().get('side_schema')!=SIDE_SCHEMA:
        raise RuntimeError('Side rename pending: per-arm commands require the new motor owner; old names are ambiguous.')
    command=('source /opt/ros/jazzy/setup.bash && '
             'export ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST && '
             f"ros2 service call /hardware/torque/{arm} std_srvs/srv/SetBool "
             +shlex.quote('{data: '+('true' if state=='on' else 'false')+'}'))
    try:result=run('bash','-c',command,capture_output=True,timeout=10)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('No reply: torque state is UNKNOWN. Inspect output_status; do not assume cancellation.') from exc
    if 'success=True' not in result.stdout:
        raise RuntimeError('Torque request failed: '+result.stdout)
    print(result.stdout)

def reset_errors(arm):
    if arm not in ('left','right','both'):raise ValueError('Explicit arm required')
    owners=matching_processes(OWNER)
    if not owners:
        from rebot_vr_mock.teleop_reset import request_reset
        result=request_reset(arm)
        if result is not None:
            print(result)
            return
        return standalone('reset-errors',arm)
    if len(owners)>1:raise RuntimeError('Multiple motor owners found')
    state=owner_state()
    if arm!='both' and state.get('side_schema')!=SIDE_SCHEMA:
        raise RuntimeError('Side rename pending: per-arm commands require the new motor owner.')
    isolated=state.get('pid')==owners[0] and state.get('isolated_reset_side') in ('left','right')
    service='/planning/recovery/hold' if isolated else '/hardware/reset_errors'
    command=('source /opt/ros/jazzy/setup.bash && '
             'export ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST && '
             f"ros2 service call {service}/{arm} std_srvs/srv/Trigger '{{}}'")
    try:result=run('bash','-c',command,capture_output=True,timeout=10)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('No reply: reset result UNKNOWN; inspect status. Request may still finish.') from exc
    if 'success=True' not in result.stdout:raise RuntimeError('Reset failed: '+result.stdout)
    print(result.stdout)


def standalone(command,arm):
    if matching_processes(ADAPTER) or matching_processes(ROOT/'tools/read_hardware_state.py'):
        raise RuntimeError('Another hardware controller/reader is running; not opening duplicate CAN handles')
    command_line=('source /opt/ros/jazzy/setup.bash && '
        'export ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST && '
        'export PYTHONPATH='+shlex.quote(str(ROOT/'src/rebot_vr_mock'))+':"$PYTHONPATH" && exec '+
        shlex.join([str(PYTHON),'-u',str(OWNER),'--drive','--manual-enable',
                    '--status-file',str(STATUS),'--command',command,'--arm',arm]))
    # Foreground child, no spawn/PID file/service. The CAN lock covers its entire
    # lifetime; finally closes the transport even when acknowledgement fails.
    try:run('bash','-c',command_line,timeout=12)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('Manual command timed out; motor result UNKNOWN. No automatic retry or torque OFF.') from exc

def main():
    # Media commands never enter the motor lifecycle or acquire its lock.
    if len(sys.argv)>1 and sys.argv[1] in ('media','record'):
        run(sys.executable,str(ROOT/'tools/media.py'),*sys.argv[1:]);return
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['start','stop','restart','restart-control','status','logs','torque','reset-errors','_prepare-lerobot','_close-lerobot'])
    p.add_argument('torque_state',nargs='?',choices=['on','off']);p.add_argument('--arm',choices=['left','right','both'])
    p.add_argument('--command-interpolation',choices=('none','linear','quadratic'),default='none')
    p.add_argument('--command-interpolation-duration-s',type=float,default=1/30)
    GripperControlConfig.add_arguments(p)
    a=p.parse_args()
    gripper_control=GripperControlConfig.from_args(a)
    if gripper_control!=GripperControlConfig() and a.action!='_prepare-lerobot':
        p.error('Use --robot.gripper_damping / torque limits in the LeRobot command')
    interpolation=InterpolationConfig(a.command_interpolation,a.command_interpolation_duration_s)
    if interpolation.mode!='none' and a.action!='_prepare-lerobot':
        p.error('Use --robot.command_interpolation in the LeRobot command')
    if a.action=='torque':
        if not a.torque_state or not a.arm:p.error('torque requires on/off and --arm left/right/both')
        with control_lock():torque(a.torque_state,a.arm)
        return
    if a.action=='reset-errors':
        if not a.arm or a.torque_state:p.error('reset-errors requires --arm left/right/both')
        with control_lock():reset_errors(a.arm)
        return
    if a.torque_state or a.arm:p.error('Arm options require torque or reset-errors')
    # Read-only diagnostics remain available during setup and teardown.
    if a.action in ('status','logs'):
        if a.action=='status':status();run(sys.executable,str(NATIVE),'status')
        if a.action=='logs':
            run(sys.executable,str(NATIVE),'logs')
            for path in (LOG,WEB_LOG,BRIDGE_LOG,RUNTIME/'quest-service.log',NATIVE_RUNTIME/'broker.log'):
                print(f'--- {path.name} ---')
                if path.exists():print('\n'.join(path.read_text(errors='replace').splitlines()[-15:]))
            if container():run('docker','logs','--tail','20',NAME)
        return
    RUNTIME.mkdir(parents=True,exist_ok=True)
    # The child LeRobot process calls _prepare-lerobot; do not hold this lock
    # while waiting for the child to become ready.
    if a.action in ('start','restart','restart-control'):
        if a.action!='start':stop()
        start();return
    if a.action=='stop':stop();return
    with (RUNTIME/'physical.lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if a.action=='_close-lerobot':close_stack(keep_toolkit=True)
        if a.action=='_prepare-lerobot':
            prepare(None if interpolation.mode=='none' else interpolation,
                    None if gripper_control==GripperControlConfig() else gripper_control)
if __name__=='__main__':
    try:main()
    except (RuntimeError,OSError,subprocess.SubprocessError) as exc:
        raise SystemExit(f'rebot-vr: {exc}')
