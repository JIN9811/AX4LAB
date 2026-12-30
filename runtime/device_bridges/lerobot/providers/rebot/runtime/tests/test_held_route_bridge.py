import copy,threading
from types import SimpleNamespace as NS
import numpy as np
import pytest
from moveit_msgs.msg import PlanningScene,AttachedCollisionObject,CollisionObject
from shape_msgs.msg import SolidPrimitive
from scan_motion import pose
from held_route_bridge import PhysicalRoute,HeldRouteBridge,environment_signature,environment_snapshot


def test_environment_identity_ignores_cdr_padding_bytes(monkeypatch):
    import held_route_bridge as mod
    from rclpy.serialization import serialize_message,deserialize_message
    from rosidl_runtime_py.convert import message_to_ordereddict
    calls=iter(range(1,10))
    def padded(value):
        payload=bytearray(serialize_message(value))
        # Empty PlanningScene.name occupies byte 8; byte 9 is alignment padding.
        payload[9]=next(calls)
        assert message_to_ordereddict(deserialize_message(bytes(payload),PlanningScene))==message_to_ordereddict(value)
        return bytes(payload)
    monkeypatch.setattr(mod,'serialize_message',padded)
    scene=PlanningScene()
    assert environment_signature(scene)==environment_signature(copy.deepcopy(scene))


@pytest.mark.parametrize("identity", [environment_signature, environment_snapshot])
def test_environment_identity_still_detects_obstacle_pose_and_geometry(identity):
    scene=PlanningScene();obj=CollisionObject(id='scale');obj.header.frame_id='world'
    obj.pose=pose(np.eye(4));obj.primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[.2,.2,.1])]
    obj.primitive_poses=[pose(np.eye(4))];scene.world.collision_objects=[obj]
    base=identity(scene)
    moved=copy.deepcopy(scene);moved.world.collision_objects[0].pose.position.x=.001
    assert identity(moved)!=base
    resized=copy.deepcopy(scene);resized.world.collision_objects[0].primitives[0].dimensions[0]=.3
    assert identity(resized)!=base
    scene.world.collision_objects[0].header.stamp.sec=123
    assert identity(scene)==base
    assert scene.world.collision_objects[0].header.stamp.sec==123


def attachment():
    obj=CollisionObject(id='grasp_search_specimen');obj.header.frame_id='right_tcp';obj.pose=pose(np.eye(4))
    obj.primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[.0256]*3)];obj.primitive_poses=[pose(np.eye(4))]
    return AttachedCollisionObject(link_name='right_tcp',object=obj)


def transfer_case(monkeypatch):
    import held_route_bridge as mod
    events=[];scene=PlanningScene();scene.robot_state.attached_collision_objects=[attachment()]
    measured={'offset':.4}
    def frames(model,q):
        r=np.eye(4);r[0,3]=q['offset'];return {'left_tcp':np.eye(4),'right_tcp':r}
    monkeypatch.setattr(mod,'fk',frames)
    def apply(client,req):
        events.append('apply');scene.robot_state.attached_collision_objects=[req.scene.robot_state.attached_collision_objects[-1]];return NS(success=True)
    n=NS(model=None,route_scene=lambda:copy.deepcopy(scene),state=lambda *a:({},measured),pick_apply=None,pick_service=apply,
         save_held_cad=lambda:events.append('save'),update_attached_visual=lambda *a:None,log=lambda *a,**k:None)
    ops=PhysicalRoute(n,{'attachment':attachment(),'relative':np.eye(4),'dimensions':np.array([.0256]*3),'reference':np.eye(4)},
        {'initial_holder':'right'},'signature')
    command_state=copy.deepcopy(scene.robot_state);command_state.joint_state.name=['offset'];command_state.joint_state.position=[0.]
    ops.scene_state=lambda:command_state;ops.closed_at=('left',0.)
    def audit(future,holder,remaining,sides):
        events.append('audit');assert holder=='left';assert future.robot_state.attached_collision_objects[0].object.primitive_poses[0].position.x==.4
    ops.audit_remaining=audit;ops.confirm_receiver=lambda side:events.append('fresh-contact');ops.check_transfer_geometry=lambda *a:events.append('geometry')
    ops.check_grasp_quality=lambda *a,**k:events.append('measured-quality')
    return ops,events,scene


def test_transfer_uses_measured_joints_and_audits_before_attachment_commit(monkeypatch):
    ops,events,scene=transfer_case(monkeypatch)
    ops.transfer({'holder':'left','relative':np.eye(4).tolist()},[{'name':'donor_open'}])
    assert events==['measured-quality','audit','fresh-contact','geometry','apply','save']
    assert ops.relative[0,3]==.4
    assert scene.robot_state.attached_collision_objects[0].link_name=='left_tcp'


def test_failed_remaining_audit_keeps_original_owner(monkeypatch):
    ops,events,scene=transfer_case(monkeypatch)
    def fail(*args):raise RuntimeError('future collision')
    ops.audit_remaining=fail
    with pytest.raises(RuntimeError,match='future collision'):ops.transfer({'holder':'left'},[])
    assert ops.holder=='right';assert events==['measured-quality']
    assert scene.robot_state.attached_collision_objects[0].link_name=='right_tcp'


def test_failed_measured_grasp_quality_prevents_audit_and_transfer(monkeypatch):
    ops,events,scene=transfer_case(monkeypatch)
    def fail(*args,**kwargs):raise RuntimeError('Measured finger clearance')
    ops.check_grasp_quality=fail
    with pytest.raises(RuntimeError,match='Measured finger'):ops.transfer({'holder':'left'},[])
    assert events==[] and ops.holder=='right'
    assert scene.robot_state.attached_collision_objects[0].link_name=='right_tcp'


def test_transfer_geometry_rechecks_grasp_quality_on_same_fresh_measurement(monkeypatch):
    import held_route_bridge as mod
    measured={'sample':123};seen=[]
    monkeypatch.setattr(mod,'fk',lambda model,q:{'left_tcp':np.eye(4),'right_tcp':np.eye(4)})
    ops=object.__new__(PhysicalRoute);ops.holder='right';ops.relative=np.eye(4);ops.verify_visual=lambda s:None
    ops.n=NS(model=None,state=lambda *a:({},measured))
    ops.check_grasp_quality=lambda donor,receiver,relative,measured:seen.append(measured)
    ops.check_transfer_geometry('right','left',np.eye(4))
    assert seen==[measured]


def test_donor_open_reconfirms_receiver_after_validation_and_before_command():
    events=[];ops=object.__new__(PhysicalRoute);ops.holder='left';ops.relative=np.eye(4)
    ops.validate_motion=lambda s:events.append('validate');ops.confirm_receiver=lambda s:events.append('fresh-contact')
    ops.check_transfer_geometry=lambda *a:events.append('geometry');ops.set_gripper=lambda s:events.append('open')
    ops.contact_scene=lambda s:events.append('single-holder')
    ops.open({'name':'donor_open','side':'right'})
    assert events==['validate','fresh-contact','geometry','open','single-holder']
    def fail(*a):raise RuntimeError('lost')
    ops.confirm_receiver=fail;events.clear()
    with pytest.raises(RuntimeError):ops.open({'name':'donor_open','side':'right'})
    assert events==['validate']


def test_active_failure_cancels_and_waits_before_releasing_reservation():
    events=[]
    goal=NS(cancel_goal_async=lambda:events.append('cancel'),get_result_async=lambda:events.append('result'))
    n=NS(goal=goal,moving=True,route_lease_token='token',await_future=lambda *a,**k:None,
         state=lambda:({'tracking':{'left':False,'right':False}},{}),
         route_lease=lambda op:events.append(op),log=lambda *a,**k:None)
    HeldRouteBridge.finish_route_lease(n)
    assert events==['cancel','result','release']
    assert n.route_lease_token is None and n.goal is None and not n.moving


def test_failed_cleanup_never_renews_or_masks_original_failure():
    events=[]
    def failed(*a,**k):raise RuntimeError('owner unavailable')
    n=NS(goal=None,moving=True,route_lease_token='token',state=failed,log=lambda *a,**k:events.append(a[0]))
    HeldRouteBridge.finish_route_lease(n)
    assert n.route_lease_token is None and events==['ROUTE_LEASE_CLEANUP_FAILED']


def test_failed_release_keeps_recovery_token_and_timer_releases_instead_of_renewing(tmp_path):
    import json
    from std_msgs.msg import String
    sent=[];path=tmp_path/'route-lease.json';path.write_text(json.dumps({'token':'old'}))
    n=NS(route_lease_token=None,route_cleanup_token='old',route_lease_inflight=False,
         route_lease_pub=NS(publish=lambda msg:sent.append(json.loads(msg.data))),route_lease_file=path)
    HeldRouteBridge.renew_route_lease(n)
    assert sent[-1]['op']=='release' and sent[-1]['token']=='old'
    HeldRouteBridge.on_route_lease_reply(n,String(data=json.dumps({'op':'release','token':'old','accepted':False,'owner':'old'})))
    assert path.exists() and n.route_cleanup_token=='old'
    HeldRouteBridge.on_route_lease_reply(n,String(data=json.dumps({'op':'release','token':'old','accepted':True,'owner':None})))
    assert not path.exists() and n.route_cleanup_token is None


def test_claim_inflight_cannot_be_released_by_heartbeat():
    n=NS(route_lease_inflight=True,route_lease_pub=NS(publish=lambda m:pytest.fail('claim/release race')))
    HeldRouteBridge.renew_route_lease(n)


def test_heartbeat_does_not_overwrite_route_reply():
    import json
    from std_msgs.msg import String
    n=NS(route_lease_token='mine',route_lease_reply={'request_id':'release'},route_lease_ack=0.)
    for token in ('theirs','mine'):
        reply=dict(request_id='heartbeat',op='renew',token=token,accepted=True)
        HeldRouteBridge.on_route_lease_reply(n,String(data=json.dumps(reply)))
        assert n.route_lease_reply=={'request_id':'release'}
        assert (n.route_lease_ack>0)==(token=='mine')


def test_view_refresh_reclaims_only_own_stale_idle_lease(tmp_path):
    import json,time
    from rebot_vr_mock.object_lease import ScanLease
    from std_msgs.msg import String
    n=HeldRouteBridge()
    n.route_lease_token='mine';n.route_lease_file=tmp_path/'lease.json'
    n.route_lease_rejected=False;n.route_lease_ack=time.monotonic()
    n.route_cleanup_token=None;n.stop_event=threading.Event()
    n.goal=None;n.moving=False;n.side='right';n.log=lambda *a,**k:None
    ops=[];proxy=ScanLease()
    def send(msg):
        data=json.loads(msg.data)
        ops.append(data['op'])
        r=proxy.request(data['op'],data['token'],time.monotonic(),False)
        n.on_route_lease_reply(String(data=json.dumps(dict(r,request_id=data['request_id']))))
    n.route_lease_pub=NS(publish=send)
    n.assert_scan_empty=lambda:ops.append('empty')
    n.pick_check=lambda:ops.append('check')
    n.refresh_view_lease()
    assert not ops
    n.route_lease_ack-=6
    proxy.request('claim','theirs',time.monotonic()-6,False)
    with pytest.raises(RuntimeError,match='rejected'):n.refresh_view_lease()
    assert ops==['renew'] and proxy.token=='theirs'
    proxy.token='mine';ops.clear();n.moving=True
    with pytest.raises(RuntimeError,match='stationary'):n.refresh_view_lease()
    assert not ops
    n.moving=False
    n.refresh_view_lease()
    assert ops==['renew','empty','check','release','claim']
    assert n.route_lease_token==proxy.token and proxy.token!='mine'
    assert proxy.allows('object-scan:'+proxy.token,time.monotonic())


def test_receiver_closure_checks_measured_to_zero_sweep_before_command(monkeypatch):
    import held_route_bridge as mod
    events=[];q={'left_gripper_joint1':.02,'left_gripper_joint2':.03}
    monkeypatch.setattr(mod,'fk',lambda *a:{'left_tcp':np.eye(4),'right_tcp':np.eye(4)})
    stage={'name':'receiver_close','side':'left','joint_names':list(q),'positions':[[.03,.04],[.01,.015]],'times':[0.,1.]}
    ops=object.__new__(PhysicalRoute);ops.holder='right';ops.relative=np.eye(4);ops.verify_visual=lambda s:None
    ops.n=NS(state=lambda *a:({},q),model=None,log=lambda *a,**k:None);ops.route={'stages':[stage,{'relative':np.eye(4).tolist()}]}
    ops.contact_scene=lambda *a:None
    def validate(s):
        events.append('sweep');assert s['positions']==[[.02,.03],[0.,0.]]
        raise RuntimeError('other gripper collision')
    ops.validate_motion=validate;ops.set_gripper=lambda *a,**k:pytest.fail('closed before collision audit')
    with pytest.raises(RuntimeError,match='collision'):ops.close(stage)
    assert events==['sweep']


@pytest.mark.parametrize('distance,accepted',[(.00415,True),(.005,True),(.00501,False)])
def test_receiver_closure_allows_small_measured_alignment_gap_only(monkeypatch,distance,accepted):
    import held_route_bridge as mod
    events=[];q={'left_gripper_joint1':.02,'left_gripper_joint2':.03}
    receiver=np.eye(4);receiver[0,3]=distance
    monkeypatch.setattr(mod,'fk',lambda *a:{'left_tcp':receiver,'right_tcp':np.eye(4)})
    stage={'name':'receiver_close','side':'left','joint_names':list(q),'positions':[[.02,.03],[.01,.015]],'times':[0.,1.]}
    ops=object.__new__(PhysicalRoute);ops.holder='right';ops.relative=np.eye(4);ops.verify_visual=lambda s:None;ops.dims=np.array([.0256]*3)
    actual=NS(joint_state=NS(name=list(q),position=[.0105,.0151]))
    ops.n=NS(state=lambda *a:({},q),model=None,log=lambda *a,**k:None);ops.route={'stages':[stage,{'relative':np.eye(4).tolist()}]}
    ops.contact_scene=lambda *a:None;ops.scene_state=lambda:actual
    ops.validate_motion=lambda s:events.append('sweep')
    ops.set_gripper=lambda *a,**kw:events.append('close') or True
    if accepted:
        assert ops.close(stage)
        assert events==['sweep','close']
    else:
        with pytest.raises(RuntimeError,match='approach'):ops.close(stage)
        assert events==[]
    # This margin must not loosen release/transfer stability checks globally.
    with pytest.raises(RuntimeError):PhysicalRoute.geometry_close(np.eye(4),receiver,'placement')


def test_opening_sweep_starts_at_actual_fingers():
    from moveit_msgs.msg import RobotState
    state=RobotState();state.joint_state.name=['left_gripper_joint1','left_gripper_joint2'];state.joint_state.position=[.01,.015]
    samples=[]
    n=NS(stop_event=threading.Event(),place_validity=None,pick_service=lambda c,r:(samples.append(list(r.robot_state.joint_state.position)) or NS(valid=True)))
    ops=object.__new__(PhysicalRoute);ops.n=n;ops.scene_state=lambda:state
    ops.validate_motion({'joint_names':list(state.joint_state.name),'positions':[[.02,.03],[.025,.035]]})
    assert samples[0]==[.01,.015] and samples[-1]==[.025,.035]


def test_place_resumes_actual_holder_after_receiver_failure_even_if_ui_arm_changed():
    scene=PlanningScene();scene.robot_state.attached_collision_objects=[attachment()]
    n=NS(side='left',state=lambda *a:({},{}),point_release_pending=False,place_face=6,route_scene=lambda:scene)
    n.route_side=lambda side:setattr(n,'side',side)
    def context(**kw):
        assert n.side=='right', 'Placement selected the empty receiver instead of current holder'
        raise RuntimeError('context reached on actual holder')
    n.point_place_context=context
    with pytest.raises(RuntimeError,match='context reached'):
        HeldRouteBridge.place_held_route(n)


def test_handover_contact_allows_three_mm_per_jaw_but_not_empty_or_wider_obstruction():
    assert hasattr(PhysicalRoute,'contact_width_matches')
    accept=PhysicalRoute.contact_width_matches
    assert accept(.0214,.0256)  # observed two-pad contact on this porous specimen
    assert accept(.0196,.0256)
    assert not accept(.0195,.0256)
    assert not accept(0.,.0256)
    assert not accept(.0287,.0256)
    assert not accept(float('nan'),.0256)


def test_saved_cad_reference_uses_same_ros_rotation_as_resume_check(tmp_path):
    from scipy.spatial.transform import Rotation
    from grasp_place import matrix
    r=np.eye(4);r[:3,:3]=Rotation.from_euler('xyz',[.3,.4,.5]).as_matrix().astype(np.float32)
    n=NS(a=NS(output=tmp_path),held_cad={'attachment':attachment(),'reference':r})
    HeldRouteBridge.save_held_cad(n)
    assert np.allclose(n.held_cad['reference'],matrix(pose(r)),atol=1e-12,rtol=0)


@pytest.mark.parametrize('receiver', ['left', 'right'])
def test_receiver_confirmation_uses_same_carriage_gap_as_close(receiver,monkeypatch):
    import held_route_bridge as mod
    from rebot_vr_mock.hardware_observation import positions_to_joints
    from rebot_vr_mock.gripper_coordinates import finger_to_motor
    raw=finger_to_motor(receiver, .0256/2)
    names,q=positions_to_joints(receiver,[0.]*6+[raw])
    measured=dict(zip(names,q));gap=sum(measured[receiver+'_gripper_joint'+str(i)] for i in (1,2))
    assert PhysicalRoute.contact_width_matches(gap,.0256)
    samples=iter([10.,10.2,10.4,10.6])
    ops=object.__new__(PhysicalRoute);ops.dims=[.0256]*3
    ops.n=NS(stop_event=threading.Event(),state=lambda *_:({'raw':{receiver:[0.]*6+[raw]},'timestamp':next(samples)},measured))
    monkeypatch.setattr(mod.time,'sleep',lambda *_:None)
    ops.confirm_receiver(receiver)


@pytest.mark.parametrize('identity', [environment_signature, environment_snapshot])
def test_visual_bed_preview_transform_does_not_invalidate_world_collisions(identity):
    from geometry_msgs.msg import TransformStamped
    scene=PlanningScene();obj=CollisionObject(id='printer');obj.header.frame_id='world'
    obj.pose=pose(np.eye(4));scene.world.collision_objects=[obj]
    preview=TransformStamped();preview.header.frame_id='ax4lab_printer_right_bed_preview';preview.child_frame_id='world'
    preview.transform.rotation.w=1.;scene.fixed_frame_transforms=[preview]
    original=identity(scene)
    updated=copy.deepcopy(scene)
    updated.fixed_frame_transforms[0].transform.translation.z=.00027
    assert identity(updated)==original
    # If collision geometry actually uses that frame, retain its transform.
    scene.world.collision_objects[0].header.frame_id=preview.header.frame_id
    referenced=identity(scene)
    moved=copy.deepcopy(scene)
    moved.fixed_frame_transforms[0].transform.translation.z+=.001
    assert identity(moved)!=referenced
