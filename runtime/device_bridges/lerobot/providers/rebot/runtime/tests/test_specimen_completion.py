"""Completion waits for verified scene cleanup and preserves held/recovery state."""
import threading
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
