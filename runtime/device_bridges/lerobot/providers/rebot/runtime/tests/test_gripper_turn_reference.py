import json
import math
from types import SimpleNamespace as NS

import pytest

from test_gripper_coordinates import sink_module
from test_no_bulk_release import node
from rebot_vr_mock.hardware_observation import PositionReader


@pytest.mark.parametrize('side,high', [('left',False), ('left',True), ('right',False), ('right',True)])
def test_idle_settling_keeps_same_native_turn_in_planning_and_teleop(side,high,monkeypatch,tmp_path):
    from rebot_vr_mock.teleop_gripper import TeleopGripper
    from rebot_vr_mock.gripper_turn_reference import save_turn_samples
    sink=sink_module()
    zero,span=profile=sink.travel_profile(side)
    # Teleop exit -> planning startup, 2026-12-29. Both 44.77 and 404.77
    # degrees fit the left encoder phase. The signed encoder moved only 4.04.
    native=-6.379637718200684 if side=='left' else zero+.22-math.tau
    current=native+(-6.3091864585876465+6.379637718200684)
    opening=native-zero+(2 if high else 1)*math.tau
    expected=opening+(current-native)
    path=tmp_path/'hardware-sink-status.json'
    save_turn_samples(path,sink.SERIALS,{side:dict(native_rad=native,opening_rad=opening,
        zero_native_rad=zero,open_travel_rad=span)})
    monkeypatch.setattr(PositionReader,'__init__',lambda self,channel:None)
    monkeypatch.setattr(PositionReader,'read',lambda self:[0.]*6+[current])
    reader=sink.Reader('unused',zero,side,sink.read_turn_anchors(path)[side])
    assert reader.read()[6]==pytest.approx(expected)
    assert reader.native_gripper_position==current
    teleop=TeleopGripper(side,profile,path)
    teleop.reset()
    assert teleop.opening(current)==pytest.approx(expected)
    teleop.reset()
    with pytest.raises(ValueError,match='turn unresolved'):
        teleop.opening(current+math.tau)


def test_confirmed_open_sample_survives_old_status_and_failed_restart(tmp_path, monkeypatch):
    sink = sink_module()
    from rebot_vr_mock.gripper_turn_reference import save_turn_reference
    path = tmp_path/'hardware-sink-status.json'
    zero, maximum = sink.travel_profile('right')
    opening = maximum + math.radians(1.265)
    state = dict(timestamp=1., adapter_serials=sink.SERIALS, fault='', feedback_errors={},
        raw={'right':[0.]*6+[opening]}, gripper_coordinates={'right':dict(
            zero_native_rad=zero, open_travel_rad=maximum, native_rad=zero+opening)})
    save_turn_reference(path, state)
    # A failed startup reports no valid opening; it must not erase the last one.
    failed = dict(state, raw={}, feedback_errors={'right':'turn unresolved'})
    save_turn_reference(path, failed)
    path.write_text(json.dumps(failed))
    anchor = sink.read_turn_anchors(path)['right']
    assert anchor.opening == pytest.approx(opening)
    monkeypatch.setattr(PositionReader, '__init__', lambda self, channel: None)
    monkeypatch.setattr(PositionReader, 'read', lambda self: [0.]*6+[zero+opening+.001])
    reader = sink.Reader('unused', zero, 'right', anchor)
    assert reader.read()[6] == pytest.approx(opening+.001)
    assert reader.read()[6] > maximum  # Never clip a measured endpoint.


@pytest.mark.parametrize('change', ['serial', 'zero', 'range', 'malformed'])
def test_persisted_reference_rejects_changed_identity_or_calibration(tmp_path, change):
    sink = sink_module()
    from rebot_vr_mock.gripper_turn_reference import save_turn_reference
    path = tmp_path/'hardware-sink-status.json'
    zero, maximum = sink.travel_profile('left')
    state = dict(timestamp=1., adapter_serials=dict(sink.SERIALS), fault='', feedback_errors={},
        raw={'left':[0.]*6+[maximum]}, gripper_coordinates={'left':dict(
            zero_native_rad=zero, open_travel_rad=maximum, native_rad=zero+maximum)})
    if change=='serial': state['adapter_serials']['left']='another adapter'
    if change=='zero': state['gripper_coordinates']['left']['zero_native_rad']+=.1
    if change=='range': state['gripper_coordinates']['left']['open_travel_rad']+=.1
    save_turn_reference(path, state)
    if change=='malformed':path.with_name('gripper-turn-reference.json').write_text('{')
    assert sink.read_turn_anchors(path)=={}


def test_old_anchor_never_guesses_across_an_unobserved_encoder_turn_reset(monkeypatch):
    sink = sink_module()
    from rebot_vr_mock.gripper_turn_reference import TurnAnchor
    zero, maximum = sink.travel_profile('right')
    monkeypatch.setattr(PositionReader, '__init__', lambda self, channel: None)
    monkeypatch.setattr(PositionReader, 'read', lambda self: [0.]*6+[zero+maximum-math.tau])
    reader=sink.Reader('unused',zero,'right',TurnAnchor(maximum,zero+maximum,True))
    with pytest.raises(ValueError,match='turn unresolved'):reader.read()


def test_persisted_references_merge_both_sides_without_accumulating_history(tmp_path):
    sink=sink_module()
    from rebot_vr_mock.gripper_turn_reference import save_turn_reference
    path=tmp_path/'hardware-sink-status.json'
    for side in ('left','right','left'):
        zero,maximum=sink.travel_profile(side)
        save_turn_reference(path,dict(timestamp=1.,adapter_serials=sink.SERIALS,fault='',feedback_errors={},
            raw={side:[0.]*6+[maximum]},gripper_coordinates={side:dict(
                zero_native_rad=zero,open_travel_rad=maximum,native_rad=zero+maximum)}))
    assert set(sink.read_turn_anchors(path))=={'left','right'}
    assert path.with_name('gripper-turn-reference.json').stat().st_size<2000


def test_fresh_motor_sample_wins_over_earlier_manual_reference(tmp_path):
    import time
    sink=sink_module();path=tmp_path/'hardware-sink-status.json'
    zero,maximum=sink.travel_profile('right')
    def state(opening):
        return dict(timestamp=time.time(),adapter_serials=sink.SERIALS,fault='',raw={'right':[0.]*6+[opening]},
            gripper_coordinates={'right':dict(zero_native_rad=zero,open_travel_rad=maximum,native_rad=zero+opening)})
    path.write_text(json.dumps(state(2.)))
    path.with_name('gripper-manual-turn-reference.json').write_text(json.dumps(state(maximum)))
    assert sink.read_turn_anchors(path)['right'].opening==pytest.approx(2.)


def test_other_motor_fault_does_not_discard_valid_gripper_reference(tmp_path):
    sink=sink_module()
    from rebot_vr_mock.gripper_turn_reference import save_turn_reference
    path=tmp_path/'status.json';zero,maximum=sink.travel_profile('right')
    save_turn_reference(path,dict(timestamp=1.,adapter_serials=sink.SERIALS,
        fault='left: motor 2 overload',feedback_errors={'left':'timeout'},
        raw={'right':[0.]*6+[maximum+.01]},gripper_coordinates={'right':dict(
            zero_native_rad=zero,open_travel_rad=maximum,native_rad=zero+maximum+.01)}))
    assert sink.read_turn_anchors(path)['right'].opening==pytest.approx(maximum+.01)


def test_successful_reader_snapshot_is_not_replaced_by_ambiguous_sample(monkeypatch):
    sink=sink_module();zero,maximum=sink.travel_profile('right')
    monkeypatch.setattr(PositionReader,'__init__',lambda *args:None)
    native=[zero+maximum]
    monkeypatch.setattr(PositionReader,'read',lambda self:[.1]*6+native)
    from rebot_vr_mock.gripper_turn_reference import TurnAnchor
    reader=sink.Reader('unused',zero,'right',TurnAnchor(maximum,native[0],True))
    reader.read()
    sample=getattr(reader,'turn_sample',None)
    assert sample and sample['opening_rad']==pytest.approx(maximum)
    reader.last_sample-=2;native[0]=zero+.1
    with pytest.raises(ValueError,match='turn unresolved'):reader.read()
    assert reader.turn_sample==sample


def test_owner_without_status_option_loads_anchor_from_control_state_path(node,tmp_path,monkeypatch):
    # Reconstruct the real owner with simulated CAN devices, as direct/one-shot commands do.
    from test_no_bulk_release import sink as runtime
    from rebot_vr_mock.gripper_turn_reference import save_turn_reference
    path=tmp_path/'hardware-sink-status.json';zero,maximum=runtime.travel_profile('left')
    save_turn_reference(path,dict(timestamp=1.,adapter_serials=runtime.SERIALS,fault='',
        raw={'left':[0.]*6+[maximum]},gripper_coordinates={'left':dict(
            zero_native_rad=zero,open_travel_rad=maximum,native_rad=zero+maximum)}))
    anchors={}
    def reader(channel,zero,side,anchor):
        anchors[side]=anchor
        return node.readers[side]
    monkeypatch.setattr(runtime,'Reader',reader)
    another=runtime.MotorSink(NS(drive=True,status_file=None,state_file=str(tmp_path/'motor-state.json')))
    try:
        assert anchors['left'] is not None
        assert anchors['left'].opening==pytest.approx(maximum)
    finally:another.close();another.destroy_node()


def test_short_command_close_saves_last_valid_read_without_extra_can_queries(node,tmp_path):
    node.args.status_file=str(tmp_path/'status.json')
    side='right';zero,maximum=sink_module().travel_profile(side)
    node.readers[side].turn_sample=dict(timestamp=2.,opening_rad=maximum+.01,
        native_rad=zero+maximum+.01,zero_native_rad=zero,open_travel_rad=maximum)
    node.fault='unrelated motor fault';node.raw={}
    def no_extra_query():pytest.fail('Shutdown must not start a position transaction')
    node.readers[side].read=no_extra_query
    node.close()
    assert sink_module().read_turn_anchors(node.args.status_file)[side].opening==pytest.approx(maximum+.01)


def test_shutdown_sample_cannot_replace_newer_reference(tmp_path):
    sink=sink_module()
    from rebot_vr_mock.gripper_turn_reference import save_turn_samples
    path=tmp_path/'status.json';zero,maximum=sink.travel_profile('right')
    def sample(opening,stamp):
        return dict(timestamp=stamp,opening_rad=opening,native_rad=zero+opening,
                    zero_native_rad=zero,open_travel_rad=maximum)
    save_turn_samples(path,sink.SERIALS,{'right':sample(maximum,20.)})
    save_turn_samples(path,sink.SERIALS,{'right':sample(2.,10.)})
    assert sink.read_turn_anchors(path)['right'].opening==pytest.approx(maximum)


@pytest.mark.parametrize('damaged',[None,[],17])
def test_confirmed_sample_repairs_damaged_side_record(tmp_path,damaged):
    sink=sink_module()
    from rebot_vr_mock.gripper_turn_reference import SCHEMA,save_turn_samples
    path=tmp_path/'status.json';zero,maximum=sink.travel_profile('left')
    path.with_name('gripper-turn-reference.json').write_text(json.dumps(dict(
        schema=SCHEMA,adapter_serials=sink.SERIALS,anchors={'left':damaged})))
    save_turn_samples(path,sink.SERIALS,{'left':dict(timestamp=2.,opening_rad=maximum,
        native_rad=zero+maximum,zero_native_rad=zero,open_travel_rad=maximum)})
    assert sink.read_turn_anchors(path)['left'].opening==pytest.approx(maximum)


@pytest.mark.parametrize("side", ["left", "right"])
def test_gap_between_periodic_saves_preserves_last_confirmed_pair(node,tmp_path,side):
    import time
    sink = sink_module()
    zero, span = sink.travel_profile(side)
    path=tmp_path/'hardware-sink-status.json'
    node.args.status_file=str(path)
    sample=dict(native_rad=zero+span-math.tau,opening_rad=span,zero_native_rad=zero,
                open_travel_rad=span,timestamp=time.time())
    node.readers[side].turn_sample = sample
    node._turn_reference_written=time.monotonic()
    node.feedback_errors={side:"Gripper encoder turn unresolved"}
    state=dict(timestamp=time.time(),adapter_serials=sink.SERIALS,feedback_errors=node.feedback_errors)
    node.write_status(json.dumps(state))
    assert sink.read_turn_anchors(path)[side].opening==span
    node.feedback_errors={}
    state.update(timestamp=time.time(),feedback_errors={},raw={side:[0.]*6+[2.]},
        gripper_coordinates={side:dict(zero_native_rad=zero,open_travel_rad=span,native_rad=zero+2.)})
    node.write_status(json.dumps(state))
    anchors=json.loads((tmp_path/'gripper-turn-reference.json').read_text())['anchors']
    assert anchors[side]['opening_rad']==2.
