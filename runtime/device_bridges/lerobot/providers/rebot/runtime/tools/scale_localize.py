#!/usr/bin/env python3
"""Three read-only D405 captures -> geometry detection -> existing scale scene.
Run in host ROS Python. No CAN open, robot motion, HOLD or torque calls.
"""
import json,sys,subprocess,time,os,uuid
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()

ROOT=Path(__file__).resolve().parents[1];WORK=_rebot_paths.work_root;PYTHON=WORK/'graspnet-spike/venv/bin/python';STATUS=_rebot_paths.state_root/'hardware-sink-status.json'

def idle():
    s=json.loads(STATUS.read_text())
    if not 0<=time.time()-s['timestamp']<1 or s.get('feedback_errors') or s.get('fault') or any(s.get('tracking',{}).values()):raise RuntimeError('Fresh healthy idle feedback required; no motor state changed')

def main():
    import rclpy
    from std_msgs.msg import String
    from rclpy.qos import QoSProfile,DurabilityPolicy
    rclpy.init();n=rclpy.create_node('locate_cas_scale');seen=[]
    sub=n.create_subscription(String,'/scale/status',lambda m:seen.append(json.loads(m.data)),QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL))
    pub=n.create_publisher(String,'/scale/detection',10)
    try:
        end=time.monotonic()+4
        while pub.get_subscription_count()==0 and time.monotonic()<end:rclpy.spin_once(n,timeout_sec=.1)
        if not pub.get_subscription_count():raise RuntimeError('Scale scene node unavailable; start existing MoveIt first')
        idle();folder=ROOT/'.runtime/scale-localization'/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6]);folder.mkdir(parents=True)
        env={**os.environ,'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1','MKL_NUM_THREADS':'1'}
        for i in range(3):
            idle();capture=folder/f'view-{i}'
            subprocess.run([str(PYTHON),str(ROOT/'tools/grasp_capture.py'),'--side','left','--status-file',str(STATUS),'--output',str(capture)],check=True,timeout=25,env=env)
            subprocess.run([str(PYTHON),str(ROOT/'tools/scale_detect.py'),'--capture',str(capture)],check=True,timeout=15,env=env,stdout=subprocess.DEVNULL)
        script="import sys,json;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from rebot_vr_mock.scale_detection import consistent_detections;p=Path(sys.argv[2]);r=consistent_detections([json.loads((p/f'view-{i}/scale-detection.json').read_text()) for i in range(3)]);(p/'result.json').write_text(json.dumps(r,indent=2))"
        subprocess.run([str(PYTHON),'-c',script,str(ROOT/'src/rebot_vr_mock'),str(folder)],check=True,timeout=10,env=env)
        result=json.loads((folder/'result.json').read_text());idle()
        if time.time()-result['capture_time']>30:raise RuntimeError('Detection expired; scene unchanged')
        result['request_id']=folder.name;pub.publish(String(data=json.dumps(result)))
        end=time.monotonic()+6
        while time.monotonic()<end:
            rclpy.spin_once(n,timeout_sec=.1)
            if any(m.get('detection_request_id')==folder.name for m in seen):
                print('Scale scene updated from three captures; placement still uncalibrated. Evidence: '+str(folder));return
        raise RuntimeError('No scene update acknowledgment; inspect /scale/status')
    finally:n.destroy_node();rclpy.shutdown()
if __name__=='__main__':
    try:main()
    except Exception as e:print('Scale localization failed: '+str(e),file=sys.stderr);sys.exit(1)
