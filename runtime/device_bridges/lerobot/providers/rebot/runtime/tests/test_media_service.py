import numpy as np
import pytest
from rebot_vr_mock.media_service import Cameras, MediaService, TelemetryBuffer, validate_config
from types import SimpleNamespace
import threading


def test_telemetry_requires_fresh_health_and_both_arms():
    b=TelemetryBuffer()
    names=[n for s in ('left','right') for n in [*[f'{s}_joint{i}' for i in range(1,7)],f'{s}_gripper_joint1']]
    b.update({'kind':'state','time':10.,'values':dict.fromkeys(names,0.)},10.)
    names=[n.replace('gripper_joint1','gripper_motor') for n in names]
    b.update({'kind':'action','time':10.,'values':dict.fromkeys(names,0.)},10.)
    assert b.snapshot(10.) is None
    b.update({'kind':'health','side_schema':'operator_left_right_v2','enabled':True,'fault':'','released_sides':[], 'isolated_motors':{}},10.)
    assert b.snapshot(10.01).enabled and not b.snapshot(10.01).fault
    b.update({'kind':'health','enabled':True,'fault':''},10.02)
    assert 'side naming' in b.snapshot(10.02).fault
    assert b.snapshot(11.) is None
    b.update({'kind':'health','side_schema':'operator_left_right_v2','enabled':True,'fault':'','released_sides':['right']},11.)
    assert not b.snapshot(11.).enabled


def test_config_refuses_duplicate_cameras_and_invalid_rates():
    base={'cameras':{n:{'serial_number_or_name':str(i),'width':640,'height':480,'fps':30,'use_rgb':True,'use_depth':True} for i,n in enumerate(('front','left_wrist','right_wrist'))},'record_fps':30}
    validate_config(base)
    base['cameras']['front']['serial_number_or_name']='1'
    with pytest.raises(ValueError):validate_config(base)


@pytest.mark.parametrize('state',['preparing','recording','saving','failed'])
def test_native_takeover_preserves_unfinished_recording(state):
    service=object.__new__(MediaService)
    service.stop_event=threading.Event()
    service.recorder=SimpleNamespace(status=lambda:{'state':state})
    with pytest.raises(RuntimeError,match='recording active'):
        service.command({'op':'stop-if-idle'})
    assert not service.stop_event.is_set()


def test_idle_takeover_cannot_accept_a_later_record_start():
    service=object.__new__(MediaService)
    service.stop_event=threading.Event()
    service.recorder=SimpleNamespace(status=lambda:{'state':'idle'})
    service.status=lambda:{'record_ready':True}
    service.command({'op':'stop-if-idle'})
    assert service.stop_event.is_set()
    with pytest.raises(RuntimeError,match='shutting down'):
        service.command({'op':'record-start','task':'late request'})


def test_camera_close_detects_a_pipeline_worker_still_running():
    cameras=object.__new__(Cameras);cameras.stop_event=threading.Event()
    cameras.bootstrap=SimpleNamespace(join=lambda timeout:None,is_alive=lambda:False)
    cameras.threads=[SimpleNamespace(join=lambda timeout:None,is_alive=lambda:True,name='blocked-pipeline')]
    with pytest.raises(RuntimeError,match='blocked-pipeline'):cameras.close()
    assert cameras.stop_event.is_set()


def test_service_teardown_still_closes_cameras_recorder_and_sockets_after_video_error(tmp_path):
    service=object.__new__(MediaService);calls=[]
    service.stop_event=threading.Event();service.threads=[];service.observer=None;service.runtime=tmp_path
    def fail_video():raise RuntimeError('video failure')
    service.video=SimpleNamespace(close=fail_video)
    for name in ('cameras','recorder','control','telemetry_socket'):
        setattr(service,name,SimpleNamespace(close=lambda name=name:calls.append(name)))
    (tmp_path/'control.sock').touch();(tmp_path/'telemetry.sock').touch()
    with pytest.raises(RuntimeError,match='video failure'):service.close()
    assert calls==['cameras','recorder','control','telemetry_socket']
    assert not (tmp_path/'control.sock').exists()
