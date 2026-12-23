from rebot_vr_mock.recording_buttons import RecordingButtons


def packet(seq,stamp,a=False,retry=False,valid=True):
    return {'side':'left','seq':seq,'timestamp':stamp,'tracking_valid':valid,
            'record_axis': float('nan') if a and retry else (1. if a else -1. if retry else 0.)}


def test_recording_only_release_then_single_press():
    g=RecordingButtons()
    g.feed(packet(1,10.),10.,10.)
    assert g.poll('none',10.) is None
    g.begin('segment',10.)
    g.feed(packet(2,10.01,a=True),10.01,10.01)
    assert g.poll('segment',10.01) is None
    g.feed(packet(3,10.02),10.02,10.02)
    g.feed(packet(4,10.03,a=True),10.03,10.03)
    assert g.poll('segment',10.03)=='right'
    g.feed(packet(5,10.04,a=True),10.04,10.04)
    assert g.poll('segment',10.04) is None


def test_segments_discard_old_input_and_require_release():
    g=RecordingButtons();g.begin('first',10.)
    g.feed(packet(1,10.01),10.01,10.01)
    g.feed(packet(2,10.02,retry=True),10.02,10.02)
    g.end('first');g.begin('second',11.)
    g.feed(packet(3,10.03,retry=True),11.01,11.01)
    g.feed(packet(4,11.02,retry=True),11.02,11.02)
    assert g.poll('second',11.02) is None
    g.feed(packet(5,11.03),11.03,11.03)
    g.feed(packet(6,11.04,retry=True),11.04,11.04)
    assert g.poll('first',11.04) is None
    assert g.poll('second',11.04)=='left'


def test_conflict_stale_and_invalid_input_cannot_trigger():
    g=RecordingButtons();g.begin('s',10.)
    g.feed(packet(1,10.01),10.01,10.01)
    g.feed(packet(2,10.02,a=True,retry=True),10.02,10.02)
    g.feed(packet(3,10.03,a=True),10.03,10.03)
    assert g.poll('s',10.03) is None
    g.feed(packet(4,10.04),10.04,10.04)
    g.feed(packet(5,10.05,valid=False),10.05,10.05)
    g.feed(packet(6,10.06,retry=True),10.06,10.06)
    assert g.poll('s',10.06) is None
    g.feed(packet(7,10.07),10.07,10.07)
    g.feed(packet(8,10.08,a=True),10.08,10.08)
    assert g.poll('s',10.4) is None


def test_reordered_and_missing_button_frames_do_not_rearm():
    g=RecordingButtons();g.begin('s',10.)
    g.feed(packet(10,10.01,a=True),10.01,10.01)
    g.feed(packet(9,10.02),10.02,10.02)
    g.feed(packet(11,10.03,a=True),10.03,10.03)
    assert g.poll('s',10.03) is None
    p=packet(12,10.04);p.pop('record_axis');g.feed(p,10.04,10.04)
    g.feed(packet(13,10.05,a=True),10.05,10.05)
    assert g.poll('s',10.05) is None


def test_expired_event_can_be_retried_after_release():
    g=RecordingButtons();g.begin('s',10.)
    g.feed(packet(1,10.01),10.01,10.01)
    g.feed(packet(2,10.02,a=True),10.02,10.02)
    assert g.poll('s',10.3) is None
    g.feed(packet(3,10.31,a=True),10.31,10.31)
    assert g.poll('s',10.31) is None
    g.feed(packet(4,10.32),10.32,10.32)
    g.feed(packet(5,10.33,a=True),10.33,10.33)
    assert g.poll('s',10.33)=='right'


def test_axis_deadzone_hysteresis_and_wrong_side():
    g=RecordingButtons();g.begin('s',10.)
    for seq,axis in enumerate((.5,1.,.3,1.),1):
        p=packet(seq,10.+seq*.01);p['record_axis']=axis
        g.feed(p,p['timestamp'],p['timestamp'])
    assert g.poll('s',10.04) is None
    p=packet(5,10.05);p['side']='right';g.feed(p,10.05,10.05)
    g.feed(packet(6,10.06,a=True),10.06,10.06)
    assert g.poll('s',10.06) is None
    g.feed(packet(7,10.07),10.07,10.07)
    g.feed(packet(8,10.08,retry=True),10.08,10.08)
    assert g.poll('s',10.08)=='left'
