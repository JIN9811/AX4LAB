import json
import pytest
import gripper_calibrate as cli
from rebot_vr_mock.side_identity import ADAPTER_SERIALS,SIDE_SCHEMA


def status(t=100.,q=2.):
    return dict(timestamp=t,pid=123,side_schema=SIDE_SCHEMA,adapter_serials=ADAPTER_SERIALS,
                fault='',side_errors={},feedback_errors={},raw={'left':[0.]*6+[q]},
                feedback_frames=int(t*100),tracking={'left':False},
                gripper_coordinates={'left':{'zero_native_rad':-.7}})


def test_stable_capture_pairs_supplied_width_with_motor_not_model_coordinate():
    sample=cli.sample_from_statuses([status(100.,2.),status(100.2,2.001)],'left',85.,100.3)
    assert sample['motor_rad']==pytest.approx(2.0005)
    assert sample['width_mm']==85.
    assert sample['serial']==ADAPTER_SERIALS['left']


@pytest.mark.parametrize('change',[{'fault':'motor fault'},{'feedback_errors':{'left':'timeout'}},
    {'side_errors':{'left':'stale'}},{'tracking':{'left':True}},{'timestamp':90.}])
def test_fault_stale_or_moving_samples_are_not_measurements(change):
    a=status();a.update(change)
    with pytest.raises(ValueError):cli.sample_from_statuses([a,status(100.2)],'left',85.,100.3)


def test_unstable_motor_and_cached_frame_are_rejected():
    with pytest.raises(ValueError):cli.sample_from_statuses([status(q=1.),status(100.2,2.)],'left',85.,100.3)
    with pytest.raises(ValueError):cli.sample_from_statuses([status(),status()],'left',85.,100.3)


def test_apply_preserves_other_serial_and_refuses_active_consumers(tmp_path):
    path=tmp_path/'width.json';path.write_text(json.dumps({'schema':'rebot.gripper-width.v1','adapters':{'other':{'keep':True}}}))
    profile={'slope_m_per_rad':.008,'offset_m':.001,'closed_native_deg':-40.}
    with pytest.raises(RuntimeError):cli.save_profile(path,'serial',profile,['hardware_sink.py'])
    assert 'serial' not in json.loads(path.read_text())['adapters']
    cli.save_profile(path,'serial',profile,[])
    assert json.loads(path.read_text())['adapters']=={'other':{'keep':True},'serial':profile}


def test_apply_holds_existing_owner_lock_before_rechecking_consumers(tmp_path,monkeypatch):
    from rebot_vr_mock.motor_lifecycle import can_ownership
    path=tmp_path/'width.json';runtime=tmp_path/'runtime'
    monkeypatch.setattr(cli,'active_consumers',lambda:[])
    profile={'slope_m_per_rad':.008,'offset_m':.001,'closed_native_deg':-40.}
    with can_ownership(runtime/'can-owner.lock'):
        with pytest.raises(RuntimeError):cli.apply_profile(path,'serial',profile,runtime)
    assert not path.exists()
    cli.apply_profile(path,'serial',profile,runtime)
    assert json.loads(path.read_text())['adapters']['serial']==profile
