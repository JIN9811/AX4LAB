#!/usr/bin/env python3
"""Structured localization worker. Existing MoveIt owner only; no torque/reset calls."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import math
import os
import uuid
from pathlib import Path
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'src/rebot_vr_mock')]
import numpy as np
from scipy.spatial.transform import Rotation
from rebot_vr_mock.object_localization import validate_request, run_localization
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.hardware_observation import positions_to_joints
from rebot_vr_mock.model import build_model
from rebot_vr_mock.object_preflight import workspace_work,available_camera_sides
from rebot_vr_mock.object_map import ObjectMap
import rclpy
from rclpy.action import ActionClient
from rclpy.qos import QoSProfile, DurabilityPolicy
from moveit_msgs.msg import MotionPlanRequest, Constraints, PositionConstraint, OrientationConstraint
from moveit_msgs.srv import GetMotionPlan
from moveit_msgs.action import MoveGroup, ExecuteTrajectory
import scan_motion
from rebot_vr_mock.grasp_search import observation_candidates_at
from sensor_msgs.msg import JointState
from geometry_msgs.msg import Pose
from shape_msgs.msg import SolidPrimitive
from std_msgs.msg import String

class ArmBusyError(RuntimeError):
    """Fresh healthy feedback still reports the previous tracking phase."""

class Scanner:
    def __init__(self, root, output, cancel):
        self.root, self.output, self.cancel = root, output, cancel
        self.map_folder=root/'.runtime/object-map'
        self.work = workspace_work(root)
        self.status = self.work / 'rs-observer/hardware-sink-status.json'
        self.python = self.work / 'graspnet-spike/venv/bin/python'
        self.node = rclpy.create_node('object_pose_scan')
        self.goal = None
        self.captured = []
        self.seed_available = False
        self.registration_model=root/'assets/cas_mwii_plus_300/registration-reference.npz'
        self.scene_update_dispatched=False
        self.scene_update_confirmed=False
        self.stopping = False
        self.scene_status = None
        self.object_pose = None
        self.plan_client = self.node.create_client(GetMotionPlan, '/plan_kinematic_path')
        self.move = ActionClient(self.node,ExecuteTrajectory,'/execute_trajectory')
        self.move_plan = ActionClient(self.node,MoveGroup,'/move_action')
        self.stop_event=self
        self.moving=False
        self.held=None;self.held_time=0.
        self.node.create_subscription(JointState,'/hardware/accepted_targets',self.retained,10)
        self.lease_owned=False;self.lease_reply={};self.lease_token=uuid.uuid4().hex
        self.lease_pub=self.node.create_publisher(String,'/planning/scan_lease/request',10)
        self.node.create_subscription(String,'/planning/scan_lease/status',self.lease_status,10)
        self.node.create_timer(.5,self.renew_lease)
        self.pub = self.node.create_publisher(String, '/scale/detection', 10)
        self.sub = self.node.create_subscription(String, '/scale/status', self.scene,
                    QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        urdf, _ = build_model(root / 'src/rebot_vr_mock/vendor')
        self.model = ET.fromstring(urdf)
        fixed = fk(self.model, {})
        self.extrinsics = {s: np.linalg.inv(fixed[s+'_tcp']) @ fixed[s+'_camera_color_optical_frame'] for s in ('left','right')}
        self.event('started', camera_calibrated=False)

    def retained(self,msg):
        stamp=msg.header.stamp.sec+msg.header.stamp.nanosec/1e9
        if len(msg.name)!=len(msg.position) or len(set(msg.name))!=len(msg.name):return
        self.held=dict(zip(msg.name,msg.position));self.held_time=stamp

    def planning_state(self):
        measured=self.state()
        end=time.monotonic()+2
        while self.held is None and time.monotonic()<end:rclpy.spin_once(self.node,timeout_sec=.05)
        if self.held is None or not 0<=time.time()-self.held_time<.5:raise RuntimeError('Retained command unavailable/stale')
        arms={f'{side}_joint{i}' for side in ('left','right') for i in range(1,7)}
        if not arms<=set(self.held) or not all(math.isfinite(self.held[k]) for k in arms):raise RuntimeError('Incomplete retained arm command')
        # accepted_targets exposes a raw gripper_motor, while the URDF uses
        # two finger joints. Keep measured finger geometry for collision checks.
        return dict(measured,**{k:self.held[k] for k in arms})

    def lease_status(self,msg):
        reply=json.loads(msg.data)
        if reply.get('token')==self.lease_token:self.lease_reply=reply

    def renew_lease(self):
        if self.lease_owned:
            self.lease_pub.publish(String(data=json.dumps({'op':'renew','token':self.lease_token,'request_id':'heartbeat'})))

    def lease_request(self,op):
        request_id=uuid.uuid4().hex;deadline=time.monotonic()+4
        while self.lease_pub.get_subscription_count()==0 and time.monotonic()<deadline:rclpy.spin_once(self.node,timeout_sec=.05)
        if not self.lease_pub.get_subscription_count():raise RuntimeError('Updated planning scan reservation endpoint unavailable')
        self.lease_pub.publish(String(data=json.dumps({'op':op,'token':self.lease_token,'request_id':request_id})))
        while time.monotonic()<deadline:
            rclpy.spin_once(self.node,timeout_sec=.05)
            if self.lease_reply.get('request_id')==request_id:
                if not self.lease_reply['accepted']:raise RuntimeError('Scan reservation rejected: '+json.dumps(self.lease_reply))
                self.lease_owned=op!='release'
                return
        self.block('reservation_outcome_unconfirmed',op)
        raise RuntimeError('Scan reservation acknowledgment missing')

    def plan_observation(self,candidate):
        if not self.move_plan.wait_for_server(timeout_sec=1.):raise RuntimeError('MoveGroup unavailable')
        goal=scan_motion.move_goal(self.request(candidate),plan_only=True)
        handle=self.wait(self.move_plan.send_goal_async(goal),10,cancellable=False)
        if not handle.accepted:raise RuntimeError('MoveGroup rejected observation plan')
        try:
            result=self.wait(handle.get_result_async(),15)
            if result.status!=4 or result.result.error_code.val!=1:raise RuntimeError('Fresh observation plan failed')
            return result.result.planned_trajectory
        except BaseException:
            self.wait(handle.cancel_goal_async(),5,cancellable=False)
            raise

    def prepare_observation_goal(self,target,side):
        trajectory=self.plan_observation({'side':side,'target':target.tolist()})
        trajectory.joint_trajectory.header.frame_id='object-scan:'+self.lease_token
        goal=ExecuteTrajectory.Goal();goal.trajectory=trajectory
        goal.controller_names=['physical_'+side+'_arm_controller']
        return goal

    def is_set(self):return self.cancelled()
    def motion_poll(self,seconds):rclpy.spin_once(self.node,timeout_sec=seconds)
    def await_future(self,future,timeout,ignore_stop=False):return self.wait(future,timeout,cancellable=not ignore_stop)
    def log(self,event,**fields):self.event(event,**fields)
    def confirm_stopped(self,other):return scan_motion.confirm_stopped(self,other)

    def recover_late_acceptance(self,pending):
        try:
            self.goal=self.wait(pending,30,cancellable=False)
            if self.goal.accepted:
                self.wait(self.goal.cancel_goal_async(),5,cancellable=False)
                self.wait(self.goal.get_result_async(),15,cancellable=False)
            self.goal=None;self.moving=False
        except BaseException as error:
            self.block('goal_acceptance_or_cancel_unconfirmed',str(error))

    def scene(self, msg):
        self.scene_status = json.loads(msg.data)

    def event(self, phase, **data):
        with (self.output/'events.jsonl').open('a') as f:
            f.write(json.dumps(dict(time=time.time(), phase=phase, **data))+'\n')

    def cancelled(self):
        lease=self.output/'lease'
        return self.stopping or self.cancel.exists() or (lease.exists() and time.time()-lease.stat().st_mtime>5)

    def state(self, idle=True):
        status,joints=self.motion_state()
        if idle and any(status.get("tracking",{}).values()):raise ArmBusyError("Physical owner still tracking")
        return joints

    def motion_state(self):
        s = json.loads(self.status.read_text())
        if not 0 <= time.time()-s['timestamp'] < 1 or s.get('feedback_errors') or s.get('fault'):
            raise RuntimeError('Measured feedback stale or faulted')
        if s.get('side_schema') != 'operator_left_right_v2' or set(s.get('raw', {})) != {'left','right'}:
            raise RuntimeError('Unknown side mapping')
        if not s.get('planning_support'):raise RuntimeError('Planning support mode required; VR/direct modes cannot be scanned')
        if not s.get('enabled') or s.get('hold_requested') or not s.get('gravity_ready'):
            raise RuntimeError('Physical planning owner not ready')
        joints = {}
        for side, raw in s['raw'].items():
            names, values = positions_to_joints(side, raw)
            joints.update(zip(names, values))
        return s,joints

    def check(self):
        if self.cancelled(): raise RuntimeError('Cancelled')
        if (self.root/'.runtime/object-scan-blocked.json').exists():raise RuntimeError('Earlier motion/scene outcome unresolved; reconcile before another scan')
        self.state()
        state = self.root/'.runtime/grasp-search/status.json'
        if state.exists():
            data = json.loads(state.read_text())
            if data.get('busy'):
                raise RuntimeError('Grasp search busy; exclusive planning access required')

    def wait(self, future, timeout, cancellable=True):
        end = time.monotonic()+timeout
        while not future.done():
            if cancellable and self.cancelled(): raise RuntimeError('Cancelled')
            if time.monotonic()>end: raise TimeoutError('ROS operation timed out')
            rclpy.spin_once(self.node, timeout_sec=.05)
        return future.result()

    def available_sides(self):
        # SDK enumeration can take seconds; keep retained feedback and scan
        # reservation heartbeats serviced while the bounded probe runs.
        with ThreadPoolExecutor(max_workers=1) as executor:
            return self.wait(executor.submit(available_camera_sides),12,cancellable=False)

    def candidates(self):
        end = time.monotonic()+5
        while self.scene_status is None and time.monotonic()<end:
            rclpy.spin_once(self.node, timeout_sec=.1)
        if self.scene_status is None: raise RuntimeError('Existing scale scene unavailable')
        prior = np.array(self.scene_status['world_scale'])
        self.object_pose=prior.copy()
        available=self.available_sides()
        self.event('camera_availability',available_sides=sorted(available))
        if not available:raise RuntimeError('No registered wrist camera connected')
        # Try the nearer installed base first; this is an ordering hint, not IK.
        # The other arm remains the fallback if planning or perception fails.
        fixed=fk(self.model,{})
        sides=sorted(available,key=lambda side:(float(np.linalg.norm(prior[:3,3]-fixed[side+'_base_link'][:3,3])),side))
        return [{'side':side,'view':view} for view in range(5) for side in sides]

    def observation_options(self,candidate):
        center=self.object_pose[:3,3]+[0,0,.035]
        for attempt,camera in enumerate(observation_candidates_at(center,candidate['view'])):
            target=camera @ np.linalg.inv(self.extrinsics[candidate['side']])
            yield dict(candidate,attempt=attempt,camera=camera.tolist(),target=target.tolist())

    def request(self, candidate):
        return scan_motion.request(np.array(candidate['target']),candidate['side'],self.planning_state())

    def plan(self, candidate):
        # Keep the specimen search's first feasible height/roll for this view.
        if not self.plan_client.wait_for_service(timeout_sec=1.):raise RuntimeError('MoveIt planning unavailable')
        for option in self.observation_options(candidate):
            self.check()
            response=self.wait(self.plan_client.call_async(GetMotionPlan.Request(motion_plan_request=self.request(option))),12).motion_plan_response
            points=response.trajectory.joint_trajectory.points
            self.event('plan_candidate',side=option['side'],view=option['view'],attempt=option['attempt'],code=response.error_code.val)
            if response.error_code.val!=1 or not points:continue
            candidate.update(option)
            path=np.array([p.positions for p in points])
            travel=float(np.abs(np.diff(path,axis=0)).sum())
            return {'candidate':candidate,'cost':travel,'joint_travel_rad':travel,'points':len(points)}
        self.event('plan_rejected',side=candidate['side'],view=candidate['view'])
        return None

    def execute(self, plan):
        self.check();candidate=plan['candidate']
        if candidate['side'] not in self.available_sides():raise RuntimeError('Selected wrist camera disconnected before motion')
        other='right' if candidate['side']=='left' else 'left'
        initial=self.state();unchanged={k:v for k,v in initial.items() if k.startswith(other+'_')}
        try:
            scan_motion.execute(self,np.array(candidate['target']),unchanged,candidate['side'])
            self.wait_settled(unchanged)
        except BaseException:
            if self.goal is not None and self.goal.accepted:
                try:
                    self.wait(self.goal.cancel_goal_async(),5,cancellable=False)
                    self.wait(self.goal.get_result_async(),15,cancellable=False)
                except BaseException as error:self.block('cancel_terminal_unconfirmed',str(error))
            raise
        finally:self.goal=None

    def wait_settled(self,unchanged=None):
        return scan_motion.wait_settled(self.motion_state,self.cancelled,self.motion_poll,unchanged)

    def block(self,reason,detail):
        self.uncertain_reason=reason
        (self.root/'.runtime/object-scan-blocked.json').write_text(json.dumps({'time':time.time(),'job_id':self.output.name,'reason':reason,'detail':detail},indent=2))

    def child(self,args,timeout):
        env={**os.environ,'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1'}
        with (self.output/'capture.log').open('a') as log:
            process=subprocess.Popen(args,env=env,stdout=log,stderr=subprocess.STDOUT)
            deadline=time.monotonic()+timeout
            try:
                while process.poll() is None:
                    if self.cancelled():raise RuntimeError('Cancelled')
                    if time.monotonic()>deadline:raise TimeoutError('Camera process timeout')
                    rclpy.spin_once(self.node,timeout_sec=.05)
                if process.returncode:raise RuntimeError('Capture/detector process failed; inspect capture.log')
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:process.wait(5)
                    except subprocess.TimeoutExpired:process.kill();process.wait()

    def add_captures(self,captures):
        self.captured.extend(str(p) for p in captures)
        # Like specimen add_capture(): retain measured geometry even when the
        # individual view cannot identify the object. Pose acceptance is later.
        manifest=self.output/'fusion-captures.json'
        manifest.write_text(json.dumps({'captures':self.captured}))
        self.child([str(self.python),str(self.root/'tools/object_reconstruct.py'),
                    '--method','measured','--manifest',str(manifest),
                    '--output',str(self.output/'world-cloud.npz')],30)
        self.event('fused',captures=len(self.captured),cloud=str(self.output/'world-cloud.npz'))

    def observe(self,candidate):
        directory=self.output/f"capture-{len(list(self.output.glob('capture-*'))):02d}-{candidate['side']}"
        directory.mkdir()
        detections=[]
        for i in range(3):
            self.check();capture=directory/str(i)
            self.child(scan_motion.capture_command(self.root,self.python,candidate['side'],self.status,capture),30)
        self.add_captures([directory/str(i) for i in range(3)])
        for i in range(3):
            capture=directory/str(i)
            self.child([str(self.python),str(self.root/'tools/scale_detect.py'),'--capture',str(capture)],20)
            detection=json.loads((capture/'scale-detection.json').read_text())
            if detection.get('detected'):detections.append(detection)
        result=dict(evidence=str(directory),side=candidate['side'],view=candidate['view'],detections=detections)
        self.event('observed',side=candidate['side'],view=candidate['view'],evidence=str(directory))
        # Only bootstrap needs a detector hit. Later viewpoints may see only
        # untextured/back surfaces; their measured geometry still feeds ICP.
        self.seed_available = self.seed_available or bool(detections)
        return result if self.seed_available else None

    def commit(self,observations):
        from rebot_vr_mock.scale_registration import validate_registration
        registration=self.output/'cloud-registration.json'
        try:
            self.child([str(self.python),str(self.root/'tools/object_register.py'),
                        '--manifest',str(self.output/'fusion-captures.json'),
                        '--cloud',str(self.output/'world-cloud.npz'),'--mesh',str(self.registration_model),
                        '--output',str(registration)],30)
        except RuntimeError:
            if registration.exists():raise RuntimeError(json.loads(registration.read_text()).get('error','Cloud registration failed'))
            raise
        result=json.loads(registration.read_text());validate_registration(result)
        self.event('registered',registration=result['registration'])
        captures=[Path(p) for p in self.captured]
        manifest=self.output/'reconstruction.json'
        manifest.write_text(json.dumps({'captures':[str(p) for p in captures],'world_object':result['world_scale']}))
        self.child([str(self.python),str(self.root/'tools/object_reconstruct.py'),'--manifest',str(manifest),'--output',str(self.output/'fused-object.npz')],30)
        with np.load(self.output/'fused-object.npz') as data:
            cloud=data['points'].copy();colors=data['colors'].copy()
        if not 0<=time.time()-result['capture_time']<=30:raise RuntimeError('Final observation expired')
        self.check()
        if not self.pub.get_subscription_count():raise RuntimeError('Scale scene subscriber unavailable')
        result=dict(result,request_id=self.output.name)
        self.scene_update_dispatched=True
        (self.output/'pending-scene.json').write_text(json.dumps(result,indent=2))
        self.pub.publish(String(data=json.dumps(result)))
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            rclpy.spin_once(self.node,timeout_sec=.1)
            if self.scene_status and self.scene_status.get('detection_request_id')==self.output.name and np.allclose(self.scene_status.get('world_scale'),result['world_scale'],atol=1e-6):
                self.scene_update_confirmed=True
                map_path=ObjectMap(self.map_folder).replace('scale_01',result['world_scale'],cloud,colors,result['capture_time'],self.output.name)
                return {'status':'succeeded','updated':True,'object_id':'scale_01','internal_map':map_path,
                        'world_object':self.scene_status['world_scale'],'observed_at':result['capture_time'],
                        'placement_calibrated':False,'views':len(observations),
                        'pose_method':result['method'],'registration':result['registration'],
                        'evidence':[r['evidence'] for r in observations],
                        'display':'registered_objects_only'}
        self.block('scene_update_unconfirmed','Inspect /scale/status request ID and pending-scene.json')
        raise RuntimeError('Scene acknowledgment missing; update status uncertain, inspect /scale/status')


def failure_result(scanner,error):
    reason=getattr(scanner,'uncertain_reason',None)
    scene_unknown=scanner.scene_update_dispatched and not scanner.scene_update_confirmed
    motion_unknown=reason in ('goal_acceptance_or_cancel_unconfirmed','cancel_terminal_unconfirmed')
    status='outcome_uncertain' if reason and not scene_unknown else ('update_uncertain' if scene_unknown else ('cancelled' if scanner.cancelled() else 'failed'))
    return {'status':status,'updated':True if scanner.scene_update_confirmed else (None if scene_unknown else False),
            'motion_outcome_uncertain':motion_unknown,'interlock_reason':reason,'error':str(error)}

def main():
    p=argparse.ArgumentParser();p.add_argument('--request',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    request=validate_request(json.loads(a.request.read_text()));a.output.mkdir(parents=True,exist_ok=True)
    if os.environ.get('ROS_DOMAIN_ID')!='73':raise RuntimeError('Expected physical planning ROS_DOMAIN_ID=73')
    (ROOT/'.runtime').mkdir(exist_ok=True)
    lock=(ROOT/'.runtime/object-scan.lock').open('w')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    rclpy.init();scanner=Scanner(ROOT,a.output,a.output/'cancel')
    for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,lambda *_:setattr(scanner,'stopping',True))
    try:
        if request['mode']=='execute':scanner.lease_request('claim')
        result=run_localization(scanner,request)
    except Exception as e:
        if scanner.scene_update_dispatched and not scanner.scene_update_confirmed:scanner.block('scene_update_unconfirmed',str(e))
        result=failure_result(scanner,e)
    finally:
        if scanner.lease_owned and not (ROOT/'.runtime/object-scan-blocked.json').exists():
            try:scanner.lease_request('release')
            except Exception as e:
                scanner.block('lease_release_unconfirmed',str(e));result=failure_result(scanner,e)
        result['reservation_released']=not scanner.lease_owned
        (a.output/'result.json').write_text(json.dumps(result,indent=2))
        scanner.node.destroy_node()
        if rclpy.ok():rclpy.shutdown()
        lock.close()
    if result['status'] not in ('succeeded','planned','unreachable'):sys.exit(1)

if __name__=='__main__':main()
