"""Focused coverage for selecting a complete arm route before any execution."""
import sys
from pathlib import Path
from types import SimpleNamespace
import threading
import time

import numpy as np
import pytest

pytest.importorskip('rclpy')
pytest.importorskip('moveit_msgs')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

import mtc_transfer as transfer
from rebot_tasks.mtc_spec import encode_spec
from rebot_vr_mock.grasp_search import Region
from rebot_vr_mock.point_place import placement_targets
from utm_specimen_faces import recorded_specimen_geometry, specimen_face_candidates


@pytest.mark.parametrize('side', ['right','left'])
@pytest.mark.parametrize('first', ['route','contact'])
def test_infer_and_solve_from_frozen_view_while_clearing(monkeypatch,tmp_path,side,first):
    from concurrent.futures import Future
    from moveit_msgs.msg import RobotState
    from rebot_vr_mock.grasp_search import Region
    import mtc_contact
    import mtc_printer_pick as pickup
    NS = SimpleNamespace
    home = Future()
    moving, returned, planned = (threading.Event() for _ in range(3))
    key = side+'_joint1'
    current = {f'{side}_joint{i}': .3 for i in range(1, 7)}
    initial = RobotState()
    initial.joint_state.name,initial.joint_state.position = list(current),list(current.values())
    scene = NS(robot_state=initial)
    def retain(state):
        assert not moving.is_set()
        state.joint_state.position[0] = .301
        return state
    def log(event,**kw):
        if event == 'MTC_PICK_ROUTE_READY':
            planned.set()
        elif event == 'MTC_PRINTER_PICK_PLANNED':
            assert returned.is_set() and planned.is_set()
    node = NS(side=side,stop_event=threading.Event(),state=lambda _: (None,current.copy()),
              route_scene=lambda:scene,pick_live_start=retain,specimen_world=np.eye(4),
              pick_object=NS(primitives=[NS(dimensions=[.05]*3)]),log=log,publish=lambda:None)
    printer = 'printer_'+side
    view = NS(region=Region(.8,.3,0.,.256,surface=printer,z=.3),revision=1,bed_revision=1)
    def infer(*args):
        # Inference starts without waiting for the pending return plan.
        home.set_result(None)
        assert moving.wait(2)
        return None,[dict(index=0)],[(0,np.eye(4),False,.08)],100
    def stroke(*args):
        current[key] = 1.
        moving.set()
        if first=='route':
            assert planned.wait(2)
        current[key] = .3
        node.pick_held = (time.monotonic(), {**current, key: .301})
        returned.set()
    def solve(*args,scene_override,**kw):
        assert scene_override.robot_state.joint_state.position[0] == .301
        assert scene.robot_state.joint_state.position[0] == .3
        if first=='contact':
            assert returned.wait(2)
        return 0,list(pickup.ARM_STAGES),dict(arm_stages=pickup.ARM_STAGES,mtc_graph={})
    def continuation(*args):
        if first=='route':
            assert current[key] == 1.
    monkeypatch.setattr(mtc_contact,'stroke',stroke)
    monkeypatch.setattr(pickup,'_checked_layout',lambda *a:{})
    monkeypatch.setattr(pickup,'_printer',lambda *a:(np.eye(4),None))
    monkeypatch.setattr(pickup,'environment_snapshot',lambda *a:())
    monkeypatch.setattr(pickup,'graspnet_observation',infer)
    monkeypatch.setattr(pickup,'prepare_continuation',continuation)
    monkeypatch.setattr(pickup,'plan_segments',solve)
    pickup.specimen_route(node,NS(printer=printer),view,None,(1.,1.),
                          capture=(tmp_path,dict(time=time.time(),joints=current.copy())),physical=True,
                          continuation={},home_pending=home,during=dict(kind='ForceControlledMove',params={}))
    assert returned.is_set() and planned.is_set()


def test_standalone_contact_ros_dispatch():
    from rclpy.parameter import Parameter
    from rebot_tasks.contact import STROKE, encode_contact
    from rebot_tasks.contact_examples import bed_clear
    p = bed_clear('right')['root']['params']
    args = dict(project_id='bed-clear-right', revision=1, node_id='sweep', operation='run',
                source='printer_right', destination=STROKE, side='right', mtc_spec=encode_contact(STROKE,p))
    job = transfer.transfer_parameters([Parameter(k,value=v).to_parameter_msg() for k,v in args.items()])
    assert job['contact'] == p


def test_long_active_plan_keeps_fresh_capture_but_still_checks_current_joints(monkeypatch):
    clock = [105.]
    monkeypatch.setattr(transfer.time, 'time', lambda: clock[0])
    actual = {'left_joint2': .3, 'right_joint2': .4}
    reference = actual.copy()
    node = SimpleNamespace(stop_event=threading.Event(), state=lambda _: (None, actual))
    meta = {'time': 100.}
    started = clock[0]
    assert transfer.confirm_start(node, meta, reference, physical=True) == reference
    clock[0] = 300.
    assert transfer.confirm_start(node, meta, reference, physical=True,
                                  planning_started_at=started) == reference
    actual['left_joint2'] += .1
    with pytest.raises(RuntimeError, match='arm moved'):
        transfer.confirm_start(node, meta, reference, physical=True, planning_started_at=started)
    actual.update(reference)
    node.stop_event.set()
    with pytest.raises(RuntimeError, match='canceled'):
        transfer.confirm_start(node, meta, reference, physical=True, planning_started_at=started)


@pytest.mark.parametrize('side,other', [('left', 'right'), ('right', 'left')])
def test_sweep_return_uses_frozen_command_only_on_the_moving_arm(side, other):
    goal = {f'{side}_joint{i}': 0. for i in range(1, 7)}
    joint = f'{side}_joint1'
    goal[joint] = -.508
    original = {**goal, joint: -.5013135, f'{other}_joint2': 0.}
    actual = {**original, joint: -.5288}
    held = goal.copy()
    node = SimpleNamespace(side=side, stop_event=threading.Event(), state=lambda _: (None, actual),
                           pick_held=(time.monotonic(), held), log=lambda *a, **kw: None)
    def check():
        return transfer.confirm_start(node, {'time': time.time()}, original, physical=True, contact_return=goal)
    assert check() == actual
    actual[joint] = goal[joint] + np.deg2rad(5.)
    assert check() == actual
    actual[joint] += .0001
    with pytest.raises(RuntimeError, match='Contact return'):
        check()
    actual[joint] = goal[joint]
    held[joint] += .01
    with pytest.raises(RuntimeError, match='Contact return'):
        check()
    held.update(goal)
    actual[f'{other}_joint2'] += .03
    with pytest.raises(RuntimeError, match='arm moved'):
        check()


@pytest.mark.parametrize('started', [None, 299., 301.])
def test_old_capture_cannot_start_a_new_plan(monkeypatch, started):
    monkeypatch.setattr(transfer.time, 'time', lambda: 300.)
    node = SimpleNamespace(stop_event=threading.Event(), state=lambda _: (None, {'left_joint2': .3}))
    with pytest.raises(RuntimeError, match='capture expired'):
        transfer.confirm_start(node, {'time':100.}, {'left_joint2':.3}, physical=True,
                               planning_started_at=started)


@pytest.mark.parametrize('grip_shift', [0., .2, -.2])
def test_recorded_transfer_only_settles_at_capture_release_and_final_home(monkeypatch, tmp_path, grip_shift):
    from trajectory_msgs.msg import JointTrajectory
    calls = []
    feedback = {'raw': {'right':[0.]*6+[9.]}}
    node = SimpleNamespace(
        a=SimpleNamespace(output=tmp_path, grasp_backend='graspnet'), side='right',
        route_lease_token='route', mtc_transfer={'job_id':'test'}, run_dir=tmp_path,
        pick_check=lambda: (feedback, {'right_gripper_joint1':.04}),
        pick_world_object=lambda **_: None,
        pick_gripper=lambda opening: calls.append(('gripper', opening)) or True,
        pick_attach_object=lambda **_: None,
        release_point_scene=lambda *_: calls.append(('detach',)),
        route_scene=lambda: None, publish=lambda: None, specimen_world=np.eye(4), tcp_camera=np.eye(4),
    )
    def run_trajectory(trajectory, *, check, settle=True):
        if trajectory.name == 'lift':
            feedback['raw']['right'][6] += grip_shift
        check()
        calls.append((trajectory.name, settle))
    node.pick_run_trajectory = run_trajectory
    monkeypatch.setattr(transfer, 'validate_support_scene', lambda *_: None)
    import grasp_overhead
    monkeypatch.setattr(grasp_overhead, 'verify_wrist_target', lambda *_, **__: calls.append(('verify wrist',)))
    monkeypatch.setattr(grasp_overhead, 'open_jaw_aperture', lambda *_: object())
    monkeypatch.setattr(grasp_overhead, 'check_between_fingers', lambda *_, **__: calls.append(('verify fingers',)))
    route = {name: SimpleNamespace(name=name, joint_trajectory=JointTrajectory())
             for name in ('pregrasp', 'grasp', 'lift', 'carry', 'hover', 'place', 'retreat', 'home')}
    place = dict(attachment=object(), closed_jaw=.03, point=np.zeros(3), release_scene=object())
    transfer.execute_transfer(node, place, route, SimpleNamespace(surface='utm_platen'),
                              lambda **kw: calls.append(('check support',)) if kw else None, recorded=True)
    assert calls == [('pregrasp', True), ('grasp', True),
                     ('gripper', False), ('lift', False), ('carry', False), ('hover', False),
                     ('check support',), ('place', True), ('gripper', True), ('detach',),
                     ('retreat', False), ('home', True)]


def test_motion_only_transition_still_checks_before_and_after_moveit(monkeypatch):
    import grasp_pick
    calls = []
    def check():
        calls.append('health')
    def action(node, trajectory, unchanged, **kw):
        assert kw['check'] is check
        calls.append(('MoveIt including physical terminal confirmation', trajectory, unchanged))
    monkeypatch.setattr(grasp_pick.moveit_motion, 'execute_trajectory', action)
    node = SimpleNamespace(pick_check=check, pick_right={'left_joint1': 0.},
                           settle=lambda *_: calls.append('settle'))
    grasp_pick.PickMixin.pick_run_trajectory(node, 'carry', settle=False)
    assert calls == ['health', ('MoveIt including physical terminal confirmation', 'carry', node.pick_right), 'health']


def test_fresh_empty_scene_clears_previous_payload_flag():
    from grasp_pick import PickMixin
    from moveit_msgs.msg import PlanningScene
    node = SimpleNamespace(scene_has_payload=True, pick_scene=None,
                           pick_service=lambda *_: SimpleNamespace(scene=PlanningScene()))
    PickMixin.assert_scan_empty(node)
    assert node.scene_has_payload is False


def test_registered_support_limits_release_footprint_and_level():
    printer = Region(.92, -.61, .8, .125, surface='printer_right', z=.418, depth=.2)
    box = np.eye(4)
    point = [printer.x, printer.y, printer.z]
    plan = placement_targets(np.eye(4), box, [.05, .06, .05], point, .5, support=printer)
    assert plan['object_settled'][2, 3] == pytest.approx(.443)
    assert plan['object_final'][2, 3] == pytest.approx(.4435)
    with pytest.raises(ValueError, match='footprint'):
        placement_targets(np.eye(4), box, [.15, .06, .05], point, .5, support=printer)


@pytest.mark.parametrize(('side', 'placement_y'), (('right', 0.), ('left', .020)))
def test_recorded_utm_specimen_keeps_observed_pose_and_verified_envelope(side, placement_y):
    box = np.eye(4)
    box[:3, 3] = [.220, .007, .024]
    original = box.copy()
    source = Region(.2725, 0., 0., .545, surface='table', depth=.9)
    platen = Region(-.285, .010, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.367)
    located, dimensions = recorded_specimen_geometry(box, [.0608, .0542, .0484], source.z)
    np.testing.assert_allclose(box, original)
    np.testing.assert_allclose(located[:2], original[:2])
    assert located[2, 3] == pytest.approx(.025)
    assert dimensions.tolist() == [.051, .051, .05]
    choices, targets = specimen_face_candidates(located, dimensions, source, platen, .05, side=side, limit=1)
    assert len(choices) == 1
    assert targets[0]['point'] == pytest.approx([-.310, placement_y, .085])
    assert targets[0]['object_settled'][:3, 3] == pytest.approx([-.310, placement_y, .110])
    assert targets[0]['pitch_deg'] == 30
    with pytest.raises(ValueError, match='recorded 50 mm'):
        recorded_specimen_geometry(box, [.08, .05, .05], source.z)


def test_wrist_view_can_aim_at_a_detected_specimen_near_the_table_edge():
    source = Region(.2725, 0., 0., .545, surface='table', depth=.9)
    view = transfer.table_observation_region(source, [.094, .049, .042])
    assert (view.x, view.y, view.z) == pytest.approx((.094, .049, 0.))
    assert view.surface == 'table'
    assert source.contains_xy([view.x, view.y])


@pytest.mark.parametrize('side', ('left', 'right', 'auto'))
def test_recorded_utm_profile_allows_both_arms_and_auto(side):
    spec = {'grasp_profile': transfer.FACE_GRASP_PROFILE}
    assert transfer.transfer_profile(spec, side, 'table', 'utm_platen') == transfer.FACE_GRASP_PROFILE


def make_worker(monkeypatch, tmp_path):
    source = Region(.35, -.2, 0., .5, surface='table')
    destination = Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.367)
    joints = {'left_joint1': 0., **{f'right_joint{i}': 0. for i in range(1, 7)}}
    frames = {side+'_base_link': np.eye(4) for side in ('left', 'right')}
    frames['left_base_link'][1,3] = .26
    frames['right_base_link'][1,3] = -.26
    monkeypatch.setattr(transfer, 'fk', lambda *_: frames)
    monkeypatch.setattr(transfer, 'verify_grasp_path', lambda *_, **__: None)
    monkeypatch.setattr(transfer, 'validate_support_scene', lambda *_: None)
    monkeypatch.setattr(transfer, 'environment_snapshot', lambda _: 'same')
    monkeypatch.setattr(transfer, 'rviz_planning_scaling', lambda: (.6, .4), raising=False)
    monkeypatch.setattr(transfer, 'transfer_candidates', lambda *_, **__: (
        [{'index': 1}], {1: {'target': np.eye(4), 'point': np.array([destination.x, destination.y, destination.z]),
                            'candidate': 1, 'dimensions': np.array([.05]*3),
                            'xy_error_deg': 0., 'object_settled': np.eye(4)}}))
    node = SimpleNamespace(model=None, region=source, surface_revision=39, a=SimpleNamespace(output=tmp_path), candidates=[],
        specimen_world=np.eye(4),
        log=lambda *_, **__: None, publish=lambda: None, stop_event=threading.Event(),
        read_search_surface=lambda _: (destination, 39), require_current_surface=lambda: None,
        wait_wrist_ready=lambda: None,
        route_scene=lambda: SimpleNamespace(robot_state=object()), pick_live_start=lambda v:v,
        state=lambda _: ({'released_sides':[]}, joints), assert_scan_empty=lambda: None,
        pick_world_object=lambda **_: object(), infer_fused=lambda **_: None)

    def select_arm(side):
        node.side = side
        node.other = 'left' if side == 'right' else 'right'

    def capture(*_, **__):
        node.candidates = [object()]
        node.capture_frames.append({'meta': {'time':time.time(), 'joints':joints, 'side': node.side,
            'serial': ('262622274935' if node.side == 'left' else '262422272015')}})

    def unexpected(*_, **__):
        pytest.fail('Physical dispatch started without a successful complete plan')

    node.select_arm, node.capture, node.route_lease = select_arm, capture, unexpected
    return node


def test_auto_uses_arm_with_full_mtc_plan(monkeypatch, tmp_path):
    node = make_worker(monkeypatch, tmp_path)
    attempts = []
    graph = {'schema': 'rebot.mtc.transfer-graph.v1', 'arm': 'left', 'candidate': 1}

    def solve(node, phase, **request):
        assert phase == 'transfer' and request['source_support']['id'] == 'table_top'
        assert request['destination_support']['id'] == 'qm100t_fixed'
        attempts.append(node.side)
        if node.side == 'right':
            raise RuntimeError('No collision-free placement')
        return 1, [None]*6, {'mtc_graph': {**graph, 'arm': node.side}}

    monkeypatch.setattr(transfer, 'plan_segments', solve)
    job = dict(side='auto', operation='plan', source='table', destination='utm_platen', job_id='preview')
    transfer.run_transfer(node, job)
    assert attempts == ['right', 'left']
    assert job['assigned_side'] == 'left' and node.phase == 'PLANNED'
    assert job['mtc_graph'] == graph


def test_recorded_transfer_uses_live_wrist_geometry_before_solving_the_pick_route(monkeypatch, tmp_path):
    node = make_worker(monkeypatch, tmp_path)
    (tmp_path/'tracking.enabled').touch()
    _, joints = node.state(True)
    overhead = {'time':time.time(), 'joints':joints, 'world_center':[.22, 0., .03]}
    calls = []
    monkeypatch.setattr(transfer, 'capture_table', lambda *_, **kwargs: calls.append(('overhead', kwargs)) or overhead)
    def observe(node, center, lease, scaling, index):
        assert list(center) == overhead['world_center']
        assert scaling == (.6, .4)
        lease.callback(node.finish_route_lease)
        calls.append(('wrist',))
        return {'time': time.time(), 'joints': joints}
    monkeypatch.setattr(transfer, 'observe_transfer_wrist', observe)
    monkeypatch.setattr(transfer, 'validate_spec', lambda *_, **__: None)
    monkeypatch.setattr(transfer, 'planned_arm_targets', lambda *_, **__: transfer.FACE_ARM_TARGETS)
    paths = {target: object() for target in transfer.FACE_ARM_TARGETS}
    def solve(_node, phase, **request):
        assert phase == 'transfer'
        assert (request['joint_velocity_scale'], request['joint_acceleration_scale']) == (.6, .4)
        assert (request['cartesian_velocity_scale'], request['cartesian_acceleration_scale']) == (.6, .4)
        calls.append(('plan',))
        return 1, list(paths.values()), {}
    monkeypatch.setattr(transfer, 'plan_segments', solve)
    monkeypatch.setattr(transfer, 'supported_release_scene', lambda scene: scene)
    node.pick_world_object = lambda **_: SimpleNamespace(world=SimpleNamespace(collision_objects=[SimpleNamespace()]))
    monkeypatch.setattr(transfer, 'prepare_recorded_grasp', lambda *_: None, raising=False)
    monkeypatch.setattr(transfer, 'execute_transfer',
                        lambda _node, _placement, route, *_, **__: calls.append(('run', route)))
    monkeypatch.setattr(transfer, 'TransferCamera', lambda *_: transfer.nullcontext())
    node.run_dir = tmp_path
    node.route_lease = lambda _: None
    node.finish_route_lease = lambda: None
    transfer.run_transfer(node, dict(side='right', operation='run', source='table', destination='utm_platen',
                                     job_id='run', mtc={'grasp_profile':transfer.FACE_GRASP_PROFILE}))
    assert calls == [('overhead', {'infer': False}), ('wrist',), ('plan',), ('run', paths)]


@pytest.mark.parametrize("error", [RuntimeError, LookupError, ArithmeticError])
def test_auto_releases_first_arm_and_returns_it_home_before_trying_second(monkeypatch, tmp_path, error):
    node = make_worker(monkeypatch, tmp_path)
    node.moving = False
    (tmp_path/'tracking.enabled').touch()
    _, joints = node.state(True)
    calls = []
    node.route_lease_token = None
    node.go_home = lambda command: calls.append(command)
    node.infer_fused = lambda **_: setattr(node, 'candidates', [object()])
    monkeypatch.setattr(transfer, 'capture_table', lambda *_, infer: {
        'time':time.time(), 'joints':joints, 'world_center':[.22, -.1, .03]})

    def observe(node, _center, lease, _scaling, _index):
        assert node.route_lease_token is None
        node.route_lease_token = node.side
        calls.append(('observe', node.side))
        def release(side=node.side):
            calls.append(('release', side))
            node.route_lease_token = None
        lease.callback(release)
        return {'time':time.time(), 'joints':joints}

    def solve(node, phase, **_):
        calls.append((phase, node.side))
        if node.side == 'right':
            raise error('No collision-free placement')
        return 1, [None]*6, {}

    monkeypatch.setattr(transfer, 'observe_transfer_wrist', observe)
    monkeypatch.setattr(transfer, 'plan_segments', solve)
    monkeypatch.setattr(transfer, 'execute_transfer', lambda node, *_, **__: calls.append(('execute', node.side)))
    job = dict(side='auto', operation='run', source='table', destination='utm_platen', job_id='run')
    transfer.run_transfer(node, job)
    assert job['assigned_side'] == 'left'
    assert calls == [
        ('observe', 'right'), ('transfer', 'right'), ('release', 'right'), 'home_right',
        ('observe', 'left'), ('transfer', 'left'), ('execute', 'left'), ('release', 'left')
    ]


def test_transfer_rejects_overhead_frame_as_grasp_input(monkeypatch, tmp_path):
    node = make_worker(monkeypatch, tmp_path)
    node.select_arm('left')
    node.capture = lambda *_args, **_kwargs: node.capture_frames.append({
        'meta': {'side':'left', 'serial':'262522301213'}
    })
    with pytest.raises(RuntimeError, match='left D405'):
        transfer.capture_transfer_wrist(node, 0)


def test_auto_skips_unavailable_wrist_before_any_observation_move(monkeypatch, tmp_path):
    node = make_worker(monkeypatch, tmp_path)
    (tmp_path/'tracking.enabled').touch()
    calls = []
    _, joints = node.state(True)
    monkeypatch.setattr(transfer, 'capture_table', lambda *_, **__: {
        'time':time.time(), 'joints':joints, 'world_center':[.22, -.1, .03]})

    def ready():
        calls.append(('camera', node.side))
        raise RuntimeError(f'D405 {node.side} unavailable')

    node.wait_wrist_ready = ready
    monkeypatch.setattr(transfer, 'observe_transfer_wrist', lambda *_: pytest.fail('Observation move with unavailable D405'))
    with pytest.raises(RuntimeError, match='D405 right unavailable; left: D405 left unavailable'):
        transfer.run_transfer(node, dict(side='auto', operation='run', source='table',
                                         destination='utm_platen', job_id='run'))
    assert calls == [('camera', 'right'), ('camera', 'left')]


def test_failed_full_route_keeps_motion_path_unreached(monkeypatch, tmp_path):
    node = make_worker(monkeypatch, tmp_path)

    def fail(*_, **__):
        raise RuntimeError('No complete route')

    monkeypatch.setattr(transfer, 'plan_segments', fail)
    job = dict(side='auto', operation='run', source='table', destination='utm_platen', job_id='run')
    with pytest.raises(RuntimeError, match='right: No complete route; left: No complete route'):
        transfer.run_transfer(node, job)
    assert 'assigned_side' not in job
    assert 'mtc_graph' not in job


@pytest.mark.parametrize('last_scene', ('new', 'changed_again'))
def test_scene_change_replans_from_same_wrist_capture_before_execution(monkeypatch, tmp_path, last_scene):
    node = make_worker(monkeypatch, tmp_path)
    calls = []
    scenes = iter([None, 'old', 'new', last_scene])
    node.route_scene = lambda: SimpleNamespace(robot_state=object(), revision=next(scenes))
    node.route_lease_token = None
    node.route_lease = lambda op: calls.append(op)
    node.finish_route_lease = lambda: calls.append('release')
    node.moving = node.point_release_pending = False
    node.scene_has_payload = False
    monkeypatch.setattr(transfer, 'environment_snapshot', lambda scene: scene.revision)
    def solve(node, phase, **request):
        revision = request['scene_override'].revision
        calls.append(('plan', revision))
        return 1, [revision]*len(transfer.ARM_TARGETS), {}
    monkeypatch.setattr(transfer, 'plan_segments', solve)
    monkeypatch.setattr(transfer, 'execute_transfer',
                        lambda node, selected, path, *_, **__: calls.append(('execute', path['pregrasp'])))
    job = dict(side='right', operation='run', source='table', destination='utm_platen', job_id='run')
    expected = [('plan', 'old'), 'claim', ('plan', 'new')]
    if last_scene == 'new':
        transfer.run_transfer(node, job)
        expected.append(('execute', 'new'))
    else:
        with pytest.raises(RuntimeError, match='Collision environment changed again'):
            transfer.run_transfer(node, job)
    assert calls == [*expected, 'release']
    assert len(node.capture_frames) == 1


def test_authored_preview_passes_order_to_native_planner_and_reports_the_winner(monkeypatch, tmp_path):
    node = make_worker(monkeypatch, tmp_path)
    spec = {'strategy': 'alternatives', 'branches': [{'id': 'studio-branch', 'name': '검증 경로', 'stages': [
        {'id': 'test-pre', 'name': '접근 준비', 'target': 'pregrasp', 'solver': 'cartesian'},
    ]}]}
    graph = {'arm': 'right', 'candidate': 1, 'stages': [
        {'id': 'studio-branch', 'type': 'SerialContainer', 'parent': 'fallbacks'},
        {'id': 'test-pre', 'type': 'MoveTo', 'parent': 'studio-branch'},
    ]}

    def solve(node, phase, **request):
        assert phase == 'transfer' and request['mtc'] == spec
        return 1, [None], {'arm_stages': ['pregrasp'], 'mtc_graph': graph}

    monkeypatch.setattr(transfer, 'plan_segments', solve)
    job = dict(side='right', operation='plan', source='table', destination='utm_platen', job_id='preview', mtc=spec)
    transfer.run_transfer(node, job)
    assert job['mtc_graph'] == graph and node.phase == 'PLANNED'
    with pytest.raises(ValueError, match='Plan only'):
        transfer.run_transfer(node, {**job, 'operation': 'run'})
    with pytest.raises(RuntimeError, match='saved MTC stage order'):
        transfer.planned_arm_targets({'arm_stages': ['place'], 'mtc_graph': graph}, [None], spec, physical=False)


def test_authored_ros_request_decodes_with_exact_leaf_identity():
    from rclpy.parameter import Parameter

    spec = {'strategy': 'fallbacks', 'branches': [{'id': 'one', 'name': 'Candidate', 'stages': [
        {'id': 'move', 'name': 'Approach', 'target': 'pregrasp', 'solver': 'ompl'},
    ]}]}
    values = dict(project_id='qa', revision=7, side='right', source='table', destination='utm_platen',
                  operation='plan', node_id='transfer-a', mtc_spec=encode_spec(spec))
    params = [Parameter(name, value=value).to_parameter_msg() for name, value in values.items()]
    decoded = transfer.transfer_parameters(params)
    assert decoded['node_id'] == 'transfer-a' and decoded['mtc'] == spec
    with pytest.raises(ValueError):
        transfer.transfer_parameters([param for param in params if param.name != 'node_id'])


@pytest.mark.parametrize("height,expected_z", [(.025,.0875),(.050,.090)])
def test_platen_pick_uses_lower_tenth_for_all_grasp_families(height, expected_z):
    from specimen_face_grasp import specimen_face_choices
    region = Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.367)
    box = np.eye(4)
    box[:3, 3] = [region.x, region.y, region.z + height/2]
    raw = box.copy()
    raw[0, 3] += .003
    screened = []
    def reachable(pose):
        screened.append(pose[2, 3])
        return True
    choices, targets = specimen_face_choices(box, np.array([.084, .091, height]), region, .05,
        candidates=[([1., .07], raw, raw, {})], side='left', reachable=reachable)
    _, target, _, gap = targets[choices[0]['index']]
    assert target[0, 0] < -.9
    assert np.degrees(np.arcsin(-target[2, 0])) == pytest.approx(18)
    assert target[2, 3] == pytest.approx(expected_z)
    assert target[0, 3] == pytest.approx(region.x - .014 / np.cos(np.deg2rad(18)))
    assert gap == pytest.approx(.08)
    assert screened and np.allclose(screened,expected_z)
    assert raw[2,3] == pytest.approx(region.z + height/2)
    assert any(np.allclose(pose[:2,3],raw[:2,3]) for _,pose,_,_ in targets.values())
    for choice in choices:
        _, pose, _, distance = targets[choice['index']]
        assert pose[2,3] == pytest.approx(expected_z)
        np.testing.assert_allclose(choice['grasp']['position'],pose[:3,3])
        np.testing.assert_allclose(choice['pregrasp']['position'],pose[:3,3] - distance*pose[:3,0])
    assert not region.contains([region.x,region.y,expected_z])  # raw depth floor filter stays on


def test_platen_pick_respects_measured_headroom_and_clearance():
    from mtc_printer_pick import platen_lift
    box = np.eye(4)
    box[2, 3] = .0975
    dims = [.091, .084, .025]
    def overhead(mm):
        return [([-.003, -.003, .11 + mm/1000], [.003, .003, .19])]
    assert platen_lift(box, dims, []) == .005
    assert platen_lift(box, dims, overhead(48)) == .005
    assert platen_lift(box, dims, overhead(10.1)) == .005
    with pytest.raises(RuntimeError, match='clearance'):
        platen_lift(box, dims, overhead(10))


def test_platen_pick_decodes_saved_held_route():
    from rclpy.parameter import Parameter
    spec = dict(grasp_profile='held_home', strategy='fallbacks', branches=[dict(
        id='route', name='Route', stages=[dict(id='pre', name='Approach', target='pregrasp', solver='ompl')])])
    values = dict(project_id='qa', revision=1, side='left', source='utm_platen', destination='held_home',
                  vision_backend='graspnet', operation='plan', node_id='pick', mtc_spec=encode_spec(spec))
    def decode():
        return transfer.transfer_parameters([Parameter(k, value=v).to_parameter_msg() for k,v in values.items()])
    assert decode()['mtc'] == spec
    values['mtc_spec'] = ''
    with pytest.raises(ValueError):
        decode()


def test_printer_ros_request_is_distinct_from_support_transfer():
    from rclpy.parameter import Parameter

    def decode(**overrides):
        values = dict(project_id='printer-pick', revision=1, side='auto', source='printer_left',
                      destination='held_home', operation='run', node_id='pick', mtc_spec='', run_id='run-abc')
        values.update(overrides)
        return transfer.transfer_parameters([Parameter(name, value=value).to_parameter_msg()
                                             for name, value in values.items()])

    assert decode()['run_id'] == 'run-abc'
    assert decode()['vision_backend'] == 'graspnet'
    assert decode(vision_backend='yolo_foundationpose')['vision_backend'] == 'yolo_foundationpose'
    for override in ({'source': 'table'}, {'destination': 'table'}, {'mtc_spec': '{}'},
                     {'run_id': '../other-run'}, {'side': 'both'}, {'vision_backend': 'yolo_obb'},
                     {'vision_backend': True}):
        with pytest.raises(ValueError):
            decode(**override)


def test_printer_pick_never_enters_without_complete_route(monkeypatch, tmp_path):
    import mtc_printer_pick as printer

    calls = []
    required = SimpleNamespace(revision=7, bed_revision=4, region=None, require_current_surface=lambda: None)
    joints = {'left_joint1': 0., **{f'right_joint{i}': 0. for i in range(1, 7)}}
    node = SimpleNamespace(side='right', other='left', run_dir=tmp_path,
                           stop_event=threading.Event(), moving=False, route_cleanup_token=None,
                           state=lambda *_: ({'raw': {'right': [0.] * 6 + [20.]}}, joints),
                           select_arm=lambda arm: calls.append(arm), assert_scan_empty=lambda: None,
                           wait_wrist_ready=lambda: None, route_lease=lambda *_: calls.append('claim'),
                           finish_route_lease=lambda: calls.append('release lease'), model=None,
                           publish=lambda: None, draw_region=lambda: None, log=lambda *_, **__: None,
                           go_home=lambda *_: calls.append('empty home'))
    monkeypatch.setattr(printer, 'd555_layout', lambda *_: {})
    monkeypatch.setattr(printer, '_checked_layout', lambda *_: {})
    monkeypatch.setattr(printer, '_PrinterPlanningView', lambda *_: required)
    monkeypatch.setattr(printer, '_printer', lambda *_: (np.eye(4), 0.))
    monkeypatch.setattr(printer, 'fk', lambda *_: {'right_camera_color_optical_frame': np.eye(4)})
    monkeypatch.setattr(printer, 'plan_observation', lambda *_, **__: SimpleNamespace(
        path='exterior', home_path='exterior home', layout_revision=7, camera=np.eye(4)))
    monkeypatch.setattr(printer, 'move_with_lease', lambda _, path, **__: calls.append(path))
    monkeypatch.setattr(printer, 'capture_frame', lambda *_: {'joints': joints})
    monkeypatch.setattr(printer, 'rviz_planning_scaling', lambda: (.1, .1))
    def incomplete(*_, **__):
        raise RuntimeError('exit blocked')
    monkeypatch.setattr(printer, 'specimen_route', incomplete)
    monkeypatch.setattr(printer, 'execute_route', lambda *args: pytest.fail('Incomplete route was executed'))
    job = dict(source='printer_right', side='right', operation='run')

    with pytest.raises(RuntimeError, match='exit blocked'):
        printer.run_printer_pick(node, job)
    assert calls == ['right', 'claim', 'exterior', 'release lease', 'claim', 'exterior home', 'release lease']
    assert job['plan_complete'] is False


def test_cancel_only_the_matching_active_job():
    from rcl_interfaces.msg import Parameter, ParameterType, ParameterValue
    from rcl_interfaces.srv import SetParametersAtomically

    callbacks, stops = {}, []
    existing = 'a' * 32

    def register(_type, name, callback, **_):
        callbacks[name] = callback
        return callback

    node = SimpleNamespace(lock=threading.RLock(), create_service=register,
                           mtc_transfer={'job_id':existing, 'busy':True},
                           command=lambda action:(stops.append(action) is None, 'Stop requested'))
    transfer.register_transfer_service(node, None)
    cancel = callbacks['/grasp_search/mtc_transfer/cancel']

    def request(ident):
        value = ParameterValue(type=ParameterType.PARAMETER_STRING, string_value=ident)
        return SetParametersAtomically.Request(parameters=[Parameter(name='job_id', value=value)])

    assert not cancel(request('b' * 32), SetParametersAtomically.Response()).result.successful
    assert stops == []
    assert cancel(request(existing), SetParametersAtomically.Response()).result.successful
    assert stops == ['stop']
    node.mtc_transfer['busy'] = False
    assert cancel(request(existing), SetParametersAtomically.Response()).result.successful
    assert stops == ['stop']


def test_transfer_candidate_budget_covers_multiple_grasp_points():
    source = Region(.25, 0., 0., .45, surface="table")
    destination = Region(-.285, .01, 0., .148, surface="utm_platen", z=.085, circle=True, ceiling=.25)
    box = np.eye(4)
    box[:3, 3] = [.25, 0., .025]
    from xml.etree.ElementTree import fromstring
    model = fromstring("""<robot>
      <joint name="right_gripper_joint1"><limit upper=".06"/></joint>
      <joint name="right_gripper_joint2"><limit upper=".06"/></joint>
    </robot>""")
    candidates = []
    for x in (.24, .25, .26, .27):
        goal = box.copy()
        goal[:3, :3] = [[2**-.5, 0, 2**-.5], [0, 1, 0], [-2**-.5, 0, 2**-.5]]
        goal[0, 3] = x
        candidates.append(([1., .05], goal, goal.copy(), {}))
    obj = SimpleNamespace(primitives=[SimpleNamespace(dimensions=[.05]*3)])
    node = SimpleNamespace(side="right", region=source, model=model, pick_object=obj,
                           specimen_world=box, candidates=candidates)

    choices, _ = transfer.transfer_candidates(node, destination)
    assert len({round(c["grasp"]["position"][0], 3) for c in choices[:20]}) >= 3
    assert len(choices) <= 60


def test_proven_utm_profile_reconstructs_the_recorded_geometry():
    from xml.etree.ElementTree import fromstring
    from scipy.spatial.transform import Rotation

    source = Region(.25, 0., 0., .545, surface='table', depth=.9)
    destination = Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.367)
    box = np.eye(4)
    box[:3, :3] = Rotation.from_euler('z', 43., degrees=True).as_matrix()
    box[:3, 3] = [.1253, .046, .0252]
    model = fromstring("""<robot>
      <joint name="right_gripper_joint1"><limit upper=".06"/></joint>
      <joint name="right_gripper_joint2"><limit upper=".06"/></joint>
    </robot>""")
    obj = SimpleNamespace(primitives=[SimpleNamespace(dimensions=[.05, .051, .05])])
    node = SimpleNamespace(side='right', region=source, model=model, pick_object=obj, specimen_world=box)

    choices, placements = transfer.transfer_candidates(node, destination, grasp_profile='specimen_faces')
    assert 20 <= len(choices) <= 60
    candidate = choices[0]
    placement = placements[candidate['index']]
    target = placement['target']
    np.testing.assert_allclose(target[:3, 0], np.sqrt(.75)*box[:3, 1] - .5*box[:3, 2], atol=1e-8)
    np.testing.assert_allclose(target[:3, 1], -box[:3, 0], atol=1e-8)
    assert (-placement['relative'][0, 3]) == pytest.approx(.024)
    assert np.linalg.norm(target[:3, 3] - candidate['pregrasp']['position']) == pytest.approx(.073)
    assert candidate['lift']['position'][2] - target[2, 3] == pytest.approx(.052)
    assert len(candidate['pregrasp_seed']) == len(candidate['carry_seed']) == 6
    assert candidate['hover']['position'][2] - candidate['place']['position'][2] == pytest.approx(.006)
    assert candidate['carry']['position'][2] - candidate['place']['position'][2] == pytest.approx(.033)
    assert placement['object_settled'][:3, 3] == pytest.approx([-.310, 0., .11])
    assert placement['yaw'] == pytest.approx(np.pi/2)


def test_utm_budget_keeps_distinct_approaches_and_placement_variants():
    from scipy.spatial.transform import Rotation
    from xml.etree.ElementTree import fromstring

    source = Region(.25, 0., 0., .45, surface='table')
    destination = Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.367)
    box = np.eye(4)
    box[:3, 3] = [.25, 0., .025]
    model = fromstring("""<robot>
      <joint name="right_gripper_joint1"><limit upper=".06"/></joint>
      <joint name="right_gripper_joint2"><limit upper=".06"/></joint>
    </robot>""")
    candidates = []
    for i, pitch in enumerate(np.linspace(20., 70., 16)):
        grasp = box.copy()
        grasp[0, 3] += i * .0005
        grasp[:3, :3] = Rotation.from_euler('y', pitch, degrees=True).as_matrix()
        pregrasp = grasp.copy()
        pregrasp[:3, 3] -= .08 * grasp[:3, 0]
        candidates.append(([1., .05], grasp, pregrasp, {}))
    obj = SimpleNamespace(primitives=[SimpleNamespace(dimensions=[.05]*3)])
    node = SimpleNamespace(side='right', region=source, model=model, pick_object=obj,
                           specimen_world=box, candidates=candidates)

    choices, plans = transfer.transfer_candidates(node, destination)
    approaches = {(tuple(c['pregrasp']['position']), tuple(c['pregrasp']['orientation'])) for c in choices}
    assert len(choices) == 60
    assert 30 <= len(approaches) < len(choices)
    errors = [plans[choice['index']]['xy_error_deg'] for choice in choices]
    assert errors == sorted(errors)


@pytest.mark.parametrize('side', ('left', 'right'))
def test_transfer_uses_detected_pitch_and_places_same_specimen_flat(side):
    from scipy.spatial.transform import Rotation
    from xml.etree.ElementTree import fromstring

    source = Region(.25, 0., 0., .45, surface='table')
    destination = Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.25)
    box = np.eye(4)
    box[:3, 3] = [.25, 0., .025]
    detected = box.copy()
    detected[:3, :3] = Rotation.from_euler('y', 72., degrees=True).as_matrix()
    pre = detected.copy()
    pre[:3, 3] -= .08 * detected[:3, 0]
    model = fromstring(f"""<robot>
      <joint name="{side}_gripper_joint1"><limit upper=".06"/></joint>
      <joint name="{side}_gripper_joint2"><limit upper=".06"/></joint>
    </robot>""")
    obj = SimpleNamespace(primitives=[SimpleNamespace(dimensions=[.05]*3)])
    node = SimpleNamespace(side=side, region=source, model=model, pick_object=obj,
                           specimen_world=box, candidates=[([1., .05], detected, pre, {})])

    choices, plans = transfer.transfer_candidates(node, destination)
    assert choices
    front = plans[0]
    np.testing.assert_allclose(front['target'][:3, 0], detected[:3, 0], atol=1e-8)
    np.testing.assert_allclose(front['target'] @ front['relative'], box, atol=1e-8)
    released = front['final'] @ front['relative']
    np.testing.assert_allclose(released[:3, 2], [0., 0., 1.], atol=1e-8)
    np.testing.assert_allclose(released[:3, 3], [-.285, .01, .1105], atol=1e-8)


def test_utm_tries_shallower_and_distinct_grasp_angles_before_repeats():
    from scipy.spatial.transform import Rotation
    from xml.etree.ElementTree import fromstring

    source = Region(.25, 0., 0., .45, surface='table')
    destination = Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.25)
    box = np.eye(4)
    box[:3, 3] = [.25, 0., .025]
    model = fromstring("""<robot>
      <joint name="right_gripper_joint1"><limit upper=".06"/></joint>
      <joint name="right_gripper_joint2"><limit upper=".06"/></joint>
    </robot>""")
    candidates = []
    for i, pitch in enumerate([76.]*14 + [30., 51.]):
        target = box.copy()
        target[0, 3] += i*.0001
        target[:3, :3] = Rotation.from_euler('y', pitch, degrees=True).as_matrix()
        pre = target.copy()
        pre[:3, 3] -= .08*target[:3, 0]
        candidates.append(([.99-i*.01, .05], target, pre, {}))
    obj = SimpleNamespace(primitives=[SimpleNamespace(dimensions=[.05]*3)])
    node = SimpleNamespace(side='right', region=source, model=model, pick_object=obj,
                           specimen_world=box, candidates=candidates)

    choices, plans = transfer.transfer_candidates(node, destination)
    assert plans[0]['candidate'] == 14
    assert {14, 15} <= {plans[choice['index']]['candidate'] for choice in choices[:10]}
    # Including the steep family is important when it is the only complete route.
    assert any(plans[choice['index']]['candidate'] < 14 for choice in choices[:10])


def test_utm_orders_by_smallest_xy_error_and_keeps_off_axis_fallbacks():
    from scipy.spatial.transform import Rotation
    from xml.etree.ElementTree import fromstring

    source = Region(.25, 0., 0., .45, surface='table')
    destination = Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.25)
    box = np.eye(4)
    box[:3, 3] = [.25, 0., .025]
    box[:3, :3] = Rotation.from_euler('z', 23., degrees=True).as_matrix()
    target = box.copy()
    target[:3, :3] = Rotation.from_euler('y', 32., degrees=True).as_matrix()
    pre = target.copy()
    pre[:3, 3] -= .08*target[:3, 0]
    model = fromstring("""<robot>
      <joint name="right_gripper_joint1"><limit upper=".06"/></joint>
      <joint name="right_gripper_joint2"><limit upper=".06"/></joint>
    </robot>""")
    obj = SimpleNamespace(primitives=[SimpleNamespace(dimensions=[.05]*3)])
    node = SimpleNamespace(side='right', region=source, model=model, pick_object=obj,
                           specimen_world=box, candidates=[([.9, .05], target, pre, {})])

    choices, plans = transfer.transfer_candidates(node, destination)
    poses = [plans[choice['index']]['object_settled'] for choice in choices]
    angles = [np.degrees(np.arctan2(T[1, 0], T[0, 0])) for T in poses]
    assert angles[0] == pytest.approx(0.)
    errors = [round(abs((angle + 45.) % 90. - 45.), 6) for angle in angles]
    assert errors == sorted(errors)
    assert {0., 15.} <= set(errors)
    for T in poses:
        np.testing.assert_allclose(T[:3, 2], [0., 0., 1.], atol=1e-8)
        np.testing.assert_allclose(T[:2, 3], [-.285, .01], atol=1e-8)


@pytest.mark.parametrize('corruption', [None, 'rejected_pose', 'foreign_grasp', 'wrong_box'])
def test_printer_foundationpose_uses_accepted_world_tcp_and_cad_on_measured_bed(tmp_path, corruption):
    import hashlib
    import json
    from scipy.spatial.transform import Rotation
    from rebot_vr_mock.foundation_grasp import model_candidates, supported_geometry
    from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS
    from rebot_vr_mock.yolo_grasp import display_grasp
    from grasp_search_surfaces import BED_CENTER_Y, BED_SIZE, BED_ZERO_MM, offset
    import mtc_printer_pick as printer

    body = np.eye(4)
    body[:3, :3] = Rotation.from_euler('z', 40, degrees=True).as_matrix()
    body[:3, 3] = [.75, -.3, .1]
    bed = offset(body, [0., BED_CENTER_Y, (BED_ZERO_MM-100.) / 1000.])
    region = Region(*bed[:2, 3], np.deg2rad(40), BED_SIZE, surface='printer_right', z=bed[2, 3])
    camera = bed.copy()
    camera[:3, :3] = body[:3, :3] @ np.diag([1., -1., -1.])
    camera[2, 3] += .2
    joints = {'right_joint1':.1}
    meta = dict(side='right', time=104., joints=joints, world_camera=camera.tolist(),
                serial=CAMERA_SERIALS['right'], frame='right_camera_color_optical_frame')
    for name in ('metadata.json', 'registered-metadata.json'):
        (tmp_path/name).write_text(json.dumps(meta))
    y, x = np.mgrid[:10, :12]
    mask = x < 8
    xyz = np.dstack(((x-4)*.001, (y-5)*.001, np.full(x.shape, .17)))
    np.savez(tmp_path/'rgbd.npz', mask=x>=0, xyz=xyz, color=np.zeros_like(xyz,dtype=np.uint8))
    layout = dict(revision=8, bed_revision=3, entities=[dict(id=region.surface, world_transform=body.tolist())])
    measured = dict(accepted=True, schema='rebot.printer_wrist_bed.v1', timestamp=103., side='right',
                    surface=region.surface, layout_revision=8, bed_revision=3, bed_down_mm=100.,
                    printer_world_transform=body.tolist())
    config_path = printer.ROOT/'config/foundationpose.json'
    cfg = json.loads(config_path.read_text())
    bounds = [[-.004, -.007, 0.], [.023, .029, .032]]
    world, _, geometry = supported_geometry(bed, bounds, region, cfg['table_penetration_tolerance_m'],
                                            cfg['collision_margin_m'], cfg['table_bottom_range_m'])
    calls = []
    def infer(command, timeout):
        name = Path(command[1]).name
        calls.append(name)
        output = Path(command[command.index('--output')+1])
        output.mkdir()
        if name == 'yolo_grasp_infer.py':
            assert '--instance-only' in command
            np.save(output/'target-mask.npy', mask)
            (output/'detection.json').write_text(json.dumps(dict(detected=True, source_capture=str(tmp_path),
                                                                confidence=.85)))
            return
        assert name == 'foundationpose_infer.py'
        rows = []
        for option in model_candidates(world, bounds, region=region, **cfg['approach']):
            target = np.asarray(option['target'])
            camera_tcp = np.linalg.inv(camera) @ target
            g = display_grasp(.85, option['width_m'], camera_tcp[:3,:3], camera_tcp[:3,3])
            rows.append(dict(source='/old' if corruption=='foreign_grasp' else str(tmp_path), joints=joints,
                             backend='yolo_foundationpose', approach=option, grasp=g.tolist(),
                             target=option['target'], pre=option['pre']))
        result = dict(accepted=corruption!='rejected_pose', capture=str(tmp_path), config=cfg,
                      mesh_sha256=cfg['mesh_sha256'], geometry=geometry, candidate_count=len(rows),
                      object_world=world.tolist(), object_camera=(np.linalg.inv(camera)@world).tolist(),
                      mesh_bounds_m=bounds, region=region.dump(), mask=str(tmp_path/'yolo/target-mask.npy'),
                      target_depth_coverage_within_5mm=.9, overlapping_depth_residual_mm=[1.,2.,3.],
                      rgbd_sha256=hashlib.sha256((tmp_path/'rgbd.npz').read_bytes()).hexdigest(),
                      metadata_sha256=hashlib.sha256((tmp_path/'registered-metadata.json').read_bytes()).hexdigest())
        if corruption == 'wrong_box':
            rows[0]['target'][0][3] += .015
        (output/'result.json').write_text(json.dumps(result))
        (output/'candidates.json').write_text(json.dumps(rows))

    node = SimpleNamespace(side='right', publish=lambda:None, publish_capture=lambda *_, **__:None,
                           subprocess=infer, pick_world_object=lambda **args:args,
                           a=SimpleNamespace(grasp_backend='graspnet', foundation_config=config_path,
                                             yolo_runtime=tmp_path, yolo_upstream=tmp_path,
                                             yolo_config=tmp_path, foundation_runtime=tmp_path))
    args = node, tmp_path, region, layout, measured, region.surface, joints
    if corruption:
        with pytest.raises(ValueError, match='Accepted FoundationPose|does not match'):
            printer.foundation_observation(*args)
        assert not hasattr(node, 'candidates')
        return
    scene, choices, targets, count = printer.foundation_observation(*args)
    assert calls == ['yolo_grasp_infer.py', 'foundationpose_infer.py']
    assert scene == dict(apply=False, measured_fingers_only=True, cad_geometry=geometry)
    assert count == mask.sum() and len(choices) == len(targets) == 28
    for choice, (grasp, tcp, pre, reference) in zip(choices, node.candidates, strict=True):
        assert reference == joints
        np.testing.assert_allclose(tcp[:3,3], np.asarray(geometry['box_world'])[:3,3])
        np.testing.assert_allclose(choice['grasp']['position'], tcp[:3,3])
        np.testing.assert_allclose(camera[:3,:3] @ grasp[13:16] + camera[:3,3], tcp[:3,3])
        np.testing.assert_allclose(tcp[:3,3] - pre[:3,3], tcp[:3,0]*.08)


@pytest.mark.parametrize('gui_available', [True, False])
def test_printer_exterior_plan_sets_only_rviz_goal_and_survives_missing_display(monkeypatch, gui_available, tmp_path):
    import mtc_printer_pick as printer
    import printer_rviz_goal
    node = SimpleNamespace(select_arm=lambda side:None, state=lambda physical:({},{}), assert_scan_empty=lambda:None,
                           model=object(), run_dir=tmp_path, publish=lambda:None, log=lambda *_, **__:None)
    monkeypatch.setattr(printer, 'd555_layout', lambda *_: {})
    monkeypatch.setattr(printer, '_PrinterPlanningView', lambda *_:SimpleNamespace(revision=12, bed_revision=7))
    monkeypatch.setattr(printer, '_printer', lambda *_:(np.eye(4),.2))
    monkeypatch.setattr(printer, 'fk', lambda *_:{'right_camera_color_optical_frame':np.eye(4)})
    monkeypatch.setattr(printer, 'rviz_planning_scaling', lambda:(.1,.1))
    def exterior(*args, physical, scaling):
        assert not physical
        return SimpleNamespace(path='exterior only')
    monkeypatch.setattr(printer, 'plan_observation', exterior)
    def preview(path, side, model, *, timeout):
        assert (path, side, model) == ('exterior only', 'right', node.model)
        if not gui_available:
            raise RuntimeError('No RViz Query Goal markers')
        return {'confirmed': True}
    monkeypatch.setattr(printer_rviz_goal, 'set_observation_query_goal', preview)
    job = dict(source='printer_right', side='right', operation='plan', vision_backend='yolo_foundationpose')
    printer.run_printer_pick(node, job)
    assert node.phase == 'PLANNED' and job['plan_complete'] is False
    assert job['rviz_goal']['confirmed'] == gui_available
    assert ('RViz goal unconfirmed' in node.detail) == (not gui_available)


@pytest.mark.parametrize('change_geometry', [False, True])
def test_transfer_uses_destination_geometry_not_unrelated_revision(monkeypatch, tmp_path, change_geometry):
    node = make_worker(monkeypatch, tmp_path)
    destination, _ = node.read_search_surface('utm_platen')
    revisions = iter(range(40, 100))
    node.read_search_surface = lambda _: (destination, next(revisions))
    def solve(*_, **__):
        if change_geometry:
            node.read_search_surface = lambda _: (Region(-.285, .01, 0., .148,
                surface='utm_platen', z=.1, circle=True, ceiling=.367), 45)
        return 1, [object()]*len(transfer.ARM_TARGETS), {}
    monkeypatch.setattr(transfer, 'plan_segments', solve)
    job=dict(side='right', operation='plan', source='table', destination='utm_platen', job_id='test')
    if change_geometry:
        with pytest.raises(RuntimeError, match='destination or clearance changed'):
            transfer.run_transfer(node, job)
    else:
        transfer.run_transfer(node, job)
        assert job['assigned_side'] == 'right'


@pytest.mark.parametrize('contact', [True, False])
def test_printer_route_uses_motion_arrival_and_contact_without_fixed_pose_width_gates(monkeypatch, contact):
    import mtc_printer_pick as printer
    from moveit_msgs.msg import RobotState
    from trajectory_msgs.msg import JointTrajectory
    calls=[]
    attachment=SimpleNamespace(object=SimpleNamespace(id='specimen'), link_name='right_tcp')
    state=RobotState()
    tcp=np.eye(4);tcp[0,3]=.02
    node=SimpleNamespace(side='right', model=None, route_lease_token='route', pick_object=object(),
        pick_check=lambda: ({}, {f'right_joint{i}':.1 for i in range(1,7)}),
        pick_apply=None, pick_service=lambda *_:SimpleNamespace(success=True),
        route_scene=lambda:SimpleNamespace(robot_state=state), pick_live_start=lambda value:value,
        place_attachment=lambda _:attachment, pick_attach_object=lambda **_:calls.append('attach'),
        pick_gripper=lambda _:calls.append('contact') or contact)
    paths={name:SimpleNamespace(name=name,joint_trajectory=JointTrajectory()) for name in printer.ARM_STAGES}
    node.pick_run_trajectory=lambda path,**_:calls.append(path.name)
    monkeypatch.setattr(printer, 'set_phase', lambda *_:None)
    monkeypatch.setattr(printer, 'fk', lambda *_:{'right_tcp':tcp})
    monkeypatch.setattr(printer, 'payload_attachments', lambda _:[attachment])
    monkeypatch.setattr(printer, 'read_robot_state', lambda _:state)
    monkeypatch.setattr(printer, 'native_support', lambda _:None)
    monkeypatch.setattr(printer, 'plan_segments', lambda *_,**__:calls.append('collision'))
    view=SimpleNamespace(require_current_surface=lambda:None, region=None)
    job={}
    if not contact:
        with pytest.raises(RuntimeError, match='specimen contact'):
            printer.execute_route(node, job, view, object(), np.eye(4), .03, paths)
        assert calls==['pregrasp','grasp','contact']
    else:
        printer.execute_route(node, job, view, object(), np.eye(4), .03, paths)
        assert calls==['pregrasp','grasp','contact','attach','collision','lift','exit','home']
        assert job['home_reached'] is True


def test_transfer_waits_for_owner_idle_sample_only(monkeypatch):
    from mtc_transfer import wait_transfer_handoff
    from types import SimpleNamespace
    states = [True, False]
    calls = []
    def read(ready):
        calls.append(ready)
        return dict(enabled=True, gravity_ready=True, tracking={'right': states.pop(0) if states else False}), {}
    sleeps = []
    monkeypatch.setattr('mtc_transfer.time.sleep', sleeps.append)
    wait_transfer_handoff(SimpleNamespace(state=read))
    assert calls == [False, False, True] and sleeps == [.02]


@pytest.mark.parametrize("read_scene", [True, False])
def test_only_scene_reads_retry_a_lost_ros_reply(read_scene):
    from concurrent.futures import Future
    from grasp_pick import PickMixin
    from moveit_msgs.srv import GetPlanningScene, ApplyPlanningScene

    calls, removed = [], []
    def send(req):
        calls.append(Future())
        return calls[-1]
    def wait(future, timeout):
        if len(calls) == 1:
            raise RuntimeError("ROS request timed out")
        future.set_result("fresh")
        return future.result()

    client = SimpleNamespace(srv_name="test", wait_for_service=lambda **kw: True,
                             call_async=send, remove_pending_request=removed.append)
    node = SimpleNamespace(pick_scene=client, await_future=wait, log=lambda *args, **kw: None)
    if read_scene:
        assert PickMixin.pick_service(node, client, GetPlanningScene.Request()) == "fresh"
        assert len(calls) == 2
    else:
        with pytest.raises(RuntimeError, match="ROS request timed out"):
            PickMixin.pick_service(node, client, ApplyPlanningScene.Request())
        assert len(calls) == 1
    assert removed == [calls[0]] and calls[0].cancelled()


def test_tall_regrasp_changes_approach_only():
    from table_regrasp import _platen_options
    support = Region(.32, 0., 0., .15, surface='utm_platen', z=.08, circle=True, ceiling=.367)
    paths = _platen_options(1, np.eye(4), np.array([.064, .050, .050]), np.eye(4),
                            np.array([.32, 0., .08]), support, (.033, .055))
    assert [p['pre'][2, 3] - p['final'][2, 3] for p in paths[:3]] == pytest.approx([.027, .033, .055])
    for p in paths[1:3]:
        np.testing.assert_allclose(p['final'], paths[0]['final'])
        np.testing.assert_allclose(p['hover'], paths[0]['hover'])


def test_warm_surface_validation_reads_live_snapshot(monkeypatch):
    from grasp_pick import PickMixin
    snapshots = iter(["first", "moved"])
    seen = []
    node = SimpleNamespace(region=SimpleNamespace(surface="utm_platen"),
                           pick_planner=SimpleNamespace(status=lambda: {"ready": True}),
                           route_scene=lambda: next(snapshots))
    monkeypatch.setattr("grasp_support_scene.validate_support_scene",
                        lambda scene, region: seen.append((scene, region.surface)))
    PickMixin.check_pick_surface_scene(node)
    PickMixin.check_pick_surface_scene(node)
    assert seen == [("first", "utm_platen"), ("moved", "utm_platen")]


@pytest.mark.parametrize('side', ['left', 'right'])
def test_table_fallback_supplies_only_requested_solver_seeds(side):
    from mtc_transfer import seed_table_candidates
    arm = {f'{side}_joint{i}': .1*i for i in range(1, 7)}
    spec = {'branches':[{'stages':[{'target':t, 'solver':'seeded_ompl'} for t in ('pregrasp','carry')]}]}
    pool = [{}, {'carry_seed': (.25,) * 6}]
    seed_table_candidates(pool, spec, side, arm)
    assert all(len(c[k+'_seed']) == 6 for c in pool for k in ('pregrasp','carry'))
    assert pool[1]['carry_seed'] == (.25,) * 6
    if side == 'left':
        assert pool[0]['pregrasp_seed'] == tuple(arm.values())
