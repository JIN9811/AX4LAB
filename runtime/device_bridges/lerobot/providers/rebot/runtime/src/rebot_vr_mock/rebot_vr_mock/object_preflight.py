"""Read-only readiness checks; never opens CAN or a camera pipeline."""
import json,os,subprocess,time
from pathlib import Path

def workspace_work(root,environ=None):
    environ=os.environ if environ is None else environ
    if environ.get('REBOT_WORK_DIR'):return Path(environ['REBOT_WORK_DIR']).resolve()
    if environ.get('REBOT_WORK_ROOT'):return Path(environ['REBOT_WORK_ROOT']).resolve()
    if environ is os.environ:
        from rebot_paths import resolve_paths
        return resolve_paths().work_root
    for parent in [Path(root).resolve(),*Path(root).resolve().parents]:
        if (parent/'work/rs-observer').is_dir():return parent/'work'
    raise RuntimeError('Set REBOT_WORK_DIR to the installed work directory')

def hardware_readiness(state,now=None):
    now=time.time() if now is None else now
    checks={
        'fresh_feedback':0<=now-state.get('timestamp',0)<1,
        'enabled':bool(state.get('enabled')),
        'gravity_ready':bool(state.get('gravity_ready')),
        'planning_support':bool(state.get('planning_support')),
        'fault_clear':not state.get('fault') and not state.get('feedback_errors'),
        'idle':not state.get('hold_requested') and not any(state.get('tracking',{}).values()),
        'side_mapping':state.get('side_schema')=='operator_left_right_v2' and set(state.get('raw',{}))=={'left','right'},
    }
    return {'ready':all(checks.values()),'checks':checks,'fault':state.get('fault'),'hold_requested':state.get('hold_requested'),'controller_pid':state.get('pid')}

def available_camera_sides(camera_python=None):
    """Enumerate SDK serials, matching pipeline.enable_device(); no streams opened.

    A D405 USB descriptor serial can differ from its RealSense serial_number.
    Use the existing camera environment because the ROS interpreter lacks the SDK.
    """
    from .grasp_geometry import CAMERA_SERIALS
    if camera_python is None:
        camera_python=workspace_work(Path(__file__).resolve().parents[3])/'graspnet-spike/venv/bin/python'
    query="import json,pyrealsense2 as rs; c=rs.context(); print(json.dumps([d.get_info(rs.camera_info.serial_number) for d in c.query_devices()]))"
    result=subprocess.run([str(camera_python),'-c',query],capture_output=True,text=True,timeout=10)
    if result.returncode:
        raise RuntimeError('RealSense discovery failed: '+result.stderr.strip()[-1000:])
    serials=set(json.loads(result.stdout))
    return {side for side,serial in CAMERA_SERIALS.items() if serial in serials}
