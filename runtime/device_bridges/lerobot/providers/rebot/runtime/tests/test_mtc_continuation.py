from copy import deepcopy
from mtc_continuation import following_transfer
import pytest


def test_continuation_uses_the_executing_environment(monkeypatch):
    from mtc_continuation import task_api_url
    monkeypatch.setenv('ROS_DOMAIN_ID', '75')
    assert task_api_url() == 'http://127.0.0.1:8789'
    monkeypatch.setenv('ROS_DOMAIN_ID', '73')
    assert task_api_url() == 'http://127.0.0.1:8787'
    monkeypatch.delenv('ROS_DOMAIN_ID')
    assert task_api_url() == 'http://127.0.0.1:8787'


def flow():
    return {'root': {'id': 'sequence', 'type': 'Sequence', 'children': [
        {'id': 'pickup', 'type': 'MtcTransfer', 'params': {'arm': 'right', 'destination': 'held_home', 'operation': 'run'}},
        {'id': 'place', 'type': 'MtcTransfer', 'params': {'arm': 'right', 'source': 'held', 'operation': 'run',
                                                     'mtc': {'grasp_profile': 'weigh_transfer'}}}]}}


def test_explicit_connected_nodes_supply_the_continuation_without_changing_task():
    task = flow(); before = deepcopy(task)
    result = following_transfer(task, 'pickup')
    assert result['id'] == 'place' and task == before
    result['params']['arm'] = 'left'
    assert task == before


def test_no_lookahead_across_arm_mode_or_execution_branch_boundaries():
    for modification in ('arm', 'operation', 'branch', 'interposed'):
        task = flow()
        if modification == 'arm': task['root']['children'][1]['params']['arm'] = 'left'
        if modification == 'operation': task['root']['children'][1]['params']['operation'] = 'plan'
        if modification == 'branch': task['root']['type'] = 'Fallback'
        if modification == 'interposed': task['root']['children'].insert(1, {'id': 'wait', 'type': 'Wait', 'params': {}})
        assert following_transfer(task, 'pickup') is None


def test_confirmed_wrist_bed_survives_pending_overhead_observation():
    pytest.importorskip('moveit_msgs')
    from types import SimpleNamespace as NS
    from grasp_surface_selection import SurfaceSelection
    from rebot_vr_mock.grasp_search import Region
    bed=Region(.84,-.31,0.,.256,surface='printer_right',z=.333)
    view=NS(printer='printer_right',region=bed,revision=48,require_current_surface=lambda:None)
    node=NS(printer_planning_view=view,mtc_transfer={'busy':True},available_surfaces=lambda:{})
    assert SurfaceSelection.read_search_surface(node,'printer_right') == (bed,48)
    def moved():
        raise RuntimeError('Printer workcell changed')
    view.require_current_surface=moved
    with pytest.raises(RuntimeError,match='workcell changed'):
        SurfaceSelection.read_search_surface(node,'printer_right')


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('home', [False, True])
def test_preplan_and_execution_use_saved_printer_endpoint(monkeypatch, side, home):
    pytest.importorskip('moveit_msgs')
    from types import SimpleNamespace as NS
    import numpy as np
    from moveit_msgs.msg import PlanningScene, RobotTrajectory, AttachedCollisionObject, CollisionObject
    from trajectory_msgs.msg import JointTrajectoryPoint
    from grasp_pick import PickMixin
    import mtc_printer_pick as pickup
    from rebot_vr_mock.grasp_search import Region
    scene = PlanningScene()
    scene.robot_state.joint_state.name = [side+'_joint1',side+'_gripper_joint1',side+'_gripper_joint2']
    scene.robot_state.joint_state.position = [0.,.05,.05]
    attachment = AttachedCollisionObject(link_name=side+'_tcp',object=CollisionObject(id='grasp_search_specimen'))
    stages = pickup.ARM_STAGES if home else pickup.ARM_STAGES[:-1]
    paths = {}
    for i, name in enumerate(stages):
        path = RobotTrajectory()
        path.joint_trajectory.joint_names = [side+'_joint1']
        path.joint_trajectory.points = [JointTrajectoryPoint(positions=[float(i+1)])]
        paths[name] = path
    planned, moved, checked = [], [], []
    monkeypatch.setattr(pickup,'fk',lambda *args:{side+'_tcp':np.eye(4)})
    monkeypatch.setattr('mtc_weigh_transfer.run_weigh_transfer',lambda node,job,**kw:planned.append(kw) or {})
    monkeypatch.setattr(pickup,'move_with_lease',lambda node,path,**kw:moved.append(path))
    monkeypatch.setattr(pickup,'plan_segments',lambda view,phase,**kw:checked.extend(kw['held_paths']))
    node = NS(side=side,model=None,place_attachment=lambda target:attachment,
        pick_end_state=PickMixin.pick_end_state,log=lambda *args,**kw:None,
        pick_check=lambda:({},{}),pick_gripper=lambda opening:True,pick_apply=None,pick_scene=None,
        pick_service=lambda *args:NS(success=True,scene=deepcopy(scene)),route_scene=lambda:deepcopy(scene),
        pick_live_start=lambda state:state,pick_attach_object=lambda **kw:None,
        publish=lambda:None)
    job={'side':side,'node_id':'next','run_id':'run'}
    pickup.prepare_continuation(node,job,scene,scene,list(paths.values()),{'arm_stages':list(stages)},.025)
    assert planned[0]['scene_override'].robot_state.joint_state.position[0] == len(stages)
    scene.robot_state.attached_collision_objects = [attachment]
    view=NS(require_current_surface=lambda:None,region=Region(.8,0,0,.256,surface='printer_'+side,z=.3))
    pickup.execute_route(node,job,view,scene,np.eye(4),.025,paths)
    assert moved == list(paths.values())
    assert checked == [paths[name] for name in stages[2:]]
    assert job['home_reached'] is home and job['exit_reached']


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('endpoint', ['exit', 'observation', 'home'])
def test_printer_withdrawal_runs_one_preplanned_path_after_contact(monkeypatch, side, endpoint):
    pytest.importorskip('moveit_msgs')
    from types import SimpleNamespace as NS
    import numpy as np
    import mtc_printer_pick as pickup
    from moveit_msgs.msg import RobotState
    events = []
    attachment = NS(object=NS(id='specimen'), link_name=side+'_tcp')
    state = RobotState()
    stages = ['pregrasp', 'grasp', 'lift', 'exit'] + ([] if endpoint == 'exit' else [endpoint])
    paths = {name: object() for name in stages}
    merged, lift_check, tail_check = object(), object(), object()
    report = {'_continuous_paths': {'lift': dict(targets=stages[2:], trajectory=merged,
                                               validation_paths=[lift_check, tail_check])}}
    node = NS(side=side, model=None, pick_object=object(),
        pick_check=lambda: ({}, {}), pick_apply=None, pick_scene=None,
        pick_service=lambda *_: NS(success=True, scene=NS(robot_state=state)),
        route_scene=lambda: NS(robot_state=state), pick_live_start=lambda value: value,
        place_attachment=lambda _: attachment, pick_attach_object=lambda **_: events.append('attach'),
        pick_gripper=lambda _: events.append('close') or True)
    monkeypatch.setattr(pickup, 'set_phase', lambda *_: None)
    monkeypatch.setattr(pickup, 'fk', lambda *_: {side+'_tcp': np.eye(4)})
    monkeypatch.setattr(pickup, 'payload_attachments', lambda _: [attachment])
    monkeypatch.setattr(pickup, 'native_support', lambda _: None)
    monkeypatch.setattr(pickup, 'plan_segments',
        lambda *_, **kw: events.append(('validate', kw['held_paths'])))
    monkeypatch.setattr(pickup, 'move_with_lease',
        lambda node, path, **kw: events.append(('move', path, kw['settle'])))
    view = NS(require_current_surface=lambda: None, region=None)
    job = {}
    pickup.execute_route(node, job, view, object(), np.eye(4), .03, paths, report)
    assert events == [('move', paths['pregrasp'], False), ('move', paths['grasp'], True),
                      'close', 'attach', ('validate', [lift_check, tail_check]),
                      ('move', merged, endpoint == 'home')]
    assert job['home_reached'] is (endpoint == 'home') and job['exit_reached']


def test_native_continuous_report_loads_the_same_preplanned_validation_fragments(monkeypatch, tmp_path):
    pytest.importorskip('moveit_msgs')
    import json
    import threading
    from types import SimpleNamespace as NS
    from pathlib import Path
    from moveit_msgs.msg import PlanningScene, RobotTrajectory
    from rclpy.serialization import serialize_message
    from trajectory_msgs.msg import JointTrajectoryPoint
    import graspnet_mtc_pick as pickup
    folder = tmp_path / '.runtime/task-console'
    folder.mkdir(parents=True)
    monkeypatch.setattr(pickup, 'ROOT', tmp_path)
    monkeypatch.setattr(pickup, 'validate_support_scene', lambda *_: None)
    paths = []
    for value in range(8):
        path = RobotTrajectory()
        path.joint_trajectory.joint_names = ['right_joint1']
        path.joint_trajectory.points = [JointTrajectoryPoint(positions=[float(value)])]
        paths.append(path)

    def planned(mounted, stop):
        host = folder / Path(mounted).name
        (host/'result.json').write_text(json.dumps(dict(index=0, segments=5, continuous_segments=[
            dict(targets=['lift', 'exit', 'home'], validation_segments=2)])))
        for i, path in enumerate(paths[:5]):
            (host/f'segment-{i}.cdr').write_bytes(serialize_message(path))
        (host/'continuous-0.cdr').write_bytes(serialize_message(paths[5]))
        for i, path in enumerate(paths[6:]):
            (host/f'continuous-0-validation-{i}.cdr').write_bytes(serialize_message(path))

    node = NS(side='right', region=None, require_current_surface=lambda: None,
              stop_event=threading.Event(), pick_planner=NS(plan=planned))
    _, loaded, report = pickup._plan_segments_once(node, 'printer_pick_home',
        scene_override=PlanningScene(), mtc={})
    joined = report['_continuous_paths']['lift']
    assert loaded == paths[:5] and joined['trajectory'] == paths[5]
    assert joined['validation_paths'] == paths[6:]
