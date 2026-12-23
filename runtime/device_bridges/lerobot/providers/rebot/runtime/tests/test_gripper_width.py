import json
import math
import pytest
from rebot_vr_mock.gripper_width import open_position
from rebot_vr_mock import gripper_coordinates as coordinates


def test_measured_width_fits_both_offset_and_drive_ratio():
    from rebot_vr_mock.gripper_width import fit_width
    result = fit_width([{'motor_rad': .5, 'width_mm': 50.},
                        {'motor_rad': 3., 'width_mm': 90.},
                        {'motor_rad': 4., 'width_mm': 106.}], baseline_mm=40.)
    assert result.slope == pytest.approx(.008)
    assert result.offset == pytest.approx(.001)
    assert result.motor_to_finger(3.) == pytest.approx(.025)
    assert result.finger_to_motor(.025) == pytest.approx(3.)
    assert result.motor_to_finger(-.1) == pytest.approx(.0002)


@pytest.mark.parametrize('samples', [
    [{'motor_rad': 1., 'width_mm': 50.}],
    [{'motor_rad': 1., 'width_mm': 50.}, {'motor_rad': 1.01, 'width_mm': 51.}],
    [{'motor_rad': 1., 'width_mm': 70.}, {'motor_rad': 3., 'width_mm': 50.}],
    [{'motor_rad': 1., 'width_mm': 50.}, {'motor_rad': 3., 'width_mm': float('nan')}],
    [{'motor_rad': 0., 'width_mm': 40.}, {'motor_rad': 2., 'width_mm': 90.}, {'motor_rad': 4., 'width_mm': 100.}],
])
def test_bad_measurements_cannot_be_applied(samples):
    from rebot_vr_mock.gripper_width import fit_width
    with pytest.raises(ValueError):
        fit_width(samples, baseline_mm=40.)


def test_calibrated_observation_and_command_are_inverse(monkeypatch):
    from rebot_vr_mock.gripper_width import WidthMap
    monkeypatch.setattr(coordinates, 'width_map', lambda side: WidthMap(.008, .001) if side == 'left' else WidthMap())
    from rebot_vr_mock.hardware_observation import positions_to_joints
    from rebot_vr_mock.planning_gripper import trajectory_position
    for side in ('left','right'):
        for angle in (-.01, 0., 2., math.radians(270.)):
            names, values = positions_to_joints(side, [.1]*6+[angle])
            assert values[:6] == [.1]*6
            expected = .008*angle+.001 if side=='left' else .01*angle
            assert values[-2:] == pytest.approx([expected]*2)
            assert trajectory_position(side,names[-2:],values[-2:]) == pytest.approx(angle)


def test_saved_map_is_serial_bound_and_zero_changes_invalidate_it(tmp_path):
    from rebot_vr_mock.gripper_width import load_maps
    zero=tmp_path/'zero.json';cal=tmp_path/'width.json'
    zero.write_text(json.dumps({'adapters':{'serial-A':{'closed_native_deg':-40.}}}))
    cal.write_text(json.dumps({'schema':'rebot.gripper-width.v1','adapters':{
        'serial-A':{'slope_m_per_rad':.008,'offset_m':.001,'closed_native_deg':-40.}}}))
    maps=load_maps(cal,zero,{'right':'serial-A','left':'unmeasured'})
    assert maps['right'].motor_to_finger(2.)==pytest.approx(.017)
    assert maps['left'].motor_to_finger(2.)==pytest.approx(.02)
    zero.write_text(json.dumps({'adapters':{'serial-A':{'closed_native_deg':-41.}}}))
    with pytest.raises(ValueError,match='zero'):
        load_maps(cal,zero,{'right':'serial-A'})


def test_model_vr_replay_and_media_share_conversion(monkeypatch):
    import xml.etree.ElementTree as E
    from rebot_vr_mock.gripper_width import WidthMap
    monkeypatch.setattr(coordinates,'width_map',lambda side:WidthMap(.008,.001))
    from rebot_vr_mock.model import build_model
    from rebot_vr_mock.workcell import data_root
    from rebot_vr_mock.hardware_sink import OutputLease
    from rebot_vr_mock.media_core import joint_vector
    from teaching_replay import motor_target
    urdf,srdf=build_model(data_root()/'vendor')
    for side in ('left','right'):
        root=E.fromstring(urdf);sem=E.fromstring(srdf)
        joint=root.find(f"joint[@name='{side}_gripper_joint1']/limit")
        assert float(joint.get('lower'))==pytest.approx(.001)
        assert float(joint.get('upper'))==pytest.approx(.001+.008*open_position(side))
        for name,angle in [('closed',0.),('open',open_position(side))]:
            state=sem.find(f"group_state[@group='{side}_gripper'][@name='{name}']")
            assert all(float(j.get('value'))==pytest.approx(.001+.008*angle) for j in state)
        assert motor_target([side+'_gripper_joint1',side+'_gripper_joint2'],[.025,.025])==pytest.approx(3.)
    lease=OutputLease();lease.reference({s:[0.]*6+[.025] for s in ('left','right')},0.)
    assert lease.values['left'][-1]==pytest.approx(3.)
    values={s+f'_joint{i}':0. for s in ('left','right') for i in range(1,7)}
    values.update(left_gripper_motor=3.,right_gripper_motor=3.)
    assert joint_vector(values,action=True)[[6,13]]==pytest.approx([.025,.025])


def test_cad_reference_measures_outward_faces_not_crossing_rack_tails():
    from rebot_vr_mock.gripper_width import cad_carriage_width_mm
    assert cad_carriage_width_mm()==pytest.approx(62.80035,abs=.0001)


def test_calibrated_named_open_survives_roundoff_but_not_real_overtravel(monkeypatch):
    from rebot_vr_mock.gripper_width import WidthMap
    from rebot_vr_mock.planning_gripper import trajectory_target
    mapping=WidthMap(.006,.015)
    monkeypatch.setattr(coordinates,'width_map',lambda side:mapping)
    names=['left_gripper_joint1','left_gripper_joint2']
    limit=open_position('left')
    opened=mapping.motor_to_finger(limit)
    assert trajectory_target('left',names,[opened]*2)==pytest.approx(limit)
    with pytest.raises(ValueError):
        trajectory_target('left',names,[mapping.motor_to_finger(limit+1e-6)]*2)


def test_reader_zero_override_cannot_disagree_with_width_profile(tmp_path,monkeypatch):
    from rebot_vr_mock.side_identity import ADAPTER_SERIALS
    serial=ADAPTER_SERIALS['left'];profile=tmp_path/'width.json';zero=tmp_path/'zero.json'
    profile.write_text(json.dumps({'schema':'rebot.gripper-width.v1','adapters':{
        serial:{'slope_m_per_rad':.008,'offset_m':.001,'closed_native_deg':-40.}}}))
    zero.write_text(json.dumps({'schema':'gripper_closed_reference_v1','adapters':{serial:{'closed_native_deg':-41.}}}))
    monkeypatch.setenv('REBOT_GRIPPER_WIDTH_CONFIG',str(profile))
    with pytest.raises(ValueError,match='zero'):
        coordinates.load_gripper_zeros(zero,[serial])


def test_recording_metadata_carries_conversion_and_rejects_mixed_resume(tmp_path,monkeypatch):
    import rebot_vr_mock.gripper_width as width
    from rebot_vr_mock import media_record
    from rebot_vr_mock.side_identity import ADAPTER_SERIALS
    zeros={serial:{'closed_native_deg':-40.} for serial in ADAPTER_SERIALS.values()}
    (tmp_path/'gripper-zero.json').write_text(json.dumps({'adapters':zeros}))
    monkeypatch.setenv('REBOT_GRIPPER_WIDTH_CONFIG',str(tmp_path/'width.json'))
    monkeypatch.setattr(width,'runtime_maps',lambda:{s:width.WidthMap(.008,.001) for s in ADAPTER_SERIALS})
    metadata=width.mapping_metadata()
    assert metadata['adapters'][ADAPTER_SERIALS['left']]['slope_m_per_rad']==.008
    assert metadata['adapters'][ADAPTER_SERIALS['left']]['closed_native_deg']==-40.
    path=tmp_path/'vr_media.json';path.write_text(json.dumps({'gripper_conversion':metadata}))
    media_record.check_recording_mapping(path,metadata)
    different=json.loads(json.dumps(metadata));different['adapters'][ADAPTER_SERIALS['left']]['offset_m']=.002
    with pytest.raises(ValueError):media_record.check_recording_mapping(path,different)
    path.write_text(json.dumps({'gripper_mapping':'clip(motor_radians,0,5)*0.01 metres; same as RViz; not jaw width'}))
    with pytest.raises(ValueError):media_record.check_recording_mapping(path,metadata)
