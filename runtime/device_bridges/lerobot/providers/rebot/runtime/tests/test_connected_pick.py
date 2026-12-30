"""The first fully solved continuation wins without publishing trial trajectories."""
import json
import threading
import time
from types import SimpleNamespace as NS

import pytest

from connected_pick import ContinuationLane, plan_connected


def test_competing_continuations_reject_and_cancel(tmp_path):
    waiting = threading.Barrier(3, timeout=3)
    canceled = threading.Event()

    def prepare(lane):
        waiting.wait()
        if lane.folder.name == 'candidate_0':
            raise RuntimeError('MTC planning failed: UTM unreachable')
        try:
            lane.plan('/data/graspnet-mtc-transfer', lambda: False)
        except InterruptedError:
            canceled.set()
            raise

    def read(path):
        deadline = time.monotonic() + 3
        while not path.is_file():
            assert time.monotonic() < deadline
            time.sleep(.002)
        return json.loads(path.read_text())

    def native(mounted, stopped):
        assert not stopped()
        folders = [tmp_path / f'candidate_{i}' for i in range(3)]
        for folder in folders:
            folder.mkdir()
            (folder / 'pickup.ready').touch()
        assert read(folders[0] / 'request-0') == dict(accepted=False, error='UTM unreachable')
        for folder in folders[1:]:
            assert read(folder / 'request-0')['directory'] == '/data/graspnet-mtc-transfer'
        reply = folders[1] / 'reply-0'
        temp = reply.with_suffix('.tmp')
        temp.write_text('{"ok": true}')
        temp.replace(reply)
        assert read(folders[1] / 'request-1') == dict(accepted=True)

    plan_connected(NS(plan=native), tmp_path, '/data/graspnet-mtc-test', lambda: False, prepare)
    assert canceled.is_set()
    assert not (tmp_path / 'candidate_2/request-1').exists()


def test_reuse_requires_the_original_world_and_full_state(tmp_path):
    lane = ContinuationLane(tmp_path, threading.Event())
    wall = object()
    scene = NS(world=NS(collision_objects=[wall], octomap=object()), robot_state=NS(is_diff=False))
    lane.world = (scene.world.octomap, (wall,))
    assert lane.same_world(scene)
    scene.robot_state.is_diff = True
    assert not lane.same_world(scene)
    scene.robot_state.is_diff = False
    scene.world.collision_objects = [object()]
    assert not lane.same_world(scene)


@pytest.mark.parametrize('can_queue', [True, False])
def test_nested_weigh_queue_matches_the_native_worker(tmp_path, monkeypatch, can_queue):
    pytest.importorskip('moveit_msgs.msg')
    import graspnet_mtc_pick as bridge
    rows = list(range(768))
    calls = []
    finished = threading.Event()

    def solve(node, phase, **goals):
        calls.append(goals)
        if goals.get('rank_only') and not goals.get('plan_after_rank'):
            return dict(candidates=rows, unique_goals=70, feasible_pairs=64)
        return 0, [], {'ranking': dict(unique_goals=70, feasible_pairs=64)}

    def prepare(lane):
        node = NS(stop_event=threading.Event(), log=lambda *a, **k: None, pick_planner=lane)
        bridge.plan_segments(node, 'weigh_transfer', candidates=rows, mtc={'branches': [{}]})
        finished.set()

    def native(mounted, stopped):
        folder = tmp_path/'candidate_0'
        folder.mkdir()
        (folder/'pickup.ready').touch()
        assert finished.wait(3)

    monkeypatch.setattr(bridge, '_plan_segments_once', solve)
    planner = NS(plan=native, candidate_queue=can_queue, plan_after_rank=True)
    plan_connected(planner, tmp_path, '/data/graspnet-mtc-test', lambda: False, prepare)
    assert calls[0]['candidates'] == rows
    if can_queue:
        assert len(calls) == 1 and calls[0]['plan_after_rank']
    else:
        assert len(calls) == 2 and calls[1]['candidates'] == rows[:60]


@pytest.mark.parametrize('side', ['left', 'right'])
def test_only_winner_publishes_one_blended_route(side):
    msgs = pytest.importorskip('moveit_msgs.msg')
    from mtc_printer_pick import _publish_connected
    from mtc_continuation import continuation_key
    job = dict(run_id='replay', node_id='weigh', side=side)
    published = []
    node = NS(paths=NS(publish=published.append), prepared_continuations={})
    scene = msgs.PlanningScene()
    def path(name):
        trajectory = msgs.RobotTrajectory()
        trajectory.joint_trajectory.header.frame_id = name
        return trajectory
    pickup = [path('grasp'), path('lift'), path('exit')]
    report = dict(arm_stages=['grasp','lift','exit'], _continuous_paths={
        'lift': dict(targets=['lift','exit'], trajectory=path('blended'))})
    _publish_connected(node, scene, pickup, report, job)
    assert not published
    tail = ['scale_place','scale_regrasp','place','home']
    node.prepared_continuations[continuation_key(job)] = dict(
        solution=(2, list(map(path, tail)), dict(arm_stages=tail)))
    _publish_connected(node, scene, pickup, report, job)
    assert len(published) == 1
    assert [t.joint_trajectory.header.frame_id for t in published[0].trajectory] == ['grasp','blended',*tail]


@pytest.mark.parametrize('phase', ['approach', 'transfer', 'printer_pick_home', 'weigh_transfer'])
def test_resident_fallbacks_share_one_queue_beyond_sixty(monkeypatch, phase):
    pytest.importorskip('moveit_msgs.msg')
    import graspnet_mtc_pick as bridge
    calls = []
    def plan(node, phase, **goals):
        calls.append(goals)
        return (75, [], {'ranking': {}})
    monkeypatch.setattr(bridge, '_plan_segments_once', plan)
    node = NS(stop_event=threading.Event(), log=lambda *a, **k: None,
              pick_planner=NS(candidate_queue=True, plan_after_rank=True))
    choices = list(range(95))
    assert bridge.plan_segments(node, phase, candidates=choices)[0] == 75
    assert len(calls) == 1 and calls[0]['candidates'] == choices
    if phase == 'weigh_transfer':
        assert calls[0]['plan_after_rank']


def test_ordered_alternatives_keep_their_existing_graph(monkeypatch):
    pytest.importorskip('moveit_msgs.msg')
    import graspnet_mtc_pick as bridge
    calls = []
    node = NS(stop_event=threading.Event(), pick_planner=NS(candidate_queue=True))
    def plan(node, phase, **goals):
        calls.append(goals['candidates'])
        if len(calls) == 1:
            raise RuntimeError('MTC planning failed: unreachable')
        return 'next'
    monkeypatch.setattr(bridge, '_plan_segments_once', plan)
    assert bridge.plan_segments(node, 'transfer', candidates=list(range(71)),
                                mtc={'strategy': 'alternatives'}) == 'next'
    assert calls == [list(range(60)), list(range(60, 71))]
