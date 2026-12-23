import pytest
from rebot_vr_mock.object_jobs import JobStore
REQ={'task':'update_object_pose','object_id':'scale_01'}

def test_idempotency_conflict_busy_and_restart(tmp_path):
    s=JobStore(tmp_path/'jobs.db')
    a,new=s.submit('test1',REQ);assert new
    b,new=s.submit('test1',REQ);assert not new and b['job_id']==a['job_id']
    with pytest.raises(ValueError):s.submit('test1',dict(REQ,views=3))
    with pytest.raises(RuntimeError):s.submit('test2',REQ)
    s.finish(a['job_id'],{'status':'succeeded','updated':True})
    b,new=s.submit('test2',REQ);assert new
    s.interrupt_active()
    assert s.get(b['job_id'])['status']=='interrupted'
    assert JobStore(tmp_path/'jobs.db').get(a['job_id'])['result']['updated']

def test_unknown_id(tmp_path):
    with pytest.raises(KeyError):JobStore(tmp_path/'jobs.db').get('missing')

def test_abnormal_hardware_worker_is_uncertain():
    from rebot_vr_mock.object_jobs import worker_failure
    r=worker_failure('hardware','process exited without result')
    assert r['status']=='outcome_uncertain' and r['updated'] is None
    assert worker_failure('simulation','failed')['updated'] is False
