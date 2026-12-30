"""Replay inert position samples. Neither a ROS node nor a CAN transport is opened."""
import math
import os
import json
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS
from rebot_vr_mock.gripper_turn_reference import TurnAnchor
from rebot_vr_mock.gripper_width import travel_profile
from rebot_vr_mock.hardware_observation import PositionReader
from test_gripper_coordinates import sink_module


@pytest.fixture(params=['left', 'right'])
def gap(request, monkeypatch):
    sink = sink_module()
    side = request.param
    zero, span = travel_profile(side)
    angle = span + math.radians(.1)
    raw = [zero + angle]
    monkeypatch.setattr(PositionReader, '__init__', lambda *args: None)
    monkeypatch.setattr(PositionReader, 'read', lambda self: [.25]*6 + raw)
    saved = TurnAnchor(angle, raw[0], True)
    reader = sink.Reader('offline', zero, side, saved)
    expected = angle - math.radians(.17)
    raw[0] = zero + expected - math.tau
    return NS(sink=sink, side=side, reader=reader, saved=saved, raw=raw, zero=zero, span=span, expected=expected)


def observation(g, now):
    return dict(controller_pid=os.getpid(), worker_pid=81, side=g.side,
                camera=CAMERA_SERIALS[g.side], adapter=g.sink.SERIALS[g.side],
                profile=[g.zero,g.span], frames=[[now-1.2,98.8,g.raw[0]],
                [now-.7,99.,g.raw[0]], [now-.2,98.9,g.raw[0]]])


def state(g, now):
    return dict(pid=os.getpid(), timestamp=now, controller_running=True, manual_enable=True,
                enabled=False, recovery=dict(busy=False), local_trajectory=False, tracking={g.side:False},
                adapter_serials=g.sink.SERIALS, side_schema=g.sink.SIDE_SCHEMA, commanded_velocity={},
                feedback_errors={g.side:'Gripper encoder turn unresolved'},
                gripper_coordinates={g.side:dict(native_rad=g.raw[0], zero_native_rad=g.zero, open_travel_rad=g.span)})


def feed(root, g, now, window):
    cam = dict(in_use=False, state='streaming', last_frame_at=now-.1)
    status = dict(worker_pid=81, timestamp=now, busy=False, camera_status=dict(cameras={'d405_'+g.side:cam}))
    (root/'status.json').write_text(json.dumps(status))
    path = root/('.d405-'+g.side+'-test.json')
    path.write_text(json.dumps(dict(timestamp=now-.1, turn_window=window)))
    return path


def test_raw_and_mechanical_both_survive_reconnect_and_next_restart(gap, tmp_path):
    g = gap
    from rebot_vr_mock.gripper_turn_reference import save_turn_samples
    with pytest.raises(ValueError, match='turn unresolved'):
        g.reader.read()
    now = time.time()
    feed(tmp_path, g, now, observation(g, now))
    data = g.sink.idle_turn_windows(tmp_path, state(g,now), now)
    assert g.reader.previous_opening == g.saved.opening
    g.reader.turn_window = data[g.side]
    value = g.reader.read()
    assert value[:6] == [.25]*6 and value[6] == pytest.approx(g.expected) and value[6] > math.tau
    assert g.reader.native_gripper_position == g.raw[0]
    assert g.reader.turn_sample['native_rad'] == g.raw[0]
    assert g.reader.read()[6] == pytest.approx(g.expected)
    path = tmp_path/'state.json'
    save_turn_samples(path, g.sink.SERIALS, {g.side:g.reader.turn_sample})
    again = g.sink.Reader('offline', g.zero, g.side, g.sink.read_turn_anchors(path)[g.side])
    assert again.read()[6] == pytest.approx(g.expected)
    assert again.native_gripper_position == g.raw[0]


def test_released_low_alias_with_other_arm_holding(gap, tmp_path):
    g = gap
    now = time.time()
    feed(tmp_path, g, now, observation(g, now))
    low = g.expected - math.tau
    s = dict(state(g, now), enabled=True, feedback_errors={}, raw={g.side:[0.]*6+[low]},
             released_sides=[g.side], off_unconfirmed=[])
    from wrist_feedback import idle_sample
    assert idle_sample(s, g.side, now)
    for change in (dict(released_sides=[]), dict(off_unconfirmed=[g.side]), dict(fault='fault'),
                   dict(tracking={g.side:True}), dict(commanded_velocity={g.side:[0.]*6})):
        assert not idle_sample(dict(s, **change), g.side, now)
        assert not g.sink.idle_turn_windows(tmp_path, dict(s, **change), now)
    r = g.sink.Reader('offline', g.zero, g.side, TurnAnchor(low, g.raw[0], True))
    assert r.read()[6] == pytest.approx(low)
    r.turn_window = g.sink.idle_turn_windows(tmp_path, s, now)[g.side]
    g.raw[0] += .001
    assert r.read()[6] == pytest.approx(g.expected + .001)
    assert r.read()[6] == pytest.approx(g.expected + .001)
    s['raw'][g.side][6] = g.expected
    assert not idle_sample(s, g.side, now)


def test_interrupted_contact_does_not_replace_anchor(gap):
    g = gap
    for _ in range(3):
        with pytest.raises(ValueError):
            g.reader.read()
        assert g.reader.previous_opening == g.saved.opening and g.reader.turn_sample is None
    g.raw[0] = g.saved.native
    assert g.reader.read()[6] == pytest.approx(g.saved.opening)


def test_native_unwrapped_above_one_turn(gap):
    g = gap
    for angle in (g.saved.opening, math.tau+.01, math.tau-.01, math.tau, g.saved.opening):
        g.raw[0] = g.zero + angle
        assert g.reader.read()[6] == pytest.approx(angle)
        assert g.reader.native_gripper_position == g.raw[0]


@pytest.mark.parametrize('change',['frames', 'controller_pid', 'worker_pid','adapter','camera','side','profile',
    'stale','different_width','missing_tip','drift','nan','duplicate','diagnostic','in_use','busy',
    'enabled','tracking','local_trajectory','recovery','worker_stale','position_changed','duplicate_health'])
def test_invalid_observation_cannot_restore(gap, tmp_path, change):
    g=gap
    now=time.time()
    rec=observation(g, now)
    s=state(g, now)
    if change in rec:
        rec[change]=None
    elif change=='stale':
        for row in rec['frames']:row[0]-=6.
    elif change=='different_width':
        for row in rec['frames']:row[1]=62.
    elif change=='missing_tip':
        rec['frames'][1][1]=0.
    elif change=='nan':
        rec['frames'][0][2]=float('nan')
    elif change=='duplicate':
        rec['frames'][0]=rec['frames'][1]
    elif change=='drift':
        rec['frames'][0][2]+=.08
    elif change=='position_changed':
        s['gripper_coordinates'][g.side]['native_rad']+=.1
    elif change=='tracking':
        s['tracking'][g.side]=True
    elif change=='recovery':
        s['recovery']['busy']=True
    elif change in ('enabled','local_trajectory'):
        s[change]=True
    f=feed(tmp_path,g,now,rec)
    if change=='diagnostic':
        f.write_text(json.dumps(dict(timestamp=now,aperture=rec)))
    if change=='duplicate_health':
        f.with_name('.d405-'+g.side+'-other.json').write_bytes(f.read_bytes())
    if change in ('in_use','busy','worker_stale'):
        path=tmp_path/'status.json'
        contents=json.loads(path.read_text())
        if change=='in_use':contents['camera_status']['cameras']['d405_'+g.side]['in_use']=True
        if change=='busy':contents['busy']=True
        if change=='worker_stale':contents['timestamp']-=20
        path.write_text(json.dumps(contents))
    assert not g.sink.idle_turn_windows(tmp_path,s,now)
    with pytest.raises(ValueError):
        g.reader.read()


@pytest.mark.parametrize('change', ['moved','expired','prior_different','no_anchor'])
def test_reader_rechecks_current_encoder_after_window(gap, tmp_path, change):
    g=gap
    now=time.time()
    feed(tmp_path,g,now,observation(g,now))
    witness=g.sink.idle_turn_windows(tmp_path,state(g,now),now)[g.side]
    if change == 'moved':
        g.raw[0] -= .012
    elif change == 'expired':
        witness=witness._replace(stamp=now-10.)
    elif change == 'prior_different':
        g.reader.previous_opening -= .15
    else:
        g.reader.previous_opening=None
    g.reader.turn_window=witness
    with pytest.raises(ValueError):
        g.reader.read()
    assert g.reader.turn_sample is None


def test_idle_worker_to_reader_does_not_create_motion(gap, monkeypatch, tmp_path):
    from test_no_bulk_release import Status, rclpy
    g = gap
    sink = g.sink
    monkeypatch.setattr(PositionReader,'close', lambda self:None)
    monkeypatch.setattr(PositionReader,'read',lambda self: [.0]*6 + (
        g.raw if self.side == g.side else [travel_profile(self.side)[0]+2.]))
    monkeypatch.setattr(sink,'resolve_channels',lambda _:dict(left='left',right='right'))
    monkeypatch.setattr(sink,'RSStatus',lambda channel:Status())
    monkeypatch.setattr(sink,'read_turn_anchors',lambda path:{g.side:g.saved})
    root=tmp_path/'.runtime/grasp-search'
    root.mkdir(parents=True)
    monkeypatch.setattr(sink,'__file__',str(tmp_path/'tools/hardware_sink.py'))
    startup = NS(drive=True, manual_enable=True, status_file=str(tmp_path/'hardware-sink-status.json'),
                 state_file=None, preserve_planning_support=True, startup_reset_if_off=False, command=None,
                 gripper_zero_file=Path(__file__).parents[1]/'config/gripper-zero.json')
    rclpy.init()
    try:
        n=sink.MotorSink(startup)
        try:
            n.fault='previous fault'
            n.hold_requested=True
            n.tick()
            assert g.side not in n.raw and g.side in n.feedback_errors
            now=time.time()
            feed(root,g,now,observation(g,now))
            n.report()
            limit=time.monotonic()+1.
            while not n.turn_windows and time.monotonic()<limit:
                time.sleep(.01)
            assert g.side in n.turn_windows
            n.tick()
            assert n.raw[g.side][6] == pytest.approx(g.expected)
            assert not n.feedback_errors
            assert n.fault=='previous fault' and n.hold_requested and not n.sessions and not n.grippers
            assert not any(r.calls for r in n.status_readers.values())
        finally:
            n.close()
            n.destroy_node()
    finally:
        rclpy.shutdown()
