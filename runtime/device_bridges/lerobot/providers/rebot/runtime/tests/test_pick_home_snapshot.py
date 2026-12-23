"""Two concurrent planners need one fresh world, not two overlapping ROS calls."""
from types import SimpleNamespace as NS
import threading
import time

import numpy as np
import pytest

pytest.importorskip('moveit_msgs')
import home_motion
import moveit_motion
import mtc_printer_pick as pickup


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('failure', ['home', 'perception', 'both', 'snapshot', 'unfamiliar'])
def test_one_snapshot_during_preplanning(monkeypatch, tmp_path, side, failure):
    other = 'right' if side == 'left' else 'left'
    printer = 'printer_' + side
    joints = {f'{arm}_joint{i}': 0. for arm in (side, other) for i in range(1, 7)}
    layout = {'revision': 4, 'bed_revision': 7}
    view = NS(revision=4, bed_revision=7, region=NS(z=.220), require_current_surface=lambda: None)
    calls, moves = [], []
    scene = NS(token=object())
    captured = threading.Event()
    inferred = threading.Event()
    def snapshot():
        assert captured.is_set()
        calls.append('scene')
        if failure == 'snapshot':
            raise RuntimeError('scene unavailable')
        return scene
    def support(_, strict_side=None, *, source=None):
        assert (source if source is not None else snapshot()) is scene
        return 'support'
    def plan(_, request, diff):
        calls.append('plan')
        assert diff == 'support'
        assert inferred.wait(2.)
        if failure in ('home', 'both'):
            raise moveit_motion.PlanningFailure('MoveIt code 99999')
        return 'return'
    node = NS(side=side, other=other, run_dir=tmp_path, model=None, moving=False, recovery_required=False,
              stop_event=threading.Event(), route_cleanup_token=None, pick_planner=object(),
              state=lambda *_: ({'raw': {side: [0.] * 6 + [20.]}}, joints), route_scene=snapshot,
              select_arm=lambda arm: None, assert_scan_empty=lambda: None,
              wait_wrist_ready=lambda: None, route_lease=lambda *_: None,
              finish_route_lease=lambda: None, publish=lambda: None,
              draw_region=lambda: None, log=lambda *_, **__: None)
    monkeypatch.setattr(pickup, 'd555_layout', lambda *_: layout)
    monkeypatch.setattr(pickup, '_checked_layout', lambda *_: layout)
    monkeypatch.setattr(pickup, '_PrinterPlanningView', lambda *_: view)
    monkeypatch.setattr(pickup, '_printer', lambda *_: (np.eye(4), .220))
    monkeypatch.setattr(pickup, '_require_view', lambda *_args, **_kw: None)
    monkeypatch.setattr(pickup, 'fk', lambda *_: {side + '_camera_color_optical_frame': np.eye(4)})
    monkeypatch.setattr(pickup, 'move_with_lease', lambda _, path, **__: moves.append(path))
    monkeypatch.setattr(pickup, 'execute_route', lambda *_: pytest.fail('no pickup on error'))
    monkeypatch.setattr(home_motion, 'home_scene', support)
    monkeypatch.setattr(home_motion, 'plan', plan)
    def capture(_, arm, path):
        captured.set()
        return {'joints': joints, 'time': time.time()}
    monkeypatch.setattr(pickup, 'capture_frame', capture)
    def infer(*args):
        inferred.set()
        if failure == 'unfamiliar':
            raise LookupError('unknown camera pipeline failure')
        if failure in ('perception', 'both'):
            raise RuntimeError('perception failed')
        if failure == 'snapshot':
            return None, [], [], []
        raise AssertionError('incorrect test branch')
    monkeypatch.setattr(pickup, 'graspnet_observation', infer)
    if failure == 'home':
        def success(*args, **kwargs):
            inferred.set()
            snapshot_future = kwargs.get('scene_pending')
            assert (snapshot_future.result() if snapshot_future is not None else snapshot()) is scene
            return None, None, None, None, {'mtc_graph': {}}
        monkeypatch.setattr(pickup, 'specimen_route', success)
    job = dict(source=printer, side=side, operation='run', vision_backend='graspnet', mtc={'branches': []})
    with pytest.raises(RuntimeError) as err:
        pickup.run_printer_pick(node, job)
    msg = str(err.value)
    assert 'empty home return failed' not in msg
    assert msg.count('99999') == int(failure in ('home', 'both'))
    assert msg.count('perception failed') == int(failure in ('perception', 'both'))
    assert msg.count('scene unavailable') == int(failure == 'snapshot')
    assert calls.count('scene') == 1
    assert calls.count('plan') == int(failure != 'snapshot')
    assert moves == (['return'] if failure in ('perception', 'unfamiliar') else [])
    assert node.recovery_required == (failure not in ('perception', 'unfamiliar'))
    if failure in ('home', 'both'):
        assert 'empty HOME preplanning' in msg and 'no return sent' in msg
