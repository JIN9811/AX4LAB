"""Acknowledgement/recovery contract, using ROS message types and a fake service."""
from concurrent.futures import Future
from types import SimpleNamespace
import pytest

pytest.importorskip('rclpy')
pytest.importorskip('moveit_msgs')
from rebot_vr_mock import utm_node as module
from moveit_msgs.msg import AllowedCollisionEntry,AllowedCollisionMatrix,PlanningScene
from moveit_msgs.msg import CollisionObject
from rclpy.serialization import serialize_message
from rebot_vr_mock.utm_scene import UTMSceneModel
from rebot_vr_mock.utm_live import GapState,UTMSerialClient


class Client:
    def __init__(self):
        self.ready=True;self.requests=[];self.removed=[];self.response=None;self.messages=[]

    def service_is_ready(self):return self.ready

    def call_async(self,request):
        future=Future();self.requests.append(future);self.messages.append(request)
        if self.response is not None:future.set_result(self.response)
        return future

    def remove_pending_request(self,future):self.removed.append(future)


@pytest.fixture
def node(monkeypatch):
    monkeypatch.setattr(module,'equipment_pose',lambda _:None)
    monkeypatch.setattr(module,'make_scene',lambda model,gap:PlanningScene(is_diff=True))
    monkeypatch.setattr(module,'make_gap_update',lambda model,gap,reference:PlanningScene(is_diff=True))
    monkeypatch.setattr(module,'make_markers',lambda model,gap:gap)
    messages=[];statuses=[];logs=[]
    model=SimpleNamespace(contact_points=lambda gap:{},base=SimpleNamespace(tolist=lambda:[]),
                          config={'utm':{'placement_source':'test'}},metadata={'groups':{'Fixed':{}}})
    node=SimpleNamespace(apply=Client(),query=Client(),gap=30.,revision=0,applied=-1,pending=None,
        pending_since=0.,request_timeout_s=5.,was_ready=False,needs_acm=True,last_check=0.,layout_poll_at=0.,model=model,mesh_reference_gap=None,
        visual=SimpleNamespace(publish=messages.append),status=SimpleNamespace(publish=statuses.append),
        messages=messages,statuses=statuses,get_logger=lambda:SimpleNamespace(warning=logs.append,error=logs.append))

    node.query.response=SimpleNamespace(scene=PlanningScene())
    node.start_request=module.UTMSceneNode.start_request.__get__(node)
    node.apply_scene=module.UTMSceneNode.apply_scene.__get__(node)
    node.present=messages.append
    return node


def test_rejected_scene_never_publishes_visual_then_retries(node):
    module.UTMSceneNode.tick(node)
    assert node.messages==[]
    node.pending.set_result(SimpleNamespace(success=False))
    assert node.messages==[] and node.applied==-1
    module.UTMSceneNode.tick(node)
    node.pending.set_result(SimpleNamespace(success=True))
    assert node.messages==[30.] and node.applied==0


def test_platen_tf_uses_last_accepted_mesh_and_repeats_dynamic_transform():
    from builtin_interfaces.msg import Time
    from scipy.spatial.transform import Rotation
    import numpy as np
    model = UTMSceneModel()
    static, moving = [], []
    clock = SimpleNamespace(now=lambda: SimpleNamespace(to_msg=lambda: Time(sec=12)))
    node = SimpleNamespace(visual_gap=None, gap=100., model=model, get_clock=lambda: clock,
                           static_tf=SimpleNamespace(sendTransform=static.append),
                           moving_tf=SimpleNamespace(sendTransform=moving.extend))
    publish = module.UTMSceneNode.publish_platen_tf
    publish(node)
    assert not moving and not static
    node.visual_gap = 30.
    publish(node, include_static=True)
    prior_z = moving[0].transform.translation.z
    model.base[2,3] += .006
    publish(node)
    assert len(static) == 1 and len(moving) == 4
    assert moving[-2].transform.translation.z == pytest.approx(prior_z + .006)
    tf = np.eye(4)
    for msg, (parent, child) in zip([moving[-2], static[0], moving[-1]], [
            ('world','qm100t_base'), ('qm100t_base','qm100t_lower_platen'),
            ('qm100t_lower_platen','qm100t_upper_platen')], strict=True):
        assert (msg.header.frame_id, msg.child_frame_id) == (parent, child)
        q, p = msg.transform.rotation, msg.transform.translation
        local = np.eye(4)
        local[:3,:3] = Rotation.from_quat([q.x,q.y,q.z,q.w]).as_matrix()
        local[:3,3] = [p.x,p.y,p.z]
        tf = tf @ local
        if child.endswith('platen'):
            assert tf[:3,3] == pytest.approx(model.contact_points(30.)[child.split('_')[1]])


def test_timed_out_request_is_replaced_and_stale_callback_ignored(node):
    module.UTMSceneNode.tick(node);old=node.pending
    # Simulate an in-flight RPC whose late result can still arrive after cancellation.
    old.set_running_or_notify_cancel()
    node.pending_since-=6
    module.UTMSceneNode.tick(node);replacement=node.pending
    assert replacement is not old and old in node.apply.removed
    old.set_result(SimpleNamespace(success=True))
    assert node.pending is replacement and node.messages==[]
    replacement.set_result(SimpleNamespace(success=True))
    assert node.messages==[30.]


def test_service_reconnect_reapplies_scene(node):
    module.UTMSceneNode.tick(node);old=node.pending
    node.apply.ready=False;module.UTMSceneNode.tick(node)
    assert node.pending is None and old in node.apply.removed
    node.apply.ready=True;module.UTMSceneNode.tick(node)
    node.pending.set_result(SimpleNamespace(success=True))
    assert node.messages==[30.]


def test_floor_exception_preserves_existing_matrix_and_defaults():
    original=AllowedCollisionMatrix(entry_names=['arm','base'],
        entry_values=[AllowedCollisionEntry(enabled=[False,True]),AllowedCollisionEntry(enabled=[True,False])],
        default_entry_names=['existing_object'],default_entry_values=[True])
    merged=module.allow_fixed_floor_contact(original)
    assert original.entry_names==['arm','base']
    assert merged.entry_values[0].enabled==[False,True,False,False]
    assert merged.entry_values[1].enabled==[True,False,False,False]
    assert merged.entry_values[2].enabled==[False,False,False,True]
    assert merged.entry_values[3].enabled==[False,False,True,False]
    assert merged.default_entry_names==original.default_entry_names
    assert merged.default_entry_values==original.default_entry_values


def test_gap_updates_leave_existing_acm_untouched(node):
    module.UTMSceneNode.tick(node)
    assert node.apply.messages[-1].scene.allowed_collision_matrix.entry_names==['workcell_floor','qm100t_fixed']
    node.pending.set_result(SimpleNamespace(success=True))
    node.gap=130.;node.revision=1;module.UTMSceneNode.tick(node)
    assert node.apply.messages[-1].scene.allowed_collision_matrix.entry_names==[]


def test_scene_loss_recovers_even_without_service_discovery_disconnect(node):
    module.UTMSceneNode.tick(node)
    node.pending.set_result(SimpleNamespace(success=True))
    node.last_check-=3
    module.UTMSceneNode.tick(node)
    assert len(node.apply.requests)==2
    assert node.apply.messages[-1].scene.allowed_collision_matrix.entry_names==['workcell_floor','qm100t_fixed']


def test_gap_update_retains_fixed_mesh_and_moves_crosshead_without_resending_it():
    model=UTMSceneModel();full=module.make_scene(model,30.)
    update=module.make_gap_update(model,130.,30.)
    objects={o.id:o for o in update.world.collision_objects}
    assert 'qm100t_fixed' not in objects
    cross=objects['qm100t_crosshead']
    assert cross.operation==CollisionObject.MOVE and cross.meshes==[]
    assert cross.pose.position.z==pytest.approx(.1) and cross.pose.orientation.w==1.
    for name,obj in objects.items():
        if 'bellows' in name:
            group=next(g for g in model.metadata['groups'] if 'qm100t_'+g.lower()==name)
            expected=model.collision_mesh(group,130.)[0]
            assert obj.operation==CollisionObject.ADD
            assert [v.z for v in obj.meshes[0].vertices]==pytest.approx(expected[:,2])
    assert len(serialize_message(update))<len(serialize_message(full))*.04


def test_mesh_reference_committed_only_after_full_scene_ack(node):
    module.UTMSceneNode.tick(node)
    assert node.mesh_reference_gap is None
    node.pending.set_result(SimpleNamespace(success=True))
    assert node.mesh_reference_gap==30.
    node.gap=130.;node.revision=1;module.UTMSceneNode.tick(node)
    node.pending.set_result(SimpleNamespace(success=True))
    assert node.mesh_reference_gap==30.


def test_periodic_scene_repair_runs_even_while_gap_changes(node):
    module.UTMSceneNode.tick(node);node.pending.set_result(SimpleNamespace(success=True))
    node.last_check-=3
    node.gap=130.;node.revision=1;module.UTMSceneNode.tick(node)
    # Empty query scene simulates another publisher removing the Fixed mesh.
    assert len(node.query.messages)==2
    assert node.apply.messages[-1].scene.allowed_collision_matrix.entry_names==['workcell_floor','qm100t_fixed']
    node.pending.set_result(SimpleNamespace(success=True))
    assert node.mesh_reference_gap==130.


@pytest.fixture
def serial_node(monkeypatch):
    clock=SimpleNamespace(now=100.,fresh=False,posts=[])
    monkeypatch.setattr(module.time,'monotonic',lambda:clock.now)
    monkeypatch.setattr(module.time,'time',lambda:clock.now)
    def get(path):
        if path.endswith('/profiles'):
            return {'profiles':[{'id':'qm','module_id':'qm_indicator'}]}
        return dict(profile_id='qm',state='connected',stale=not clock.fresh,age_s=.1 if clock.fresh else 10.,
            measurement=dict(values={'disp2':560.26},units={'disp2':'mm'},valid=True,
                             checksum_valid=True,received_at=clock.now-.1 if clock.fresh else clock.now-10.))
    def submit(fn,*args,**kwargs):
        future=Future()
        try:future.set_result(fn(*args,**kwargs))
        except Exception as exc:future.set_exception(exc)
        return future
    n=SimpleNamespace(live=GapState(123.),dialog=SimpleNamespace(poll=lambda:(False,None,None)),
        serial=UTMSerialClient('http://localhost:7861',get_json=get,post_json=clock.posts.append),
        worker=SimpleNamespace(submit=submit),serial_future=None,serial_enabled=True,
        serial_profile='',next_poll=0.,want_reconnect=False,next_reconnect=None,
        serial_reconnect_in_progress=False,serial_reconnect_error='',
        update_gap=lambda:None,publish_status=lambda:None,
        get_logger=lambda:SimpleNamespace(info=lambda msg:None,warning=lambda msg:None))
    def poll(at):
        clock.now=at;module.UTMSceneNode.poll_serial(n)
    return n,clock,poll


def test_stalled_utm_reconnects_once_per_minute_and_retains_gap(serial_node):
    n,c,poll=serial_node
    for at in (100.,100.1,159.9):poll(at)
    assert c.posts==[] and n.live.gap==123.
    poll(160.)
    assert c.posts==['/api/serial/profiles/qm/disconnect','/api/serial/profiles/qm/connect']
    for at in (160.01,160.1,219.9):poll(at)
    assert len(c.posts)==2 and n.live.gap==123.
    poll(220.)
    assert len(c.posts)==4 and n.live.gap==123.


def test_fresh_unchanged_gap_cancels_automatic_reconnect(serial_node):
    n,c,poll=serial_node
    poll(100.);poll(100.1);c.fresh=True
    poll(159.8);poll(159.9);poll(160.)
    for at in (220.,220.1,400.,400.1):poll(at)
    assert c.posts==[] and n.live.connected and n.live.gap==pytest.approx(121.2)


def test_timeout_preserves_only_an_unexpired_serial_sample(serial_node):
    n,c,poll=serial_node
    c.fresh=True
    poll(100.);poll(100.01)
    timed_out=Future()
    timed_out.set_exception(TimeoutError('timed out'))
    n.serial_future=timed_out
    poll(101.)
    assert n.live.connected and n.live.received_at==pytest.approx(99.9)
    n.serial_future=Future()
    poll(102.)
    assert not n.live.connected and n.live.gap==pytest.approx(121.2)


def test_explicit_disconnection_invalidates_a_fresh_sample(serial_node):
    n,c,poll=serial_node
    c.fresh=True
    poll(100.);poll(100.01)
    disconnected=Future()
    disconnected.set_result(dict(n.live.snapshot, state='disconnected'))
    n.serial_future=disconnected
    poll(100.1)
    assert not n.live.connected and n.live.received_at is None


def test_auto_reconnect_preserves_manual_mode_and_disabled_serial(serial_node):
    n,c,poll=serial_node;n.live.input_gap(80.,now=100.)
    for at in (100.,160.,220.):poll(at)
    assert c.posts==[] and n.live.gap==80. and n.live.mode=='manual'
    n.live.reconnect();n.serial_enabled=False
    for at in (300.,400.,500.):poll(at)
    assert c.posts==[]


def test_explicit_reconnect_is_immediate_and_delays_next_auto_attempt(serial_node):
    n,c,poll=serial_node;poll(100.)
    n.want_reconnect=True;poll(155.)
    assert len(c.posts)==2
    for at in (160.,160.1,214.9):poll(at)
    assert len(c.posts)==2
    poll(215.)
    assert len(c.posts)==4


def test_reconnect_error_survives_stale_reads_and_clears_on_fresh_data(serial_node):
    n,c,poll=serial_node
    def missing(_):
        raise RuntimeError('Saved device is unavailable or ambiguous')
    n.serial.post_json=missing
    for at in (100., 100.1, 160., 160.1, 160.2):poll(at)
    assert n.serial_reconnect_error=='Saved device is unavailable or ambiguous'
    assert n.live.gap==123. and not n.live.connected
    c.fresh=True
    poll(160.3);poll(160.4)
    assert n.live.connected and not n.serial_reconnect_error
