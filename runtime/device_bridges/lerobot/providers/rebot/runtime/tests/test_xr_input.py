import json
import pytest
from rebot_vr_mock.xr_input import FrameDecoder


def frame(stamp=100.0, **overrides):
    hand = dict(pose='0.1,0.2,-0.3,0,0,0,1', grip=0.95, trigger=0.25,
                primaryButton=False, secondaryButton=False)
    value = dict(timeStampNs=int(stamp*1e9), Input=1, appState={'focus': True},
                 Controller={'left': hand.copy(), 'right': hand.copy()})
    value.update(overrides)
    return json.dumps({'value': json.dumps(value)})


def packets(messages):
    return [m['packet'] for m in messages if m['type'] == 'input']


def feed(d, raw=None, *, wall=100., mono=10., receipt=None, device='quest'):
    return d.feed(device, frame() if raw is None else raw, wall,
                  now_mono=mono, receipt_mono=mono if receipt is None else receipt)


def test_two_hands_use_host_receipt_time_and_retain_source_metadata():
    p=packets(feed(FrameDecoder(),frame(7200.),wall=100.02,mono=10.02,receipt=10.))
    assert [x['side'] for x in p]==['left','right']
    assert p[0]['timestamp']==pytest.approx(100.)
    assert p[0]['source_timestamp_ns']==7_200_000_000_000
    assert p[0]['position']==[.1,.2,-.3] and p[0]['frame']=='webxr'
    assert all(x['tracking_valid'] and x['grip'] for x in p)
    assert p[0]['trigger']==.25


@pytest.mark.parametrize('source', [1., 100.5, 7200., 1_800_000_000.])
def test_headset_clock_offset_does_not_reject_new_input(source):
    d=FrameDecoder()
    assert all(p['tracking_valid'] for p in packets(feed(d,frame(source))))
    # A forward clock correction is not a local transport outage.
    output=feed(d,frame(source+300),wall=100.01,mono=10.01)
    assert all(p['tracking_valid'] for p in packets(output))
    assert {'type':'reset'} not in output


@pytest.mark.parametrize('bad', [
    {'Controller': {}}, {'appState': {'focus': False}}, {'Input': 0},
    {'Controller': {'left': {'pose': 'nan,0,0,0,0,0,1'}}}, {'timeStampNs':0},
])
def test_missing_or_invalid_input_never_reuses_cached_hand(bad):
    d=FrameDecoder();feed(d)
    output=feed(d,frame(100.01,**bad),wall=100.01,mono=10.01)
    assert all(not p['tracking_valid'] and not p['grip'] for p in packets(output))
    assert {'type':'reset'} in output


def test_duplicates_reverse_frames_and_other_devices_cannot_renew_lease():
    d=FrameDecoder();feed(d)
    assert feed(d,frame(),mono=10.1)==[]
    assert feed(d,frame(99.),mono=10.15)==[]
    assert feed(d,frame(101.),mono=10.19,device='other')==[]
    output=d.expire(100.201,now_mono=10.201)
    assert {'type':'reset'} in output
    assert not any(p['tracking_valid'] for p in packets(output))


def test_host_wall_clock_adjustment_does_not_expire_live_stream():
    d=FrameDecoder();feed(d)
    assert d.expire(90000.,now_mono=10.1)==[]
    assert {'type':'reset'} in d.expire(-90000.,now_mono=10.201)


@pytest.mark.parametrize('receipt',[9.799,10.1,float('nan')])
def test_old_or_invalid_local_queue_time_is_rejected(receipt):
    d=FrameDecoder();feed(d)
    result=feed(d,frame(100.01),receipt=receipt)
    assert {'type':'reset'} in result
    assert not any(p['tracking_valid'] for p in packets(result))


def test_expiry_uses_callback_receipt_not_queue_processing_time():
    d=FrameDecoder()
    feed(d,mono=10.15,receipt=10.)
    assert d.expire(100.19,now_mono=10.19)==[]
    assert {'type':'reset'} in d.expire(100.201,now_mono=10.201)


def test_buttons_need_release_before_arm_and_reset_wins():
    d=FrameDecoder()
    def buttons(stamp,x=False,y=False):
        v=json.loads(json.loads(frame(stamp))['value'])
        for h in v['Controller'].values():h['grip']=0
        v['Controller']['left'].update(primaryButton=x,secondaryButton=y)
        return json.dumps({'value':json.dumps(v)})
    assert {'type':'arm'} not in feed(d,buttons(100,x=True))
    feed(d,buttons(100.01),mono=10.01)
    assert {'type':'arm'} in feed(d,buttons(100.02,x=True),mono=10.02)
    assert {'type':'arm'} not in feed(d,buttons(100.03,x=True),mono=10.03)
    d.expire(100.3,now_mono=10.3)
    assert {'type':'arm'} not in feed(d,buttons(100.31,x=True),mono=10.31)
    feed(d,buttons(100.32),mono=10.32)
    result=feed(d,buttons(100.33,x=True,y=True),mono=10.33)
    assert {'type':'reset'} in result and {'type':'arm'} not in result


def test_resumed_frame_after_receipt_gap_resets_without_watchdog_tick():
    d=FrameDecoder();feed(d)
    result=feed(d,frame(100.01),wall=100.3,mono=10.3)
    assert {'type':'reset'} in result and {'type':'arm'} not in result


def test_inbox_preserves_transient_focus_loss_and_disconnect_order():
    from rebot_vr_mock.xr_sdk import FrameInbox
    inbox=FrameInbox()
    lost=('frame','quest',frame(100.01,appState={'focus':False}),100.01,1.01)
    resumed=('frame','quest',frame(100.02),100.02,1.02)
    for item in (lost,('event',8),resumed):inbox.put(item)
    assert inbox.take()==[lost,('event',8),resumed]


def test_inbox_overflow_discards_backlog_and_latches_fault():
    from rebot_vr_mock.xr_sdk import FrameInbox
    inbox=FrameInbox(capacity=2)
    for i in range(6):inbox.put(('frame',i))
    assert inbox.take()==[('event',8)]
    inbox.put(('frame','new'));assert inbox.take()==[('frame','new')]


def test_quest_mixed_tracking_accepts_real_controller_payload():
    d=FrameDecoder();p=packets(feed(d,frame(Input=2)))
    assert len(p)==2 and all(x['tracking_valid'] and x['grip'] for x in p)
    assert not any(x['tracking_valid'] for x in packets(feed(d,frame(100.01,Input=2,Controller={}),mono=10.01)))


def test_recording_buttons_forwarded_without_changing_arm_mode():
    value=json.loads(json.loads(frame())['value'])
    value['Controller']['right']['primaryButton']=True
    value['Controller']['left']['axisX']=-.9
    output=feed(FrameDecoder(),json.dumps({'value':value}))
    assert packets(output)[0]['record_axis']==-.9
    assert all(m['type']=='input' for m in output)
    assert packets(output)[1].get('record_axis') is None
