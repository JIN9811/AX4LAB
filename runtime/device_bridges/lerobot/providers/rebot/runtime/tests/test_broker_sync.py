import importlib.util
from pathlib import Path
import time
import json
import pytest
pytest.importorskip('rclpy')
import rclpy
from rebot_vr_mock.lerobot_contract import ACTION_NAMES
from rebot_vr_mock.side_identity import SIDE_SCHEMA

spec=importlib.util.spec_from_file_location('broker_under_test',Path(__file__).parents[1]/'tools/lerobot_broker.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


@pytest.fixture
def broker(tmp_path):
    rclpy.init()
    node=module.Broker(tmp_path/'b.sock')
    node.health=(time.monotonic(),{'side_schema':SIDE_SCHEMA,'input_source':'lerobot','fault':'','controller_running':True})
    yield node
    node.close();node.destroy_node();rclpy.shutdown()


def test_fresh_old_reference_cannot_bypass_connection_sync(broker):
    q=dict.fromkeys(ACTION_NAMES,.1)
    broker.exchange.update(q,time.monotonic(),time.time())
    with pytest.raises(ValueError,match='synchron'):broker.command({'op':'action'})
    assert broker.sent==0


@pytest.mark.parametrize('age,expected',[(None,None),(float('inf'),None),(float('-inf'),None),(float('nan'),None),(25.,25.)])
def test_status_accepts_null_and_legacy_nonfinite_reference_age(broker,age,expected):
    broker.health[1]['reference_age_ms']=age
    result=broker.command({'op':'status'})
    # The socket response must also remain valid for strict JSON consumers.
    result=json.loads(json.dumps(result,allow_nan=False))
    assert result['hardware']['reference_age_ms']==expected
    assert result['hardware']['controller_running'] is True
    assert broker.sent==0 and not broker.synchronized


def test_hold_closes_output_gate_and_invalidates_old_tickets(broker):
    broker.synchronized=True
    q=dict.fromkeys(ACTION_NAMES,.1);broker.exchange.update(q,time.monotonic(),time.time())
    issued=broker.command({'op':'action'})
    broker.command({'op':'hold'})
    with pytest.raises(ValueError,match='synchron'):
        broker.command({'op':'send','ticket':issued['ticket'],'action':q})
    assert broker.sent==0 and broker.exchange.latest is None


def test_failed_hold_ack_prevents_virtual_sync_and_output(broker,monkeypatch):
    calls=[]
    def fail(client,deadline):
        calls.append(client)
        raise ValueError('HOLD service did not acknowledge')
    monkeypatch.setattr(broker,'call_service',fail,raising=False)
    with pytest.raises(ValueError,match='did not acknowledge'):broker.command({'op':'synchronize'})
    assert len(calls)==1 and not broker.synchronized and broker.sent==0


def test_recording_buttons_route_to_segment_without_motor_commands(broker):
    import json
    from std_msgs.msg import String
    from rebot_vr_mock.xr_input import FrameDecoder
    from test_xr_input import frame
    decoder=FrameDecoder()
    def sample(stamp,a=False,retry=False):
        value=json.loads(json.loads(frame(stamp))['value'])
        value['Controller']['right']['primaryButton']=a
        value['Controller']['left']['axisX']=1. if a else -1. if retry else 0.
        now=time.monotonic()
        for message in decoder.feed('quest',json.dumps({'value':value}),time.time(),
                                    now_mono=now,receipt_mono=now):
            if message['type']=='input':broker.record_input(String(data=json.dumps(message['packet'])))
    # Raw button data is inert outside record_loop.
    sample(100.)
    sample(100.01,a=True)
    assert broker.command({'op':'record_poll','segment':'test'})=={'control':None}
    broker.command({'op':'record_begin','segment':'test'})
    sample(100.02)
    sample(100.03,a=True)
    assert broker.command({'op':'record_poll','segment':'test'})=={'control':'right'}
    assert broker.command({'op':'record_poll','segment':'test'})=={'control':None}
    broker.command({'op':'record_end','segment':'test'})
    sample(100.04)
    sample(100.05,retry=True)
    assert broker.command({'op':'record_poll','segment':'test'})=={'control':None}
    assert broker.sent==0


@pytest.mark.parametrize('control',[False,True])
def test_status_probe_never_requests_hold_and_controller_disconnect_does(broker,control):
    import socket
    import threading
    done=threading.Event()
    calls=[]
    def hold():
        calls.append("hold")
        done.set()
    broker.request_hold=hold
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
        conn.settimeout(2)
        conn.connect(str(broker.path))
        conn.sendall(b'{"op":"status"}\n')
        assert json.loads(conn.recv(8192))['ok']
        assert not calls
        with broker.lock:
            broker.synchronized=control
    if control:
        assert done.wait(2)
        assert calls==["hold"]
    else:
        # The next request is served only after the previous session exited.
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as probe:
            probe.settimeout(2)
            probe.connect(str(broker.path))
            probe.sendall(b'{"op":"status"}\n')
            assert json.loads(probe.recv(8192))['ok']
        assert not calls
