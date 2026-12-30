"""Offline coverage for the resident planner, dispatch order and CPU fallback."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import threading
from unittest.mock import Mock

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))


def test_solver_leaves_fast_cores_free_without_expanding_inherited_mask(tmp_path, monkeypatch):
    import pick_planner_worker as worker
    allowed = set(range(20))
    monkeypatch.setattr(worker.os, 'sched_getaffinity', lambda _: allowed, raising=False)
    assert not worker.planner_cpu_list(tmp_path)
    for cpu in allowed:
        folder = tmp_path / f'cpu{cpu}'
        (folder / 'topology').mkdir(parents=True)
        (folder / 'cpufreq').mkdir()
        (folder / 'topology/cluster_id').write_text(str(cpu//10))
        (folder / 'cpufreq/cpuinfo_max_freq').write_text('3900000' if cpu%10 >= 5 else '2808000')
    assert set(map(int, worker.planner_cpu_list(tmp_path).split(','))) == allowed - {9,19}
    from feedback_cpus import bind_feedback_publisher
    apply = Mock()
    monkeypatch.setattr(worker.os, 'sched_setaffinity', apply, raising=False)
    bind_feedback_publisher(tmp_path)
    apply.assert_called_once_with(0, {9, 19})
    apply.side_effect = OSError('cpuset changed')
    bind_feedback_publisher(tmp_path)
    apply.reset_mock()
    allowed.remove(5)
    bind_feedback_publisher(tmp_path)
    apply.assert_not_called()
    assert set(map(int, worker.planner_cpu_list(tmp_path).split(','))) == allowed - {19}
    allowed.remove(15)
    assert not worker.planner_cpu_list(tmp_path)


def test_missing_gpu_does_not_launch_any_process(tmp_path, monkeypatch):
    from curobo_resident import ResidentCuRobo
    monkeypatch.delenv('REBOT_CUROBO_PYTHON', raising=False)
    gpu = ResidentCuRobo(tmp_path)
    gpu.start(tmp_path, tmp_path/'log')
    assert gpu.status()['state'] == 'not_installed'
    monkeypatch.setenv('REBOT_CUROBO_PYTHON', '')
    gpu.start(tmp_path, tmp_path/'log')
    assert gpu.status()['state'] == 'disabled'
    assert not (tmp_path/'log').exists()


def test_gpu_child_is_owned_reused_and_reaped(tmp_path, monkeypatch):
    from curobo_resident import ResidentCuRobo
    monkeypatch.setenv('REBOT_CUROBO_PYTHON', sys.executable)
    (tmp_path/'tools').mkdir()
    (tmp_path/'tools/curobo_worker.py').write_text('import time; time.sleep(30)')
    gpu = ResidentCuRobo(tmp_path)
    (tmp_path/'gpu.json').write_text('{"state":"ready"}')
    try:
        gpu.start(tmp_path, tmp_path/'log')
        child = gpu.process
        assert gpu.status()['state'] == 'loading'
        (tmp_path/'gpu.json').write_text('{"state":"ready"}')
        gpu.start(tmp_path, tmp_path/'log')
        assert gpu.process is child and gpu.status()['state'] == 'ready'
    finally:
        gpu.close()
    assert child.poll() is not None and gpu.status()['state'] == 'unloaded'


def test_bounded_screen_preserves_retries_and_successes():
    from specimen_face_grasp import _successful_reachability
    calls = []
    def solve(_):
        pytest.fail('Unexpected sequential query')
    def batch(values):
        previous = len(calls)
        assert 0 < len(values) <= 8
        calls.extend(values)
        return [previous + i > 0 for i in range(len(values))]
    solve.batch = batch
    screen = _successful_reachability(solve)
    poses = [np.eye(4)*i for i in range(20)]
    answers = screen.batch([poses[0]]*3 + poses[1:])
    assert answers == [False] + [True]*21
    assert screen(poses[0])
    assert len(calls) == 21


@pytest.mark.parametrize('side', ['left', 'right'])
def test_batch_preserves_face_and_raw_candidates(side):
    pytest.importorskip('moveit_msgs')
    from specimen_face_grasp import specimen_face_choices
    from rebot_vr_mock.grasp_search import Region
    from scipy.spatial.transform import Rotation
    box = np.eye(4)
    box[:3, 3] = [.22, 0., .025]
    source = Region(.2725, 0., 0., .545, surface='table', depth=.9)
    raw = []
    for yaw in (0, 10, 35, 80, 180):
        target = box.copy()
        target[:3, :3] = Rotation.from_euler('xyz', [7,24,yaw], degrees=True).as_matrix()
        raw.append((np.array([.9,.05]), target, target, {}))
    def solve(target):
        return target[0, 0] > .1
    def run():
        return specimen_face_choices(box, np.array([.051,.051,.05]), source, .05,
                                     candidates=raw, side=side, reachable=solve)
    serial, first = run()
    solve.batch = lambda values: list(map(solve, values))
    parallel, second = run()
    assert serial and serial == parallel and list(first) == list(second)
    for i in first:
        np.testing.assert_array_equal(first[i][1], second[i][1])


def test_ik_cancellation_removes_all_inflight_requests():
    pytest.importorskip('moveit_msgs')
    from grasp_pick import PickMixin
    client = Mock()
    futures = [Mock() for _ in range(3)]
    for future in futures:
        future.done.return_value = False
    client.call_async.side_effect = futures
    node = NS(side='left', pick_ik=client, stop_event=threading.Event(),
              await_future=Mock(side_effect=InterruptedError()))
    with pytest.raises(InterruptedError):
        PickMixin.pick_candidate_batch(node, [np.eye(4)]*3, {'left_joint1': 0.})
    assert client.remove_pending_request.call_count == 3
    for future in futures:
        future.cancel.assert_called_once()
    for call in client.call_async.call_args_list:
        request = call.args[0].ik_request
        assert request.avoid_collisions and request.group_name == 'left_arm'
        assert request.timeout.nanosec == 200000000


@pytest.mark.parametrize('count, fused, calls', [(4, True, 1), (4, False, 2), (61, True, 2)])
def test_rank_fusion_keeps_legacy_and_multigraph_order(monkeypatch, count, fused, calls):
    pytest.importorskip('moveit_msgs')
    import graspnet_mtc_pick as pick
    node = NS(pick_planner=NS(plan_after_rank=fused), stop_event=threading.Event(), log=Mock())
    inputs = []
    def once(node, phase, **goals):
        inputs.append(goals)
        if goals.get('rank_only') and not goals.get('plan_after_rank'):
            return dict(candidates=goals['candidates'][::-1], unique_goals=2, feasible_pairs=1)
        return 1, [], dict(ranking=dict(unique_goals=2, feasible_pairs=1))
    monkeypatch.setattr(pick, '_plan_segments_once', once)
    pick.plan_segments(node, 'weigh_transfer', candidates=list(range(count)))
    assert len(inputs) == calls
    if calls == 1:
        assert inputs[0]['plan_after_rank']
    else:
        assert inputs[-1]['candidates'] == list(reversed(range(count)))[:60]


def test_concurrent_curobo_requests_deduplicate_only_matching_scenes():
    import json
    from curobo_worker import solve_pending

    # Each pair is a distinguishable stub. Replies follow the requesting
    # task's order even when the CUDA batch was assembled from several tasks.
    planner = NS(names=['joint'], solve=Mock(side_effect=lambda pairs, boxes: [p[1] for p in pairs]))
    clients = [Mock() for _ in range(4)]
    def request(i, goals, boxes):
        return clients[i], dict(side='left', names=planner.names, boxes=boxes,
                                pairs=[[[0], [goal]] for goal in goals])
    clients[3].sendall.side_effect = BrokenPipeError
    solve_pending({'left': planner}, [
        request(0, [1, 2, 3], []), request(3, [2], []),
        request(1, [3, 4, 5], []), request(2, [2], [[9]])])
    assert [len(c.args[0]) for c in planner.solve.call_args_list] == [4, 1, 1]
    assert [json.loads(c.sendall.call_args.args[0]) for c in clients[:3]] == [
        [[1], [2], [3]], [[3], [4], [5]], [[2]]]


def test_gpu_uses_separate_batches_for_different_arms():
    from curobo_worker import solve_pending
    planners = {s: NS(names=[s], solve=Mock(return_value=[[]])) for s in ('left', 'right')}
    solve_pending(planners, [(Mock(), dict(side=s, names=[s], boxes=[], pairs=[[[0],[1]]]))
                             for s in planners])
    for p in planners.values():
        p.solve.assert_called_once()


@pytest.mark.parametrize('side', ['left', 'right'])
def test_pose_queue_preserves_indices_and_handles_canceled_clients(side):
    import json
    from curobo_worker import solve_pending
    results = [[], [[0], [2]], [[0], [3]], []]
    planner = NS(names=['joint'], solve_poses=Mock(return_value=results),
                 solve=Mock(return_value=[[[1], [2]]]))
    start, goals = [[0]] * 4, [[i] for i in range(4)]
    pose = dict(side=side, names=planner.names, starts=start, poses=goals, boxes=[])
    joint = dict(side=side, names=planner.names, pairs=[[[1], [2]]], boxes=[])
    gone, current, other = Mock(), Mock(), Mock()
    gone.sendall.side_effect = BrokenPipeError
    solve_pending({side: planner}, [(gone, pose), (current, pose), (other, joint)])
    planner.solve_poses.assert_called_with(start, goals, [])
    assert json.loads(current.sendall.call_args.args[0]) == results
    assert json.loads(other.sendall.call_args.args[0]) == [[[1], [2]]]
    with pytest.raises(ValueError, match='Joint order'):
        solve_pending({side: planner}, [(current, dict(pose, names=['other']))])
    assert planner.solve_poses.call_count == 2
