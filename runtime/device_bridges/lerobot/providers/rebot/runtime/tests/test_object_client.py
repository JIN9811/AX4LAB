import pytest

def test_upper_agent_rejects_wrong_backend_and_unknown_object():
    from rebot_vr_mock.object_client import ObjectTaskClient
    client=ObjectTaskClient(expected_backend='hardware')
    client.request=lambda path,data=None,key=None:{'backend':'simulation','objects':{'scale_01':{}}}
    with pytest.raises(RuntimeError,match='backend'):client.submit('scale_01','experiment-step')
    client.request=lambda path,data=None,key=None:{'backend':'hardware','objects':{'scale_01':{}}}
    with pytest.raises(ValueError,match='registered'):client.submit('printer_01','experiment-step')

def test_upper_agent_preserves_idempotency_key_and_task():
    from rebot_vr_mock.object_client import ObjectTaskClient
    client=ObjectTaskClient(expected_backend='hardware');calls=[]
    def request(path,data=None,key=None):
        if path=='capabilities':return {'backend':'hardware','objects':{'scale_01':{}}}
        calls.append((path,data,key));return {'job_id':'123'}
    client.request=request
    assert client.submit('scale_01','run-17-locate-1')['job_id']=='123'
    assert calls==[('jobs',{'task':'update_object_pose','object_id':'scale_01','views':2,'mode':'execute'},'run-17-locate-1')]
