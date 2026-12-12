"""Catch sign/units errors, fabricated zero readings and accidental bus writes."""
from rebot_vr_mock.gripper_width import open_position
import math
import importlib.util
import time
import threading
from pathlib import Path
from types import SimpleNamespace
import pytest
from rebot_vr_mock.hardware_observation import positions_to_joints, resolve_channels, PositionReader


def test_ros_positions_keep_motor_radians_and_symmetric_finger_travel():
    names, positions = positions_to_joints('left', [.1, .2, .3, -.4, .5, -.6, 2.5])
    assert names == ['left_joint1', 'left_joint2', 'left_joint3', 'left_joint4',
                     'left_joint5', 'left_joint6', 'left_gripper_joint1', 'left_gripper_joint2']
    assert positions == pytest.approx([.1, .2, .3, -.4, .5, -.6] + [2.5*.05/open_position('left')]*2)


@pytest.mark.parametrize('raw', [-.1, 7.1])
def test_gripper_visualization_preserves_signed_measured_travel(raw):
    _, positions = positions_to_joints('right', [-.001, 0., 0., 0., 0., 0., raw])
    assert positions[0] == -.001  # Do not hide physical zero/limit mismatch.
    assert positions[-2:] == pytest.approx([raw*.05/open_position('right')]*2)


@pytest.mark.parametrize('raw', [[0.]*6, [0.]*8, [math.nan]+[0.]*6, [0.]*6+[math.inf]])
def test_incomplete_or_invalid_motor_data_cannot_become_a_pose(raw):
    with pytest.raises(ValueError):
        positions_to_joints('left', raw)


def test_usb_serial_selects_side_when_can_names_swap(tmp_path):
    for name, serial in [('can8', 'LEFT'), ('can0', 'RIGHT')]:
        usb = tmp_path / 'usb' / name
        (usb / 'interface').mkdir(parents=True)
        (usb / 'serial').write_text(serial)
        (tmp_path / 'net' / name).mkdir(parents=True)
        (tmp_path / 'net' / name / 'device').symlink_to(usb / 'interface')
    assert resolve_channels({'left': 'LEFT', 'right': 'RIGHT'}, tmp_path / 'net') == {'left': 'can8', 'right': 'can0'}
    with pytest.raises(RuntimeError):
        resolve_channels({'left': 'MISSING', 'right': 'RIGHT'}, tmp_path / 'net')


def test_reader_only_uses_position_queries_and_closes_bus_before_handles():
    events = []
    class Motor:
        def __init__(self, mid): self.mid = mid
        def robstride_get_param_f32_host_id(self, register, host, timeout):
            assert register == 0x7019 and host == 0xFD and timeout == 100
            events.append(('read', self.mid))
            return self.mid * .1
        def robstride_get_param_f32(self, register, timeout):
            return self.robstride_get_param_f32_host_id(register, 0xFD, timeout)
        def close(self): events.append(('motor_close', self.mid))
    class Controller:
        def __init__(self, channel): assert channel == 'can7'
        def add_robstride_motor(self, mid, host, model):
            assert host == 0xFD and model == ('rs-06' if mid <= 3 else 'rs-00')
            return Motor(mid)
        def close_bus(self): events.append(('bus_close',))
        def close(self): events.append(('controller_close',))
    reader = PositionReader('can7', Controller)
    assert reader.read() == pytest.approx([.1, .2, .3, .4, .5, .6, .7])
    reader.close()
    assert sorted(events[:7]) == [('read', i) for i in range(1, 8)]
    assert events[7:] == [('bus_close',)] + [('motor_close', i) for i in range(1, 8)] + [('controller_close',)]


@pytest.mark.parametrize('fail_one', [False, True])
def test_batch_queries_overlap_but_finish_before_return_or_cleanup(fail_one):
    barrier = threading.Barrier(7, timeout=1.)
    completed = set()
    class Motor:
        def __init__(self, mid): self.mid = mid
        def robstride_get_param_f32_host_id(self, register, host, timeout):
            barrier.wait()  # Sequential polling fails here, independent of wall-clock speed.
            try:
                if fail_one and self.mid == 1:
                    raise RuntimeError('missing motor response')
                time.sleep((8-self.mid)*.001)  # Finish in a different order than motor IDs.
                return self.mid * .1
            finally:
                completed.add(self.mid)
        def robstride_get_param_f32(self, register, timeout):
            return self.robstride_get_param_f32_host_id(register, 0xFD, timeout)
        def close(self): assert completed == set(range(1,8))
    class Controller:
        def __init__(self, channel): pass
        def add_robstride_motor(self, mid, host, model): return Motor(mid)
        def close_bus(self): assert completed == set(range(1,8))
        def close(self): pass
    reader = PositionReader('can7', Controller)
    if fail_one:
        with pytest.raises(RuntimeError, match='missing motor response'):
            reader.read()
    else:
        assert reader.read() == pytest.approx([.1,.2,.3,.4,.5,.6,.7])
    assert completed == set(range(1,8))
    reader.close()


@pytest.mark.parametrize('fault', ['missing', 'stale', 'duplicate', None])
def test_publisher_only_emits_new_complete_fresh_measurements(fault):
    pytest.importorskip('rclpy')
    import threading
    path = Path(__file__).resolve().parents[1] / 'tools/read_hardware_state.py'
    spec = importlib.util.spec_from_file_location('read_hardware_state', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    start = time.monotonic() - .06
    samples = {side: (start, 12_345_678_900, [.1]*6+[2.5], .057) for side in ('left', 'right')}
    last = {}
    if fault == 'missing': samples.pop('right')
    if fault == 'stale': samples['right'] = (start-1., 11_345_678_900, [.1]*7, .057)
    if fault == 'duplicate': last['left'] = start
    output = []
    state = SimpleNamespace(lock=threading.Lock(), samples=samples, last_published=last,
                            publisher=SimpleNamespace(publish=output.append), count=0)
    module.Observer.publish(state)
    if fault:
        assert output == []
    else:
        assert len(output) == 1
        assert output[0].header.stamp.sec == 12
        assert output[0].header.stamp.nanosec == 345_678_900
        assert len(output[0].name) == 16
        assert list(output[0].velocity) == list(output[0].effort) == []
