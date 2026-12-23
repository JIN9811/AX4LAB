"""Run the scale continuation with real geometry and isolated IO endpoints."""
from copy import deepcopy
from types import SimpleNamespace as NS

import numpy as np
import pytest

pytest.importorskip('rclpy')
pytest.importorskip('moveit_msgs')

from moveit_msgs.msg import AttachedCollisionObject, CollisionObject, PlanningScene
from shape_msgs.msg import SolidPrimitive
from trajectory_msgs.msg import JointTrajectory

from grasp_pick import PickMixin
from grasp_place import PlaceMixin, matrix
from mtc_weigh_transfer import run_weigh_transfer
from rebot_tasks.mtc_spec import WEIGH_RUN_STEPS, WEIGH_LEGACY_RUN_STEPS
from rebot_vr_mock.grasp_search import Region
from scan_motion import pose
from utm_specimen_faces import CARRY_IK_SEED, PREGRASP_IK_SEED


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    import graspnet_mtc_pick
    import moveit_motion
    import scale_weigh
    import scale_transfer_geometry
    monkeypatch.setattr('mtc_weigh_transfer.reference_frames', lambda *args: None)

    def make(side='right', operation='run', measurement_error=False, lift_for_weigh=False):
        events, planned, released, attached, release_inputs = [], {}, [], [], []
        scene = PlanningScene()
        obj = CollisionObject(id='grasp_search_specimen')
        obj.header.frame_id = side + '_tcp'
        # Both pose levels contribute to the attachment, including a rotation.
        parent = np.eye(4)
        parent[:3, :3] = [[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]]
        from scipy.spatial.transform import Rotation
        parent[:3,:3] = Rotation.from_euler('Y', -10 if side=='right' else -15, degrees=True).as_matrix() @ parent[:3,:3]
        parent[:3, 3] = [.008, -.013, .021]
        local = np.eye(4)
        local[:3, 3] = [.012, -.017, .009]
        obj.pose, obj.primitive_poses = pose(parent), [pose(local)]
        obj.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[.03, .035, .04])]
        scene.robot_state.attached_collision_objects = [AttachedCollisionObject(link_name=side+'_tcp', object=obj)]
        reference = np.eye(4)
        reference[:3, 3] = [.25, 0., .02]
        supports = {
            'scale_pan': Region(.25, -.3, 0., .13, surface='scale_pan', z=.083, circle=True),
            'utm_platen': Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.367),
        }
        node = NS(side=side, other='left' if side=='right' else 'right',
            a=NS(output=tmp_path), specimen_world=reference, moving=False, point_release_pending=False,
            scene_has_payload=True, route_lease_token='route', pick_scene=object(), pick_apply=object(),
            select_arm=lambda selected: None, state=lambda physical: ({}, {}),
            route_scene=lambda: deepcopy(scene), pick_live_start=deepcopy,
            read_search_surface=lambda name: (supports[name], 1),
            publish=lambda: None, log=lambda *args, **kwargs: None,
            pick_check=lambda: ({}, {}), pick_end_state=lambda state, path: deepcopy(state),
            pick_gripper=lambda opening: events.append(('gripper', opening)) or True,
            route_lease=lambda action: events.append(('lease', action)),
            finish_route_lease=lambda: events.append(('lease', 'finish')),
            go_home=lambda target: events.append(('recovery_home', target)))
        node.pick_open_state = lambda state: PickMixin.pick_open_state(node, state)
        node.pick_service = lambda client, request: NS(scene=deepcopy(scene), success=True)
        def release_preview(state, tcp, point, **options):
            release_inputs.append(deepcopy(state.attached_collision_objects[0]))
            return PlaceMixin.released_scene(node, state, tcp, point, **options)
        node.released_scene = release_preview
        def release(result, context):
            released.append(deepcopy(result))
            node.pick_object = deepcopy(result.world.collision_objects[-1])
            node.specimen_world = matrix(node.pick_object.pose) @ matrix(node.pick_object.primitive_poses[0])
            node.scene_has_payload = False
            events.append(('scene', 'release'))
        node.release_point_scene = release
        node.place_attachment = lambda target: PlaceMixin.place_attachment(node, target)
        def attach(*, attachment):
            attached.append(deepcopy(attachment))
            node.scene_has_payload = True
            events.append(('scene', 'attach'))
        node.pick_attach_object = attach
        def move(path, *, check, settle):
            check()
            events.append(('move', path.name))
        node.pick_run_trajectory = move

        candidates = scale_transfer_geometry.scale_transfer_candidates
        def geometry(*args, **kwargs):
            choices, placements = candidates(*args, **kwargs)
            planned['placements'] = placements
            return choices, placements
        monkeypatch.setattr(scale_transfer_geometry, 'scale_transfer_candidates', geometry)
        def plan(node, phase, *, candidates, mtc, **kwargs):
            planned.update(candidates=deepcopy(candidates), options=kwargs)
            names = [step['target'] for step in mtc['branches'][0]['stages']
                     if step.get('target') in (*scale_transfer_geometry.POSE_TARGETS, 'home')]
            paths = [NS(name=name, joint_trajectory=JointTrajectory()) for name in names]
            return 0, paths, {'arm_stages': names, 'mtc_graph': {'stages': [{'id': 'route', 'type': 'SerialContainer'}]}}
        monkeypatch.setattr(graspnet_mtc_pick, 'plan_segments', plan)
        monkeypatch.setattr(moveit_motion, 'rviz_planning_scaling', lambda: (.1, .1))
        monkeypatch.setattr(scale_weigh, 'CasScale', lambda: NS(verify_ready=lambda: events.append(('scale', 'ready'))))
        def read(reader, *, check, timeout_s):
            check()
            events.append(('scale', 'read'))
            if measurement_error:
                raise scale_weigh.ScaleReadError('No scale response')
            return 12.3, [NS(sequence=1), NS(sequence=2), NS(sequence=3)]
        monkeypatch.setattr(scale_weigh, 'collect_stable_weight', read)
        steps = [dict(id=f's{i}', name=step[0], **(
            dict(operation='read_weight', timeout_s=12) if step[0]=='read_weight' else
            dict(action=step[0]) if len(step)==1 else dict(target=step[0], solver=step[1])))
            for i, step in enumerate(WEIGH_LEGACY_RUN_STEPS if lift_for_weigh else WEIGH_RUN_STEPS)]
        job = dict(job_id='test', side=side, operation=operation, mtc=dict(grasp_profile='weigh_transfer',
            strategy='fallbacks', branches=[dict(id='route', name='Scale to UTM', stages=steps)]))
        return NS(node=node, job=job, planned=planned, released=released, attached=attached,
                  release_inputs=release_inputs, events=events, initial=deepcopy(obj))
    return make


@pytest.mark.parametrize('side', ['right', 'left'])
def test_plan_only_sends_arm_specific_seeds_and_both_supports(runtime, side):
    case = runtime(side, operation='plan')
    previous_goal_side = 'left' if side == 'right' else 'right'
    case.node.grasp_goal_side = previous_goal_side
    run_weigh_transfer(case.node, case.job)
    for candidate in case.planned['candidates']:
        if side=='right':
            from scale_transfer_geometry import RIGHT_SCALE_CARRY_SEED, RIGHT_UTM_CARRY_SEED
            assert candidate['scale_carry_seed'] == RIGHT_SCALE_CARRY_SEED
            assert candidate['carry_seed'] == RIGHT_UTM_CARRY_SEED
        else:
            from scale_transfer_geometry import LEFT_SCALE_CARRY_SEED, LEFT_UTM_CARRY_SEED
            assert candidate['scale_carry_seed'] == LEFT_SCALE_CARRY_SEED != PREGRASP_IK_SEED
            assert candidate['carry_seed'] == LEFT_UTM_CARRY_SEED != CARRY_IK_SEED
    assert [support.surface for support in case.planned['options']['supports']] == ['scale_pan', 'utm_platen']
    assert case.events == []
    assert case.node.grasp_goal_side == previous_goal_side
    assert case.job['measurement_state'] == 'not_executed' and case.job['weight_g'] is None


@pytest.mark.parametrize('side', ['left', 'right'])
def test_weigh_execution_follows_selected_arm_goal_through_home(runtime, side):
    case = runtime(side)
    move = case.node.pick_run_trajectory
    followed = []
    def follow(path, **kwargs):
        assert getattr(case.node, 'grasp_goal_side', None) == side
        followed.append(path.name)
        return move(path, **kwargs)
    case.node.pick_run_trajectory = follow
    run_weigh_transfer(case.node, case.job)
    assert followed[-1] == 'home'
    assert case.node.grasp_goal_side == side


@pytest.mark.parametrize("side", ["left", "right"])
def test_connected_continuation_preplans_without_motion_and_reuses_full_route(runtime, monkeypatch, side):
    from mtc_continuation import continuation_key
    import graspnet_mtc_pick
    case = runtime(side)
    case.job.update(run_id='one-execution', node_id='connected-transfer')
    prepared = run_weigh_transfer(case.node, dict(case.job),
                                  scene_override=case.node.route_scene(), plan_only=True)
    assert case.events == []
    case.node.prepared_continuations = {continuation_key(case.job): prepared}
    # Serializing/reconstructing the measured attachment changes its final
    # decimals without changing the accepted cached route or release geometry.
    measured_scene=case.node.route_scene()
    measured_scene.robot_state.attached_collision_objects[0].object.primitive_poses[0].position.x+=1e-8
    case.node.route_scene=lambda:deepcopy(measured_scene)
    def unexpected_replan(*args, **kwargs):
        raise AssertionError('An unchanged connected route must not be solved twice')
    monkeypatch.setattr(graspnet_mtc_pick, 'plan_segments', unexpected_replan)
    monkeypatch.setattr('mtc_weigh_transfer.reference_frames', unexpected_replan)
    case.node.released_scene = unexpected_replan
    case.node.pick_end_state = unexpected_replan
    import mtc_transfer
    phases=[]
    set_phase=mtc_transfer.set_phase
    def observe_phase(node, phase, detail):
        phases.append(phase)
        return set_phase(node,phase,detail)
    monkeypatch.setattr(mtc_transfer,'set_phase',observe_phase)
    run_weigh_transfer(case.node, case.job)
    assert case.job['home_reached'] and case.job['weight_g'] == 12.3
    assert 'PLANNING' not in phases


def test_release_preview_reuses_static_scene_without_ros_fetch_or_mutating_input(runtime):
    case = runtime()
    scene = case.node.route_scene()
    fixture = CollisionObject(id='static_printer')
    scene.world.collision_objects = [fixture]
    tool = AttachedCollisionObject(link_name='right_tcp', object=CollisionObject(id='tool_asset'))
    scene.robot_state.attached_collision_objects.append(tool)
    before = deepcopy(scene)
    def forbidden_fetch(*args):
        raise AssertionError('Release preparation must use its existing scene')
    case.node.pick_service = forbidden_fetch
    result = PlaceMixin.released_scene(case.node, scene.robot_state, np.eye(4), [.25,-.3,.083],
                                      scene_override=scene)
    assert result.world.collision_objects[0] is fixture
    assert result.robot_state.attached_collision_objects[0] is tool
    assert result.robot_state is not scene.robot_state
    assert result.allowed_collision_matrix is not scene.allowed_collision_matrix
    assert scene == before


@pytest.mark.parametrize('side', ['right', 'left'])
def test_regrasp_uses_calibrated_attachment_without_scale_settlement_offset(runtime, side):
    case = runtime(side)
    run_weigh_transfer(case.node, case.job)
    scale_object = case.released[0].world.collision_objects[-1]
    world = matrix(scale_object.pose) @ matrix(scale_object.primitive_poses[0])
    attachment, = case.attached
    relative = matrix(attachment.object.pose) @ matrix(attachment.object.primitive_poses[0])
    regrasp = case.planned['placements'][0]['scale']['regrasp']
    original = matrix(case.initial.pose) @ matrix(case.initial.primitive_poses[0])
    # The two 5 mm UTM corrections lower the TCP by 10 mm in total.
    calibration = np.eye(4)
    calibration[2,3] = .010
    np.testing.assert_allclose(relative, original @ calibration, atol=1e-12)
    expected_world = regrasp @ relative
    # The open specimen remains on the pan during weighing. Reclosing uses
    # the explicitly calibrated grasp, not an inferred drop onto the scale.
    assert expected_world[2,3] - world[2,3] == pytest.approx(.005 + .010 - .00001)
    candidate_pose = case.planned['candidates'][0]['scale_regrasp_pose']
    np.testing.assert_allclose(candidate_pose['position'], expected_world[:3,3], atol=1e-12)
    assert world[2, 3] == pytest.approx(.10301)
    assert attachment.object.primitives == case.initial.primitives
    assert attachment.link_name == side+'_tcp'
    assert case.release_inputs[1] == attachment
    assert case.events.index(('scale', 'read')) < case.events.index(('scene', 'attach'))
    assert case.job['weight_g'] == 12.3 and case.job['home_reached']


@pytest.mark.parametrize('side', ['right', 'left'])
def test_regrasp_legacy_5mm_profile(runtime, side, monkeypatch):
    import scale_transfer_geometry
    monkeypatch.setattr(scale_transfer_geometry, 'UTM_REGRASP_TCP_Z_CORRECTION_M', -.005)
    case = runtime(side)
    run_weigh_transfer(case.node, case.job)
    scale_object = case.released[0].world.collision_objects[-1]
    world = matrix(scale_object.pose) @ matrix(scale_object.primitive_poses[0])
    attachment, = case.attached
    relative = matrix(attachment.object.pose) @ matrix(attachment.object.primitive_poses[0])
    regrasp = case.planned['placements'][0]['scale']['regrasp']
    original = matrix(case.initial.pose) @ matrix(case.initial.primitive_poses[0])
    calibration = np.eye(4); calibration[2,3] = .005
    np.testing.assert_allclose(relative, original @ calibration, atol=1e-12)
    expected_world = regrasp @ relative
    # The open specimen remains on the pan during weighing. Reclosing uses
    # the explicitly calibrated grasp, not an inferred drop onto the scale.
    assert expected_world[2,3] - world[2,3] == pytest.approx(.005 + .005 - .00001)
    candidate_pose = case.planned['candidates'][0]['scale_regrasp_pose']
    np.testing.assert_allclose(candidate_pose['position'], expected_world[:3,3], atol=1e-12)
    assert world[2, 3] == pytest.approx(.10301)
    assert attachment.object.primitives == case.initial.primitives
    assert attachment.link_name == side+'_tcp'
    assert case.release_inputs[1] == attachment
    assert case.events.index(('scale', 'read')) < case.events.index(('scene', 'attach'))
    assert case.job['weight_g'] == 12.3 and case.job['home_reached']


@pytest.mark.parametrize('side',['left','right'])
def test_measurement_failure_continues_to_utm_and_home_without_inventing_weight(runtime,side):
    case = runtime(side,measurement_error=True)
    run_weigh_transfer(case.node, case.job)
    assert case.events.count(('lease', 'finish')) == 1
    assert ('move', 'carry') in case.events and ('move', 'home') in case.events
    assert not any(event[0] == 'recovery_home' for event in case.events)
    assert case.job['specimen_state'] == 'on_utm' and case.job['weight_g'] is None
    assert case.job['measurement_state'] == 'unavailable'
    assert case.job['measurement_error'] == 'No scale response'
    assert case.job['measurement_at'] > 0


@pytest.mark.parametrize('side',['left','right'])
def test_weighing_only_opens_and_closes_without_an_arm_trajectory(runtime,side):
    case = runtime(side)
    run_weigh_transfer(case.node, case.job)
    opened = case.events.index(('gripper', True))
    closed = case.events.index(('gripper', False))
    assert not any(event[0] == 'move' for event in case.events[opened:closed])

@pytest.mark.parametrize('side',['left','right'])
@pytest.mark.parametrize('measurement_error',[False,True])
def test_weigh_route_never_refetches_scene_after_motion_starts(runtime,side,measurement_error):
    case=runtime(side,measurement_error=measurement_error,lift_for_weigh=True)
    read_scene=case.node.route_scene;updates=[]
    def scene_before_motion_only():
        assert not any(e[0]=='move' for e in case.events), 'Full scene fetch in a running route'
        return read_scene()
    case.node.route_scene=scene_before_motion_only
    def apply(client,request):
        assert client is case.node.pick_apply
        updates.append(deepcopy(request.scene));return NS(success=True)
    case.node.pick_service=apply
    run_weigh_transfer(case.node,case.job)
    opened=case.events.index(('gripper',True));measured=case.events.index(('scale','read'))
    closed=case.events.index(('gripper',False))
    assert opened < case.events.index(('move','scale_retreat')) < measured
    assert measured < case.events.index(('move','scale_regrasp')) < closed
    assert case.job['home_reached'] and case.job['specimen_state']=='on_utm'
    assert len(updates)==2
    from rebot_vr_mock.gripper_assets import contact_names
    for update in updates:
        assert update.is_diff and update.robot_state.is_diff
        assert not update.world.collision_objects and not update.robot_state.attached_collision_objects
        acm=update.allowed_collision_matrix;i=acm.entry_names.index('grasp_search_specimen')
        assert all(acm.entry_values[i].enabled[acm.entry_names.index(n)] for n in contact_names((side,),fingers_only=True))
    first,last=[u.allowed_collision_matrix for u in updates]
    support='cas_scale_pan'
    assert first.entry_values[first.entry_names.index('grasp_search_specimen')].enabled[first.entry_names.index(support)]
    assert not last.entry_values[last.entry_names.index('grasp_search_specimen')].enabled[last.entry_names.index(support)]


def test_cancel_during_measurement_is_not_treated_as_a_scale_failure(runtime, monkeypatch):
    case = runtime()
    def cancelled(*args, **kwargs):
        raise RuntimeError('Operation cancelled')
    monkeypatch.setattr('scale_weigh.collect_stable_weight', cancelled)
    with pytest.raises(RuntimeError, match='Operation cancelled'):
        run_weigh_transfer(case.node, case.job)
    assert ('move', 'carry') not in case.events


@pytest.mark.parametrize('side',['left','right'])
def test_changed_connected_route_does_not_start_another_search_while_holding(runtime,monkeypatch,side):
    from mtc_continuation import continuation_key
    case=runtime(side);case.job.update(run_id='execution',node_id='continuation')
    prepared=run_weigh_transfer(case.node,dict(case.job),scene_override=case.node.route_scene(),plan_only=True)
    prepared['relative'][0,3]+=.05
    case.node.prepared_continuations={continuation_key(case.job):prepared}
    def forbidden(*args,**kwargs):raise AssertionError('Mid-cycle planning is forbidden')
    monkeypatch.setattr('graspnet_mtc_pick.plan_segments',forbidden)
    monkeypatch.setattr('mtc_weigh_transfer.reference_frames',forbidden)
    with pytest.raises(RuntimeError,match='Preplanned continuation changed'):
        run_weigh_transfer(case.node,case.job)
    assert case.events==[]


@pytest.mark.parametrize("side", ["left", "right"])
def test_connected_search_has_fallback_ik_seed_and_altitude(runtime, side):
    case = runtime(side, operation='run')
    run_weigh_transfer(case.node,case.job,scene_override=case.node.route_scene(),plan_only=True)
    heights = set()
    for c in case.planned['candidates']:
        assert c['scale_front_seed'] == c['scale_carry_seed']
        heights.add(round(c['scale_carry']['position'][2]-c['scale_place']['position'][2],3))
    assert heights=={.033,.055}
    assert not case.events
