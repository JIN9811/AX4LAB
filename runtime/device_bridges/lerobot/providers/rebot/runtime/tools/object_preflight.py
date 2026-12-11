#!/usr/bin/env python3
"""Read-only dependencies, motor status and ROS graph checks. No motion clients."""
import argparse,importlib.util,json,os,shlex,subprocess,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.object_preflight import workspace_work,hardware_readiness,available_camera_sides

def ros_env(work):
    ros=work/'grasp-search-ros/root/opt/ros/jazzy'
    return {**os.environ,'ROS_DOMAIN_ID':'73','ROS_AUTOMATIC_DISCOVERY_RANGE':'LOCALHOST','OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1','PYTHONPATH':str(ros/'lib/python3.12/site-packages')+':'+str(ROOT/'src/rebot_vr_mock')+':'+os.environ.get('PYTHONPATH',''),'LD_LIBRARY_PATH':str(ros/'lib')+':'+os.environ.get('LD_LIBRARY_PATH','')}

def graph_probe():
    if os.environ.get('ROS_DOMAIN_ID')!='73':raise RuntimeError('Expected physical graph domain 73')
    import rclpy
    rclpy.init();node=rclpy.create_node('object_scan_readiness')
    try:
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:rclpy.spin_once(node,timeout_sec=.1)
        services=dict(node.get_service_names_and_types());topics=dict(node.get_topic_names_and_types())
        return {'planner':'/plan_kinematic_path' in services,
                'move_group_action':'/move_action/_action/send_goal' in services,
                'moveit_execution':'/execute_trajectory/_action/send_goal' in services,
                'scale_scene':'/scale/status' in topics and node.count_subscribers('/scale/detection')>0,
                'scan_reservation_proxy':node.count_subscribers('/planning/scan_lease/request')>0,
                'left_action':'/physical_left_arm_controller/follow_joint_trajectory/_action/send_goal' in services,
                'right_action':'/physical_right_arm_controller/follow_joint_trajectory/_action/send_goal' in services}
    finally:
        node.destroy_node()
        if rclpy.ok():rclpy.shutdown()

def main():
    p=argparse.ArgumentParser();p.add_argument('--software-only',action='store_true');p.add_argument('--graph-probe',action='store_true');a=p.parse_args()
    if a.graph_probe:print(json.dumps(graph_probe()));return
    work=workspace_work(ROOT);env=ros_env(work);checks={};details={}
    for filename in ['tools/object_scan_worker.py','tools/scan_motion.py','tools/grasp_capture.py','tools/scale_detect.py','tools/object_reconstruct.py','tools/planning_execution.py','tools/planning_gripper_execution.py','config/scale-scene.json','assets/cas_mwii_plus_300/preview_mesh.npz']:
        checks[filename]=(ROOT/filename).is_file()
    scripts={
        'worker_import':['/usr/bin/python3','-c',"import importlib.util; p="+repr(str(ROOT/'tools/object_scan_worker.py'))+"; s=importlib.util.spec_from_file_location('worker_check',p); m=importlib.util.module_from_spec(s); s.loader.exec_module(m)"],
        'camera_fusion_import':[str(work/'graspnet-spike/venv/bin/python'),'-c','import numpy, scipy, cv2, pyrealsense2, open3d, PIL; print(open3d.__version__)'],
    }
    for name,args in scripts.items():
        try:
            result=subprocess.run(['bash','-c','source /opt/ros/jazzy/setup.bash\nexec '+shlex.join(args)],env=env,capture_output=True,text=True,timeout=20)
            checks[name]=result.returncode==0;details[name]=(result.stdout+result.stderr).strip()[-2000:]
        except (OSError,subprocess.TimeoutExpired) as e:checks[name]=False;details[name]=str(e)
    report={'software_ready':all(checks.values()),'software_checks':checks,'details':details,'work_directory':str(work),'physical_scan_validated':False,'camera_calibrated':False}
    if not a.software_only:
        try:report['hardware']=hardware_readiness(json.loads((work/'rs-observer/hardware-sink-status.json').read_text()))
        except (OSError,ValueError) as e:report['hardware']={'ready':False,'error':str(e)}
        try:
            r=subprocess.run(['bash','-c','source /opt/ros/jazzy/setup.bash\nexec '+shlex.join(['/usr/bin/python3',str(__file__),'--graph-probe'])],env=env,capture_output=True,text=True,timeout=10)
            report['ros_graph']=json.loads(r.stdout) if r.returncode==0 else {'error':r.stderr[-1500:]}
        except (OSError,ValueError,subprocess.TimeoutExpired) as e:report['ros_graph']={'error':str(e)}
        report['connected_wrist_cameras']=sorted(available_camera_sides())
        report['unresolved_scan']=(ROOT/'.runtime/object-scan-blocked.json').exists()
        report['ready_for_scan']=report['software_ready'] and report['hardware']['ready'] and all(report['ros_graph'].get(k,False) is True for k in ['planner','move_group_action','moveit_execution','scale_scene','scan_reservation_proxy','left_action','right_action']) and not report['unresolved_scan'] and bool(report['connected_wrist_cameras'])
    print(json.dumps(report,indent=2,ensure_ascii=False))
    if not report.get('ready_for_scan',report['software_ready']):sys.exit(1)
if __name__=='__main__':main()
