import json
import threading
import time
from rebot_vr_mock.gripper_haptics import ContactDetector, HapticSender, fresh_event


def held(d, start=10., **kw):
    results=[]
    for i in range(25):
        values=dict(position=1.,velocity=0.,target=.5,active=True,now=start+i*.01)
        values.update(kw)
        results.append(d.update(**values))
    return sum(results)


def test_contact_once_until_actual_reopening():
    d=ContactDetector()
    assert held(d)==1
    assert held(d,10.25)==0
    assert held(d,10.5,active=False)==0
    assert held(d,10.75)==0  # clutch release cannot retrigger the same object
    assert held(d,11.,position=1.3,target=2.,velocity=.5)==0
    assert held(d,11.25,position=1.3)==1


def test_no_contact_for_motion_closed_limit_hold_stale_or_bad_feedback():
    for overrides in ({'velocity':-.5},{'position':.05},{'target':2.},
                      {'active':False},{'position':float('nan')}):
        assert held(ContactDetector(),**overrides)==0
    d=ContactDetector()
    assert not d.update(1.,0.,.5,True,10.)
    assert not d.update(1.,0.,.5,True,11.)  # long gap restarts dwell


def event(now=10.,side='left'):
    return {'type':'gripper_contact','side':side,'stamp':now}


def test_event_validation_expiry_and_protocol():
    assert fresh_event(event(),10.1)
    for e in (event(9.),event(11.),event(side='bad'),event(float('nan'))):
        assert not fresh_event(e,10.)
    calls=[];done=threading.Event()
    def send(dev,payload):
        calls.append((dev,json.loads(payload)));done.set();return 0
    sender=HapticSender(send,lambda:'quest',{'left':'right','right':'left'})
    sender.submit(event(time.monotonic()))
    assert done.wait(1)
    assert sender.close()
    dev,body=calls[0];value=json.loads(body['value'])
    assert dev=='quest' and body['functionName']=='RebotGripperContactHaptic'
    assert value['hand']=='right' and value['duration_ms']==100
    assert value['amplitude']==.3 and value['version']==1


def test_slow_sdk_does_not_block_producer_and_queue_drops_stale():
    entered=threading.Event();release=threading.Event();calls=[]
    def send(*args):
        calls.append(args);entered.set();release.wait(2);return 0
    sender=HapticSender(send,lambda:'quest',{'left':'left','right':'right'})
    sender.submit(event(time.monotonic()));assert entered.wait(1)
    start=time.monotonic()
    for _ in range(100):sender.submit(event(time.monotonic()))
    assert time.monotonic()-start<.1
    time.sleep(.22);release.set()
    assert sender.close()
    assert len(calls)==1


def test_real_gripper_tick_emits_only_after_successful_feedback_and_ack(monkeypatch):
    from rebot_vr_mock import hardware_gripper as module
    from test_hardware_hold import Reader,stopped_status
    clock=[10.]
    monkeypatch.setattr(module.time,'monotonic',lambda:clock[0])
    reader=Reader()
    gripper=module.GripperSession(reader,stopped_status)
    gripper.touched=True;gripper.target=1.
    events=[]
    for i in range(25):
        clock[0]=10.+i*.01
        gripper.tick(1.,clock[0],lambda _: .5,velocity=0.)
        if gripper.contact_event is not None:events.append(gripper.contact_event)
    assert len(events)==1
    # Existing stationary control and damping remain exactly the same.
    assert reader.motors[6].calls[-1][1]==(0.,0.,0.,1.5,-1.)
    clock[0]+=.01
    gripper.tick(1.,clock[0],lambda _:None,velocity=0.)
    assert gripper.contact_event is None
    assert not any(c[0]=='disable' for c in reader.motors[6].calls)


def test_disconnected_or_invalid_device_does_not_send():
    calls=[]
    sender=HapticSender(lambda *args:calls.append(args),lambda:None,{'left':'left'})
    sender.submit(event(time.monotonic()))
    assert sender.close() and not calls
