"""Pickup uses one specimen frame and the saved model without measuring the bed."""
from types import SimpleNamespace as NS
import threading
import time

import numpy as np
import pytest

pytest.importorskip('moveit_msgs')
import mtc_printer_pick as pickup


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('physical', [False, True])
def test_planner_sees_home_endpoint_while_empty_arm_is_returning(monkeypatch, side, physical):
    from concurrent.futures import ThreadPoolExecutor
    from moveit_msgs.msg import RobotState, RobotTrajectory
    from trajectory_msgs.msg import JointTrajectoryPoint
    other = 'left' if side == 'right' else 'right'
    view_state = RobotState()
    view_state.joint_state.name = [side+'_joint1', other+'_joint1']
    view_state.joint_state.position = [.8, .3]
    path = RobotTrajectory()
    path.joint_trajectory.joint_names = [side+'_joint1']
    path.joint_trajectory.points = [JointTrajectoryPoint(positions=[.00004])]
    source = NS(robot_state=view_state)
    node = NS(route_scene=lambda: source, pick_live_start=lambda state: state,
              assert_scan_empty=lambda: None, pick_check=lambda: None, log=lambda *a, **kw: None, side=side)
    moving, release = threading.Event(), threading.Event()
    def move(current, trajectory):
        assert current is node and trajectory is path
        moving.set()
        assert release.wait(2.)
    monkeypatch.setattr(pickup, 'move_with_lease', move)
    departure = pickup.HomeDeparture()
    with ThreadPoolExecutor(max_workers=2) as pool:
        snapshot, motion = departure.start(pool, node, NS(require_current_surface=lambda: None),
                                           NS(home_path=path), physical, None, None)
        future = snapshot.result(timeout=2.)
        assert list(future.robot_state.joint_state.position) == [.00004, .3]
        assert list(source.robot_state.joint_state.position) == [.8, .3]
        if physical:
            assert moving.wait(1.) and not motion.done()
        release.set()
        motion.result(timeout=2.)
    assert departure.sent is physical and departure.reached is physical


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('backend', ['graspnet', 'yolo_foundationpose'])
@pytest.mark.parametrize('physical', [True, False])
@pytest.mark.parametrize('authored', [False, True])
def test_pickup_uses_saved_model_without_bed_measurement(monkeypatch, tmp_path, side, backend, physical, authored):
    calls = []
    capture_started = threading.Event()
    inference_started = threading.Event()
    other = 'right' if side == 'left' else 'left'
    printer = 'printer_' + side
    joints = {f'{arm}_joint{i}': 0. for arm in (side, other) for i in range(1, 7)}
    frame = {'joints': joints, 'time': time.time()}
    folder = tmp_path / ('printer-specimen-' + side)
    layout = {'revision': 7, 'bed_revision': 4}
    view = NS(revision=7, bed_revision=4, region=NS(z=.220), require_current_surface=lambda: None)
    measurement = {'bed_revision': 4, 'bed_down_mm': pickup.BED_ZERO_MM - 220.}
    observation = NS(printer=printer, side=side, camera=np.eye(4), layout_revision=7,
                     bed_revision=4, path='exterior', home_path='home')
    node = NS(side=side, other=other, run_dir=tmp_path, model=None, moving=False,
              stop_event=threading.Event(), route_cleanup_token=None,
              state=lambda *_: ({'raw': {side: [0.] * 6 + [20.]}}, joints),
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
    monkeypatch.setattr(pickup, 'plan_observation', lambda *_, **__: observation)
    monkeypatch.setattr(pickup, 'move_with_lease', lambda _, path, **__: calls.append(path))

    def capture(_, arm, path):
        assert arm == side and path == folder
        calls.append('capture')
        capture_started.set()
        return frame

    def measure(actual_layout, surface, arm, path, **_):
        assert actual_layout is layout and surface == printer and arm == side and path == folder
        calls.append('measure')
        return measurement

    def apply(_, reading):
        assert reading is measurement
        calls.append('apply')
        return measurement

    def infer(_, path, region, actual_layout, reading, surface, reference):
        inference_started.set()
        assert path == folder and region is view.region and actual_layout is layout
        assert reading is None and surface == printer and reference is frame['joints']
        assert calls.count('capture') == 1
        assert 'measure' not in calls and 'apply' not in calls
        calls.append(backend)
        raise RuntimeError('inference reached')

    monkeypatch.setattr(pickup, 'capture_frame', capture)
    monkeypatch.setattr(pickup, 'measure_pickup_bed', measure, raising=False)
    monkeypatch.setattr(pickup, 'apply_observed_bed', apply, raising=False)
    monkeypatch.setattr(pickup, 'graspnet_observation' if backend == 'graspnet' else 'foundation_observation', infer)
    monkeypatch.setattr(pickup, 'execute_route', lambda *_: pytest.fail('No completed route'))
    job = dict(source=printer, side=side, operation='run' if physical else 'plan', vision_backend=backend)
    if authored:
        import home_motion
        job['mtc'] = {'branches': []}
        monkeypatch.setattr(home_motion, 'home_scene', lambda _: None)
        monkeypatch.setattr(home_motion, 'joint_request', lambda *_: NS(goal_constraints=[NS(joint_constraints=[])]))
        def plan_home(*_):
            if physical:
                assert capture_started.wait(.5), 'Capture must overlap plan-only return preparation'
                assert inference_started.wait(.5), 'Inference must not wait for the empty HOME plan'
            calls.append('prepare_home')
            return 'home'
        monkeypatch.setattr(home_motion, 'plan', plan_home)
    with pytest.raises(RuntimeError, match='inference reached'):
        pickup.run_printer_pick(node, job)
    if authored:
        assert calls == (['capture', backend, 'prepare_home', 'home'] if physical
                         else ['prepare_home', 'capture', backend])
    else:
        assert calls == (['exterior', 'capture', backend, 'home'] if physical
                         else ['capture', backend])
