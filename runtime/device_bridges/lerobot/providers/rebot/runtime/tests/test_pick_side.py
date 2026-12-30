"""Selected-arm routing contracts: no physical interfaces invoked."""
import json,time,threading
from types import SimpleNamespace as NS
import numpy as np
from grasp_pick import PickMixin
from grasp_search import Search
from moveit_msgs.msg import RobotState,RobotTrajectory
from trajectory_msgs.msg import JointTrajectoryPoint
from builtin_interfaces.msg import Duration


def test_retained_targets_wait_for_new_sample_without_accepting_expired_pose():
    from retained_target import fresh_target
    n=NS(pick_held=(time.monotonic()-1,{}), stop_event=threading.Event(),
         pick_target_changed=threading.Event())
    def publish():
        n.pick_held=(time.monotonic(), {'left_joint1':.21})
        n.pick_target_changed.set()
    timer=threading.Timer(.03,publish)
    timer.start()
    try:
        assert fresh_target(n)[1]=={'left_joint1':.21}
    finally:
        timer.join()
    n.pick_held=(time.monotonic()-.2,{})
    n.stop_event.set()
    import pytest
    with pytest.raises(RuntimeError,match="Canceled"):
        fresh_target(n,.1)


def test_retained_target_rejects_missing_and_future_samples():
    from retained_target import fresh_target
    for sample in (None, (time.monotonic()+1,{}), (time.monotonic()-.26,{})):
        assert fresh_target(NS(pick_held=sample)) is None


def test_retained_target_updates_while_search_executor_is_not_spinning():
    import rclpy
    from rclpy.context import Context
    from sensor_msgs.msg import JointState
    from retained_target import TargetReceiver, fresh_target
    # Use a private topic. No real hardware or global ROS context.
    context = Context()
    topic = '/test_target_' + str(time.monotonic_ns())
    context.init(args=['--ros-args', '-r', '/hardware/accepted_targets:=' + topic], domain_id=184)
    source = rclpy.create_node('target_test', context=context)
    state = NS(get_clock=source.get_clock, pick_held=None, stop_event=threading.Event(),
               pick_target_changed=threading.Event())
    receiver = TargetReceiver(context, lambda msg: PickMixin.on_pick_held(state, msg))
    try:
        publisher = source.create_publisher(JointState, topic, 1)
        deadline = time.monotonic() + 3
        while not state.pick_target_changed.is_set() and time.monotonic() < deadline:
            msg = JointState(name=['left_joint1'], position=[.25])
            msg.header.stamp = source.get_clock().now().to_msg()
            publisher.publish(msg)
            state.pick_target_changed.wait(.03)
        assert fresh_target(state)[1] == {'left_joint1': .25}
    finally:
        receiver.close()
        source.destroy_node()
        context.shutdown()
    assert not receiver.thread.is_alive()

def test_preflight_keeps_asymmetric_measured_finger_geometry():
    state=RobotState();state.joint_state.name=['right_joint1','right_gripper_joint1','right_gripper_joint2','left_gripper_joint1']
    state.joint_state.position=[1.,0.,0.,.024]
    n=NS(side='right',pick_open_fingers={'right_gripper_joint1':.0471,'right_gripper_joint2':.067353})
    result=PickMixin.pick_open_state(n,state)
    assert np.allclose(result.joint_state.position,[1.,.0471,.067353,.024])
    assert list(state.joint_state.position)==[1.,0.,0.,.024]

def test_right_cartesian_uses_right_group_and_tcp():
    seen=[]
    tr=RobotTrajectory();tr.joint_trajectory.points=[JointTrajectoryPoint(),JointTrajectoryPoint(time_from_start=Duration(sec=1))]
    n=NS(side='right',pick_cart=None,pick_service=lambda c,r:(seen.append(r) or NS(error_code=NS(val=1),fraction=1.,solution=tr)))
    PickMixin.pick_cartesian(n,RobotState(),np.eye(4))
    assert seen[0].group_name=='right_arm'
    assert seen[0].link_name=='right_tcp'
    assert seen[0].avoid_collisions

def test_right_measured_fingers_and_retained_arm_start():
    state=RobotState();state.joint_state.name=['right_joint1','right_gripper_joint1','left_joint1']
    state.joint_state.position=[.1,0.,.2]
    n=NS(side='right',pick_held=(time.monotonic(),{'right_joint1':.11,'left_joint1':.22}),pick_check=lambda:({}, {'right_gripper_joint1':.04}))
    out=PickMixin.pick_live_start(n,state)
    assert np.allclose(out.joint_state.position,[.11,.04,.22])

def test_contact_from_other_arm_ignored():
    n=NS(side='right',pick_contact=0.)
    for side in ('left','right'):
        stamp=time.monotonic()
        PickMixin.on_pick_contact(n,NS(data=json.dumps(dict(side=side,type='gripper_contact',stamp=stamp))))
        assert n.pick_contact==(stamp if side=='right' else 0.)

def test_preview_routes_right_arm():
    seen=[]
    n=NS(side='right',plan=NS(wait_for_service=lambda **kw:True,call_async=lambda req:(seen.append(req) or None)),await_future=lambda *a:NS(motion_plan_response='ok'))
    assert Search.preview_one(n,np.eye(4))=='ok'
    assert seen[0].motion_plan_request.group_name=='right_arm'

def test_inference_keeps_candidates_beyond_visual_limit(tmp_path,monkeypatch):
    import grasp_search
    points=np.zeros((48,3));colors=np.zeros((48,3),dtype=np.uint8);mask=np.ones(48,dtype=bool)
    meta=dict(world_camera=np.eye(4).tolist(),joints={})
    grasps=np.zeros((17,17));grasps[:,0]=np.linspace(1.,.1,17);grasps[:,1]=.04;grasps[:,3]=.02
    grasps[:,4:13]=np.eye(3).reshape(1,9)
    shown=[]
    monkeypatch.setattr(grasp_search,'MenuHandler',lambda:NS(insert=lambda *a,**kw:None,apply=lambda *a:None))
    n=NS(capture_frames=[dict(meta=meta,xyz=points,color=colors,target=mask,world_camera=np.eye(4),source='saved')],
         fused=(points,colors,mask),run_dir=tmp_path,a=NS(runtime=tmp_path),
         subprocess=lambda *a:np.save(tmp_path/'fused/grasps.npy',grasps),
         server=NS(insert=lambda marker:shown.append(marker.name),applyChanges=lambda:None))
    assert Search.infer_fused(n)
    assert len(n.candidates)==17
    assert np.array_equal(n.candidates[13][0],grasps[13])
    assert shown == ['grasp_0']  # one overlay, all 17 still available to planning

def test_capture_registers_before_detection_and_fusion(tmp_path):
    from rebot_vr_mock.grasp_search import Region
    x,y=np.meshgrid(np.linspace(.44,.74,40),np.linspace(-.09,.21,40))
    world=np.stack([x,y,.026+.02*(x-.59)+.03*(y-.06)],axis=-1)
    rgb=np.full(world.shape,150,dtype=np.uint8)
    world[15:25,15:25,2]+=.03;rgb[15:25,15:25]=[200,20,20]
    w=np.eye(4);w[:3,:3]=np.diag([1.,-1.,-1.]);w[:3,3]=[.59,.06,.3]
    xyz=(world-w[:3,3])@w[:3,:3]
    raw={'world_camera':w.tolist(),'joints':{},'calibrated':False}
    (tmp_path/'metadata.json').write_text(json.dumps(raw))
    np.savez(tmp_path/'rgbd.npz',xyz=xyz,color=rgb,mask=np.ones(xyz.shape[:2],bool))
    n=NS(a=NS(output=tmp_path),region=Region(.59,.06),capture_frames=[],publish_lock=threading.RLock(),log=lambda *a,**kw:None)
    Search.add_capture(n,tmp_path,0)
    points,_,target=n.fused
    assert abs(np.median(points[target,2])-.03)<.0001
    assert (tmp_path/'registered-metadata.json').exists()
    assert json.loads((tmp_path/'metadata.json').read_text())==raw
    assert 'table_registration' in n.capture_frames[0]['meta']

def test_yolo_inference_uses_explicit_tcp_and_scan_end_freshness(tmp_path,monkeypatch):
    import grasp_search
    points=np.zeros((48,3));colors=np.zeros((48,3),dtype=np.uint8);mask=np.ones(48,dtype=bool)
    meta=dict(world_camera=np.eye(4).tolist(),joints={})
    target=np.eye(4);target[:3,3]=[.4,0.,.03]
    pre=target.copy();pre[0,3]-=.08
    g=np.zeros(17);g[0]=.8;g[1]=.035;g[4:13]=np.eye(3).ravel()
    candidate=dict(grasp=g.tolist(),target=target.tolist(),pre=pre.tolist(),joints={'right_joint1':.1})
    monkeypatch.setattr(grasp_search,'MenuHandler',lambda:NS(insert=lambda *a,**kw:None,apply=lambda *a:None))
    def forbidden(*args):raise AssertionError('YOLO route must not execute GraspNet')
    first=dict(meta=meta,xyz=points,color=colors,target=mask,world_camera=np.eye(4),source='first',yolo_candidates=[candidate,{**candidate,'target':(target+np.diag([0.,0.,0.,0.])).tolist(),'approach':{'edge':'long'}}])
    last={**first,'meta':{**meta,'joints':{'right_joint1':.4}},'source':'last','yolo_candidates':[]}
    n=NS(capture_frames=[first,last],
         fused=(points,colors,mask),run_dir=tmp_path,a=NS(runtime=tmp_path,grasp_backend='yolo_obb'),
         subprocess=forbidden,server=NS(insert=lambda marker:None,applyChanges=lambda:None))
    assert Search.infer_fused(n)
    assert len(n.candidates)==2 and np.array_equal(n.candidates[0][1],target)
    assert n.candidates[0][0][3]==0
    assert n.candidates[0][3]=={'right_joint1':.4}
    assert candidate['joints']=={'right_joint1':.1} # source provenance is retained


def test_yolo_reachability_checks_exact_target_and_pre_without_moving():
    from moveit_msgs.srv import GetPositionIK
    calls=[]
    # ROS response types must be real: fake only the external service boundary.
    def response(client,req):
        calls.append(req)
        r=GetPositionIK.Response();r.error_code.val=1;r.solution=req.ik_request.robot_state
        return r
    n=NS(side='right',pick_ik=None,pick_check=lambda:({}, {'right_joint1':.4,'right_gripper_joint1':.047,'right_gripper_joint2':.067}),pick_service=response)
    t=np.eye(4);t[:3,3]=[.6,.02,.03];pre=t.copy();pre[2,3]+=.08
    assert PickMixin.pick_candidate_reachable(n,t,pre)
    assert len(calls)==2
    assert calls[0].ik_request.pose_stamped.pose.position.z==.03
    assert calls[1].ik_request.pose_stamped.pose.position.z==.11
    assert all(r.ik_request.avoid_collisions and r.ik_request.group_name=='right_arm' and r.ik_request.ik_link_name=='right_tcp' for r in calls)
    def miss(client,req):
        r=GetPositionIK.Response();r.error_code.val=-31;return r
    n.pick_service=miss
    assert not PickMixin.pick_candidate_reachable(n,t,pre)


def test_yolo_marker_previews_a_reachable_variant_instead_of_first_ik_failure():
    t=np.eye(4);second=t.copy();second[2,3]=.03
    candidates=[(np.zeros(17),t,t,{}),(np.zeros(17),second,second,{})]
    planned=[];published=[]
    tr=RobotTrajectory();tr.joint_trajectory.points=[JointTrajectoryPoint()]
    def preview(target):
        planned.append(target)
        return NS(error_code=NS(val=1),trajectory=tr,trajectory_start=RobotState())
    n=NS(a=NS(grasp_backend='yolo_obb'),lock=threading.RLock(),busy=False,candidates=candidates,
         state=lambda:({},{}),stop_event=threading.Event(),preview_one=preview,
         pick_candidate_reachable=lambda target,pre,**kw:target[2,3]>.01,
         add_path=lambda r:None,paths=NS(publish=lambda r:published.append(r)),log=lambda *a,**kw:None)
    Search.candidate_plan(n,0);n.worker.join(timeout=2)
    assert len(planned)==1 and np.array_equal(planned[0],second)
    assert len(published)==1 and not n.busy
    assert '#1' in n.detail and 'NOT executed' in n.detail
