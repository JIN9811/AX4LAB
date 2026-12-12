"""ROS message imports only. Fake clients; no rclpy.init or robot connections."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace as N
import pytest
import numpy as np
pytest.importorskip('rclpy')
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('scan_worker_test',ROOT/'tools/object_scan_worker.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class Goal:
    accepted=True
    def __init__(self):self.cancelled=0
    def cancel_goal_async(self):self.cancelled+=1;return 'cancel'
    def get_result_async(self):return 'terminal'

def scanner(tmp_path):
    s=object.__new__(m.Scanner);s.root=tmp_path;(tmp_path/'.runtime').mkdir();s.output=tmp_path
    s.available_sides=lambda:{'left','right'};s.check=lambda:None;s.state=lambda *a,**k:{'left_joint1':0.,'right_joint1':0.}
    s.request=lambda c:N();s.goal=None
    # MoveGroup.Goal assignment needs a real request message, but no ROS node.
    s.request=lambda c:m.MotionPlanRequest()
    s.move=N(wait_for_server=lambda **k:True,send_goal_async=lambda g:'pending')
    s.prepare_observation_goal=lambda target,side:m.ExecuteTrajectory.Goal()
    s.stop_event=s;s.stopping=False;s.cancel=tmp_path/"cancel"
    s.object_pose=np.eye(4);s.extrinsics={side:np.eye(4) for side in ('left','right')}
    s.registration_model=ROOT/'assets/cas_mwii_plus_300/registration-reference.npz'
    return s

def test_late_acceptance_is_cancelled_before_return(tmp_path):
    s=scanner(tmp_path);goal=Goal();calls=[]
    def wait(f,timeout,cancellable=True):
        calls.append(f)
        if len(calls)==1:raise TimeoutError('late')
        return goal if f=='pending' else N()
    s.wait=wait
    with pytest.raises(TimeoutError):s.execute({'candidate':{'side':'left','target':np.eye(4).tolist()}})
    assert goal.cancelled==1 and calls==['pending','pending','cancel','terminal']
    assert not (tmp_path/'.runtime/object-scan-blocked.json').exists()

def test_unresolved_acceptance_persists_interlock(tmp_path):
    s=scanner(tmp_path)
    def wait(*a,**k):raise TimeoutError('unknown')
    s.wait=wait
    with pytest.raises(TimeoutError):s.execute({'candidate':{'side':'left','target':np.eye(4).tolist()}})
    assert (tmp_path/'.runtime/object-scan-blocked.json').exists()

def test_planning_start_uses_retained_command_not_sagged_measurement(tmp_path):
    s=scanner(tmp_path)
    s.state=lambda *a,**k:{'left_joint1':.1,'right_joint1':.2}
    s.planning_state=lambda:{'left_joint1':.15,'right_joint1':.25}
    candidate={'side':'left','target':[[1,0,0,.4],[0,1,0,0],[0,0,1,.4],[0,0,0,1]]}
    request=m.Scanner.request(s,candidate)
    assert list(request.start_state.joint_state.position)==[.15,.25]


def test_reserved_scan_rejects_ordinary_arm_and_gripper_goals():
    import sys,threading,time
    sys.path.insert(0,str(ROOT/'tools'))
    from planning_execution import PhysicalExecution
    from planning_gripper_execution import GripperExecution
    from rebot_vr_mock.object_lease import ScanLease
    from control_msgs.action import FollowJointTrajectory as FJT
    from trajectory_msgs.msg import JointTrajectoryPoint
    from rclpy.action import GoalResponse
    lease=ScanLease();lease.request('claim','owner',time.monotonic(),False)
    log=N(error=lambda s:None,warning=lambda s:None)
    node=N(lock=threading.RLock(),scan_lease=lease,ready=lambda:True,reserved=set(),active={},gripper_reserved=set(),held={f'left_joint{i}':0. for i in range(1,7)},get_logger=lambda:log,get_parameter=lambda n:N(value=True))
    g=FJT.Goal();g.trajectory.joint_names=list(node.held);g.trajectory.points=[JointTrajectoryPoint(positions=[0.]*6)]
    assert PhysicalExecution.goal(node,'left',g)==GoalResponse.REJECT
    g.trajectory.joint_names=['left_gripper_joint1','left_gripper_joint2'];g.trajectory.points=[JointTrajectoryPoint(positions=[0.,0.])]
    assert GripperExecution.gripper_goal(node,'left',g)==GoalResponse.REJECT

def test_scene_ack_keeps_revision_request_id_during_async_apply():
    import sys
    sys.path.insert(0,str(ROOT/'tools'))
    from scale_scene import ScaleScene
    import numpy as np
    from moveit_msgs.msg import AllowedCollisionMatrix
    class Future:
        def __init__(self,value):self.value=value;self.callback=None
        def result(self):return self.value
        def add_done_callback(self,cb):self.callback=cb
    query=Future(N(scene=N(allowed_collision_matrix=AllowedCollisionMatrix())))
    apply=Future(N(success=True));published=[]
    node=N(pending=False,applied=0,revision=1,target=np.eye(4),source='detected',detection_request_id='first',
        query=N(service_is_ready=lambda:True,call_async=lambda req:query),
        apply=N(service_is_ready=lambda:True,call_async=lambda req:apply),
        scene=lambda t:N(allowed_collision_matrix=None),
        publish=lambda *args:published.append(args),get_logger=lambda:N(info=lambda s:None,error=lambda s:None))
    ScaleScene.tick(node);query.callback(query)
    node.detection_request_id='second';node.revision=2
    apply.callback(apply)
    assert len(published[0])==3 and published[0][2]=='first'

def test_unconfirmed_cancel_is_not_reported_as_cancelled(tmp_path):
    s=scanner(tmp_path);s.scene_update_dispatched=False;s.scene_update_confirmed=False;s.cancelled=lambda:True
    s.block('cancel_terminal_unconfirmed','timeout')
    result=m.failure_result(s,'cancel failed')
    assert result['status']=='outcome_uncertain'
    assert result['motion_outcome_uncertain'] is True
    assert result['updated'] is False

def test_retained_motor_message_keeps_measured_finger_geometry(tmp_path):
    import time
    s=scanner(tmp_path)
    measured={f'{side}_joint{i}':.1 for side in ('left','right') for i in range(1,7)}
    measured.update({f'{side}_gripper_joint{i}':.02 for side in ('left','right') for i in (1,2)})
    s.state=lambda:measured
    s.held={f'{side}_joint{i}':.15 for side in ('left','right') for i in range(1,7)}
    s.held.update(left_gripper_motor=2.,right_gripper_motor=2.)
    s.held_time=time.time()
    result=m.Scanner.planning_state(s)
    assert result['left_joint1']==.15
    assert result['left_gripper_joint1']==.02
    assert 'left_gripper_motor' not in result

def test_settling_waits_for_tracking_state_to_clear(tmp_path,monkeypatch):
    s=scanner(tmp_path);clock=[0.];count=[0]
    monkeypatch.setattr(m.time,'monotonic',lambda:clock[0])
    def spin(*a,**k):clock[0]+=.1
    monkeypatch.setattr(m.rclpy,'spin_once',spin)
    s.node=N();s.cancelled=lambda:False
    def state():
        count[0]+=1
        return ({'enabled':True,'gravity_ready':True,'tracking':{'left':count[0]<4,'right':False}}, {'joint':.1})
    s.motion_state=state
    s.wait_settled()
    assert count[0]>=8 and clock[0]>=.7

def test_settling_does_not_ignore_real_motor_fault(tmp_path):
    s=scanner(tmp_path);s.cancelled=lambda:False
    def state():raise RuntimeError('motor fault')
    s.motion_state=state
    with pytest.raises(RuntimeError,match='motor fault'):s.wait_settled()

def test_camera_discovery_keeps_ros_feedback_and_lease_callbacks_alive(tmp_path,monkeypatch):
    import threading
    s=scanner(tmp_path);s.node=N();s.cancelled=lambda:False
    serviced=threading.Event()
    def discover():
        if not serviced.wait(1):raise RuntimeError('ROS callbacks starved during SDK discovery')
        return {'left'}
    monkeypatch.setattr(m,'available_camera_sides',discover)
    monkeypatch.setattr(m.rclpy,'spin_once',lambda *a,**k:serviced.set())
    assert m.Scanner.available_sides(s)=={'left'}


def test_planning_candidates_does_not_repeat_slow_camera_discovery(tmp_path):
    s=scanner(tmp_path)
    def redundant_probe():raise RuntimeError('SDK queried again during candidate planning')
    s.available_sides=redundant_probe
    s.plan_client=N(wait_for_service=lambda **k:True,call_async=lambda r:'plan')
    s.wait=lambda *a,**k:N(motion_plan_response=N(error_code=N(val=-31),trajectory=N(joint_trajectory=N(points=[]))))
    s.event=lambda *a,**k:None
    assert s.plan({'side':'right','view':0}) is None


def test_execution_still_checks_camera_again_before_any_motion(tmp_path):
    s=scanner(tmp_path);s.available_sides=lambda:set()
    s.prepare_observation_goal=lambda *a:pytest.fail('Motion prepared despite disconnected camera')
    with pytest.raises(RuntimeError,match='Selected wrist camera disconnected'):
        s.execute({'candidate':{'side':'right'}})


@pytest.mark.parametrize('y,first',[(.3,'left'),(-.3,'right')])
def test_candidates_prioritize_nearby_base_without_motion_planning(tmp_path,y,first):
    from rebot_vr_mock.model import build_model
    import xml.etree.ElementTree as ET
    s=scanner(tmp_path);pose=np.eye(4);pose[:3,3]=[.7,y,0.]
    s.scene_status={'world_scale':pose.tolist()};s.event=lambda *a,**k:None
    s.model=ET.fromstring(build_model(ROOT/'src/rebot_vr_mock/vendor')[0])
    s.plan=lambda *a:pytest.fail('Candidate ordering must not request a motion plan')
    candidates=s.candidates()
    assert len(candidates)==10
    assert candidates[0]=={'side':first,'view':0}
    assert [c['view'] for c in candidates]==[0,0,1,1,2,2,3,3,4,4]


@pytest.mark.parametrize('seed_available,detected',[(False,False),(False,True),(True,False)])
def test_cloud_view_requires_detector_only_until_initial_seed(tmp_path,seed_available,detected):
    import json
    s=scanner(tmp_path);s.python=Path('/unused/python');s.status=tmp_path/'status'
    s.captured=[];s.seed_available=seed_available;calls=[];s.event=lambda *a,**k:None
    def child(args,timeout):
        args=list(map(str,args))
        if any(x.endswith('grasp_capture.py') for x in args):
            folder=Path(args[args.index('--output')+1]);folder.mkdir(parents=True)
            calls.append('capture')
        elif '--method' in args:
            manifest=json.loads(Path(args[args.index('--manifest')+1]).read_text())
            calls.append(('fusion',len(manifest['captures'])))
            np.savez(args[args.index('--output')+1],points=np.zeros((2,3)),colors=np.zeros((2,3)))
        else:
            assert ('fusion',len(s.captured)) in calls
            calls.append('detect')
            folder=Path(args[args.index('--capture')+1])
            (folder/'scale-detection.json').write_text(json.dumps({'detected':detected}))
    s.child=child
    observation=s.observe({'side':'right','view':0})
    assert (observation is not None)==(seed_available or detected)
    assert s.seed_available==(seed_available or detected)
    assert calls==['capture','capture','capture',('fusion',3),'detect','detect','detect']
    assert len(s.captured)==3
    assert (tmp_path/'world-cloud.npz').exists()
    assert (s.observe({'side':'right','view':1}) is not None)==(seed_available or detected)
    assert len(s.captured)==6
    assert ('fusion',6) in calls


def test_commit_uses_registration_instead_of_disagreeing_frame_poses(tmp_path,monkeypatch):
    import json,time
    from rebot_vr_mock.object_map import ObjectMap
    from rebot_vr_mock.scale_scene import validated_pose
    s=scanner(tmp_path);s.python=Path('/unused/python');s.map_folder=tmp_path/'map';s.node=N()
    s.scene_update_dispatched=False;s.scene_update_confirmed=False;s.event=lambda *a,**k:None
    registered=validated_pose(.67,-.28,.04).tolist()
    result={'method':'fused_cloud_model_icp_v1','detected':True,'world_scale':registered,'capture_time':time.time(),
            'observations':6,
            'registration':{'fitness':.9,'inlier_rmse_m':.002,'observability_ratio':.1,'source_extent_m':[.2,.15,.05],'source_rank_ratio':.02,'inlier_points':500,
                            'translation_correction_m':.005,'yaw_correction_rad':.02,'converged':True}}
    children=[]
    def child(args,timeout):
        args=list(map(str,args));children.append(args)
        if any(a.endswith('object_register.py') for a in args):
            (tmp_path/'cloud-registration.json').write_text(json.dumps(result))
        else:np.savez(tmp_path/'fused-object.npz',points=[[.67,-.28,.08]],colors=[[200,200,200]])
    s.child=child
    s.pub=N(get_subscription_count=lambda:1,publish=lambda msg:setattr(s,'scene_status',{'detection_request_id':tmp_path.name,'world_scale':registered}))
    monkeypatch.setattr(m.rclpy,'spin_once',lambda *a,**k:None)
    old=[{'detected':True,'world_scale':validated_pose(.67,-.28,y).tolist(),'capture_time':time.time()} for y in [0,0,.3]]
    observations=[{'evidence':str(tmp_path/'a'),'detections':old,'side':'right','view':1},
                  {'evidence':str(tmp_path/'b'),'detections':old,'side':'right','view':2}]
    s.captured=[str(tmp_path/'miss'/'0')]+[str(Path(o['evidence'])/str(i)) for o in observations for i in range(3)]
    actual=s.commit(observations)
    assert json.loads((tmp_path/'reconstruction.json').read_text())['captures']==s.captured
    assert actual['world_object']==registered
    assert any(a.endswith('object_register.py') for a in children[0])
    assert json.loads((tmp_path/'reconstruction.json').read_text())['world_object']==registered


@pytest.mark.parametrize('accepted',[True,False])
def test_scene_accepts_only_valid_cloud_registration(monkeypatch,accepted):
    import json,time
    import scale_scene as scene
    from rebot_vr_mock.scale_registration import METHOD
    from rebot_vr_mock.scale_scene import validated_pose
    initial=validated_pose(.65,-.28,0);target=validated_pose(.66,-.28,.01)
    d={'method':METHOD,'detected':True,'observations':6,'capture_time':time.time(),
       'request_id':'registered','world_scale':target.tolist(),
       'registration':dict(fitness=.9,inlier_rmse_m=.002,observability_ratio=.1,source_extent_m=[.2,.15,.05],source_rank_ratio=.02,converged=accepted,
                           inlier_points=500,translation_correction_m=.01,yaw_correction_rad=.01)}
    node=N(target=initial.copy(),source='old',revision=0,virtual_status_file='',detection_request_id='old',get_logger=lambda:N(warning=lambda s:None))
    monkeypatch.setattr(scene,'Path',lambda *a:N(read_text=lambda:json.dumps({'timestamp':time.time(),'tracking':{},'fault':'','feedback_errors':{}})))
    scene.ScaleScene.detection(node,N(data=json.dumps(d)))
    np.testing.assert_allclose(node.target,target if accepted else initial)
    assert node.revision==int(accepted)
