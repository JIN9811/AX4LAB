"""Completion waits for verified scene cleanup and preserves held/recovery state."""
import threading
import time
import pytest
from types import SimpleNamespace as N

from moveit_msgs.msg import PlanningScene, CollisionObject, AttachedCollisionObject
from specimen_reset import SpecimenReset, SPECIMEN


class CompletionFixture(SpecimenReset):
    def __init__(self, tmp_path, scene):
        self.a = N(output=tmp_path)
        self.lock = threading.RLock()
        self.busy = self.moving = self.recovery_required = self.point_release_pending = False
        self.goal = None
        self.specimen_generation = 0
        self.tracking_epoch = "previous"
        self.pick_scene, self.pick_apply = 'get', 'apply'
        self.scene = scene
        self.reads = self.applies = self.publishes = 0
        self.events = []
        self.on_read = lambda: None
        self.reject_removal = False
        self.candidates = ['grasp']
        self.capture_frames = ['capture']
        self.fused = object()
        self.scene_points, self.scene_colors, self.scene_target = [[1], [2]], [[1], [2]], [True, False]
        self.prepared_continuations = {'next': object()}
        self.attached_visual = object()
        self.server = N(erase=lambda _: None, applyChanges=lambda: None)
        self.clock = 0.

    def state(self):
        return {'tracking': {}}, {}

    def clear_candidates(self):
        self.candidates.clear()

    def pick_service(self, client, request):
        if client == 'get':
            self.reads += 1
            self.on_read()
            self.clock += .25
            return N(scene=self.scene)
        self.applies += 1
        self.clock += .5
        if not self.reject_removal:
            self.scene = PlanningScene()
        return N(success=not self.reject_removal)

    def publish(self):
        self.publishes += 1
        self.clock += .125

    def log(self, event, **data):
        self.events.append((event, data))


def released_scene():
    scene = PlanningScene()
    scene.world.collision_objects = [CollisionObject(id=SPECIMEN)]
    return scene


def previously_held(tmp_path, opening):
    from rebot_vr_mock.gripper_width import open_position
    scene = PlanningScene()
    obj = AttachedCollisionObject(link_name="left_tcp")
    obj.object.id = SPECIMEN
    scene.robot_state.attached_collision_objects = [obj]
    node = CompletionFixture(tmp_path, scene)
    node.attached_visual = ('left_tcp', [], [])
    owner = dict(timestamp=time.time(), enabled=True, tracking=dict(left=False, right=False),
                 feedback_errors={}, fault="", released_sides=[], hold_requested=False,
                 teaching={}, recovery={}, raw={"left":[0.]*6+[opening], "right":[0.]*6+[open_position("right")]},
                 gripper_coordinates={"left":{"open_travel_rad":open_position("left")}})
    node.state = lambda: (owner,{})
    return node, owner


@pytest.mark.parametrize("opening", [0., 3.922, 7.0394])
def test_new_pick_after_detach_resets_tracking_at_any_jaw_position(tmp_path, opening):
    node, _ = previously_held(tmp_path, opening)
    node.scene = released_scene()
    (tmp_path/"tracking.enabled").touch()
    reply = node.prepare_pick(None,N(success=False))
    assert reply.success,reply.message
    assert not node.scene.robot_state.attached_collision_objects
    assert node.attached_visual is None and not node.candidates
    assert (tmp_path/"tracking.enabled").exists()
    assert node.specimen_tracking()["state"] == "searching"
    assert node.specimen_tracking()["epoch"]


@pytest.mark.parametrize("case",["grasp","open","stale","moving","recovery","unknown","pending","other_payload"])
def test_new_pick_never_drops_an_unconfirmed_load(tmp_path,case):
    from rebot_vr_mock.gripper_width import open_position
    node, owner = previously_held(tmp_path, 5.026 if case=="grasp" else open_position("left"))
    if case=="stale": owner["timestamp"]-=10.
    if case=="moving": owner["tracking"]["left"]=True
    if case=="recovery": node.recovery_required=True
    if case=="unknown": owner["raw"]["left"][6]=float("nan")
    if case=="pending": node.point_release_pending=True
    if case=="other_payload":
        extra=AttachedCollisionObject(link_name="right_tcp")
        extra.object.id="other_payload"
        node.scene.robot_state.attached_collision_objects.append(extra)
    reply = node.prepare_pick(None,N(success=False))
    assert not reply.success and reply.message
    assert not node.applies and node.candidates and node.attached_visual
    assert not node.busy


def empty_run(node, token):
    from rcl_interfaces.srv import SetParametersAtomically as Service
    from rclpy.parameter import Parameter
    request = Service.Request(parameters=[Parameter("empty_pick", value=token).to_parameter_msg()])
    return node.prepare_empty_pick(request, Service.Response()).result


def attached_record(node):
    from specimen_scene_cache import SpecimenSceneCache
    node.specimen_cache = SpecimenSceneCache()
    node.specimen_cache_lock = threading.RLock()
    node.specimen_cache.apply(node.scene)
    node.specimen_link = 'left_tcp'
    node.tracking_epoch = '123'
    return node.specimen_tracking()['attachment']


@pytest.mark.parametrize("jaw", [0., 3.922, 7.039])
def test_empty_hand_run_detaches_only_task_object_without_gripper_commands(tmp_path, jaw):
    node,owner = previously_held(tmp_path,jaw)
    token = attached_record(node)
    result = empty_run(node,token)
    assert result.successful, result.reason
    assert node.applies == 2 and node.reads == 2
    assert not node.attached_visual and not node.candidates and not node.busy
    assert node.specimen_tracking()['state'] == 'disabled'
    assert owner['raw']['left'][6] == jaw
    assert not empty_run(node,token).successful
    assert node.applies == 2


@pytest.mark.parametrize("case", ["new", "geometry", "arm", "lost", "recovery", "route", "moving", "foreign", "malformed", "teaching"])
def test_empty_hand_run_cannot_erase_changed_or_reserved_specimen(tmp_path,case):
    node,owner = previously_held(tmp_path,3.922)
    token = attached_record(node)
    attached = node.scene.robot_state.attached_collision_objects[0]
    if case == "new": node.specimen_generation += 1
    if case == "geometry": attached.object.pose.position.x += .1
    if case == "arm": attached.link_name = 'right_tcp'
    if case == "lost": node.scene = PlanningScene()
    if case == "recovery": node.recovery_required = True
    if case == "route": node.route_lease_token = 'reserved'
    if case == "moving": owner["tracking"]["left"] = True
    if case == "teaching": owner["teaching"]["left"] = {"phase":"FREE"}
    if case == "foreign":
        other = AttachedCollisionObject(link_name="right_tcp")
        other.object.id = 'other'
        node.scene.robot_state.attached_collision_objects.append(other)
    if case == "malformed": token = 'bad'
    assert not empty_run(node,token).successful
    assert node.applies == 0 and node.attached_visual and not node.busy


def test_held_completion_keeps_tracking_until_release_and_cleanup(tmp_path):
    node,_=previously_held(tmp_path,5.042)
    (tmp_path/"tracking.enabled").touch()
    assert node.complete_specimen(None,N(success=False)).success
    held=node.specimen_tracking()
    assert (held["state"],held["link"])==("held","left_tcp")
    node.scene=released_scene()
    assert node.complete_specimen(None,N(success=False)).success
    fresh=node.specimen_tracking()
    assert fresh["state"]=="searching" and fresh["link"] is None
    assert fresh["epoch"]!=held["epoch"]


def test_even_fully_open_cannot_prove_a_tracked_payload_was_released(tmp_path):
    from rebot_vr_mock.gripper_width import open_position
    node,_=previously_held(tmp_path,open_position("left"))
    assert node.complete_specimen(None,N(success=False)).success
    assert node.scene.robot_state.attached_collision_objects
    assert node.specimen_tracking()["state"]=="held"
    assert not node.applies


def test_operator_cleared_interrupted_grasp_can_restart_without_opening(tmp_path):
    node, owner = previously_held(tmp_path, 3.922)
    node.stop_event = threading.Event()
    assert node.reset_specimen_service(None, N(success=False)).success
    assert node.prepare_pick(None, N(success=False)).success
    assert not node.scene.robot_state.attached_collision_objects
    assert node.specimen_tracking()["link"] is None
    assert owner["raw"]["left"][6] == 3.922


def test_d555_observation_requires_current_epoch_and_valid_surface(tmp_path):
    import json
    node=CompletionFixture(tmp_path,PlanningScene())
    node.attached_visual=None
    (tmp_path/"tracking.enabled").touch()
    surface=dict(searchable=True,points=22,target_center_m=[-.28,.01,.104])
    report=dict(specimen_epoch="previous",timestamp=time.time(),frame="world",surfaces={"utm_platen":surface})
    path=tmp_path/"tracking-surfaces.json"
    path.write_text(json.dumps(report))
    assert node.specimen_tracking()["targets"]["utm_platen"]==[-.28,.01,.104]
    assert node.complete_specimen(None,N(success=False)).success
    assert not node.specimen_tracking().get("targets")
    report.update(specimen_epoch=node.tracking_epoch,timestamp=time.time()-20)
    path.write_text(json.dumps(report))
    assert not node.specimen_tracking().get("targets")
    surface["searchable"]=False
    report["timestamp"]=time.time()
    path.write_text(json.dumps(report))
    assert not node.specimen_tracking().get("targets")


def test_completion_cannot_acknowledge_before_scene_removal_is_verified(tmp_path):
    node = CompletionFixture(tmp_path, released_scene())
    verifying, finish_verification = threading.Event(), threading.Event()
    def read():
        if node.reads == 2:
            verifying.set()
            assert finish_verification.wait(2.)
    node.on_read = read
    response = N(success=False)
    thread = threading.Thread(target=node.complete_specimen, args=(None, response))
    thread.start()
    try:
        assert verifying.wait(2.)
        assert not response.success
        assert node.busy
        assert node.candidates == ['grasp']
        assert node.publishes == 0
        # A second completion must not replace the first request's timer or
        # clear its busy claim while its authoritative verification is pending.
        rejected = node.complete_specimen(None, N(success=False))
        assert not rejected.success
        assert node.busy
    finally:
        finish_verification.set()
        thread.join(2.)
    assert not thread.is_alive()
    assert response.success
    assert node.candidates == []
    assert not node.busy
    assert not hasattr(node, '_specimen_cleanup_timing')
    assert [data['outcome'] for event, data in node.events
            if event == 'SPECIMEN_CLEANUP_TIMING'] == ['error', 'cleared']


def test_completion_failure_keeps_retry_state_and_reports_failed_phase(tmp_path):
    node = CompletionFixture(tmp_path, released_scene())
    node.reject_removal = True
    response = node.complete_specimen(None, N(success=False))
    assert not response.success
    assert 'removal rejected' in response.message
    assert node.candidates == ['grasp']
    assert node.capture_frames == ['capture']
    assert node.prepared_continuations.keys() == {'next'}
    assert node.publishes == 0
    assert not node.busy
    diagnostics = [data for event, data in node.events if event == 'SPECIMEN_CLEANUP_TIMING']
    assert diagnostics[-1]['outcome'] == 'error'
    assert diagnostics[-1]['failed_phase'] == 'world_remove'


def test_completion_timing_separates_scene_service_and_display_work(tmp_path, monkeypatch):
    import specimen_cleanup_timing
    node = CompletionFixture(tmp_path, released_scene())
    monkeypatch.setattr(specimen_cleanup_timing.time, 'monotonic', lambda: node.clock)
    response = node.complete_specimen(None, N(success=False))
    assert response.success
    diagnostics = [data for event, data in node.events if event == 'SPECIMEN_CLEANUP_TIMING']
    assert len(diagnostics) == 1
    report = diagnostics[0]
    assert report['outcome'] == 'cleared'
    assert report['phase_s']['scene_read'] == .25
    assert report['phase_s']['world_remove'] == .5
    assert report['phase_s']['scene_verify'] == .25
    assert report['phase_s']['publish'] == .125
    assert report['total_s'] == 1.125


def test_repeated_completion_is_verified_without_reapplying_remove(tmp_path):
    node = CompletionFixture(tmp_path, released_scene())
    assert node.complete_specimen(None, N(success=False)).success
    assert node.complete_specimen(None, N(success=False)).success
    assert node.reads == 3
    assert node.applies == 1
    assert node.scene_points == [[2]]
    assert node.scene_target == [False]
    assert not node.prepared_continuations


def test_completion_waits_for_tracking_to_clear_before_removing_scene_object(tmp_path):
    node = CompletionFixture(tmp_path, released_scene())
    tracking = iter((True, True, False))
    def state():
        assert not node.reads and not node.applies
        return {'tracking': {'left': next(tracking), 'right': False}}, {}
    node.state = state
    reply = node.complete_specimen(None, N(success=False))
    assert reply.success, reply.message
    assert node.reads == 2 and node.applies == 1 and not node.busy


@pytest.mark.parametrize('preparing', [False, True])
def test_tracking_does_not_permit_scene_cleanup(tmp_path, preparing):
    node = CompletionFixture(tmp_path, released_scene())
    calls = []
    def state():
        calls.append(True)
        return {'tracking': {'left': False, 'right': True}}, {}
    node.state = state
    reply = node.complete_specimen(None, N(success=False), preparing=preparing)
    assert not reply.success and 'Stop active motion' in reply.message
    assert not node.reads and not node.applies and not node.busy
    if preparing:
        assert len(calls) == 1


def test_held_completion_retains_visuals_and_continuation(tmp_path):
    scene = PlanningScene()
    attached = AttachedCollisionObject(link_name='right_tcp')
    attached.object.id = SPECIMEN
    scene.robot_state.attached_collision_objects = [attached]
    node = CompletionFixture(tmp_path, scene)
    visual = node.attached_visual
    response = node.complete_specimen(None, N(success=False))
    assert response.success
    assert 'Held specimen retained' == response.message
    assert node.applies == 0
    assert node.attached_visual is visual
    assert node.prepared_continuations.keys() == {'next'}
    diagnostics = [data for event, data in node.events if event == 'SPECIMEN_CLEANUP_TIMING']
    assert diagnostics[-1]['outcome'] == 'retained'


def test_failed_diagnostics_do_not_change_verified_completion(tmp_path):
    node = CompletionFixture(tmp_path, released_scene())
    def failed_log(*args, **kwargs):
        raise OSError('diagnostic disk unavailable')
    node.log = failed_log
    assert node.complete_specimen(None, N(success=False)).success
    assert node.scene.world.collision_objects == []


def test_successful_remove_ack_without_verified_absence_cannot_clear_retry_state(tmp_path):
    node = CompletionFixture(tmp_path, released_scene())
    def still_present():
        if node.reads == 2:
            node.scene = released_scene()
    node.on_read = still_present
    response = node.complete_specimen(None, N(success=False))
    assert not response.success
    assert 'remains in planning scene' in response.message
    assert node.candidates == ['grasp']
    assert node.prepared_continuations.keys() == {'next'}
    assert node.publishes == 0
    assert not node.busy
    assert not hasattr(node, '_specimen_cleanup_timing')
    diagnostics = [data for event, data in node.events if event == 'SPECIMEN_CLEANUP_TIMING']
    assert diagnostics[-1]['failed_phase'] == 'scene_verify'
