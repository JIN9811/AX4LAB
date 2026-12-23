import copy
import io
import json
import time
from urllib.error import HTTPError
import pytest
from rebot_vr_mock.utm_live import GapState, UTMSerialClient


def sample(value=560.26, now=100., profile='qm'):
    return dict(profile_id=profile,state='connected',stale=False,age_s=.1,
        measurement=dict(values={'disp2':value},units={'disp2':'mm'},valid=True,
                         checksum_valid=True,received_at=now-.1))


def test_startup_uses_connected_gap_and_disconnect_holds():
    state=GapState(30.)
    state.observe(sample(314.46),now=100.)
    assert state.gap==pytest.approx(367.)
    state.observe(sample(),now=100.)
    assert state.gap==pytest.approx(121.20)
    for bad in ({'state':'disconnected'},None,{'state':'unavailable'}):
        state.observe(bad,now=101.)
        assert state.gap==pytest.approx(121.20) and not state.connected
    state.observe(sample(550.,now=102.),now=102.)
    assert state.gap==pytest.approx(131.46) and state.connected


@pytest.mark.parametrize('mutation',[
    lambda s:s.update(stale=True),lambda s:s.update(age_s=4),
    lambda s:s['measurement'].update(received_at=90.),
    lambda s:s['measurement'].update(checksum_valid=False),
    lambda s:s['measurement']['units'].update(disp2='cm'),
    lambda s:s['measurement']['values'].update(disp2=float('nan')),
    lambda s:s['measurement']['values'].update(disp2=1000.),
    lambda s:s.update(measurement=[]),lambda s:s.update(profile_id=''),
])
def test_invalid_samples_never_change_geometry(mutation):
    state=GapState(123.)
    data=sample();mutation(data);state.observe(data,now=100.)
    assert state.gap==123. and not state.connected


def test_current_gap_input_anchors_live_displacement_and_survives_restart(tmp_path):
    state=GapState(30.)
    state.observe(sample(560.),now=100.)
    state.input_gap(100.,now=100.)
    state.observe(sample(565.,now=101.),now=101.)
    assert state.gap==95.
    path=tmp_path/'state.json';state.save(path,gap=95.)
    restored=GapState.load(path,30.)
    restored.observe(sample(570.,now=102.),now=102.)
    assert restored.gap==90.
    restored.observe(sample(570.,now=102.,profile='another'),now=102.)
    assert restored.gap==pytest.approx(111.46)  # No calibration leakage.


def test_offline_input_holds_until_explicit_reconnect():
    state=GapState(30.)
    state.input_gap(80.,now=100.)
    state.observe(sample(),now=100.)
    assert state.gap==80. and state.mode=='manual'
    state.reconnect();state.observe(sample(),now=100.)
    assert state.gap==pytest.approx(121.20)


def test_expired_sample_not_used_as_reference():
    state=GapState(30.);state.observe(sample(),now=100.)
    state.input_gap(80.,now=110.)
    assert state.mode=='manual' and not state.references


@pytest.mark.parametrize('bad',[float('nan'),float('inf'),-1,740.1,True])
def test_manual_range_validation(bad):
    state=GapState(30.)
    with pytest.raises(ValueError):state.input_gap(bad)
    assert state.gap==30.


def test_reconnect_only_connects_selected_qm_when_disconnected():
    calls=[];connected=False
    def get(path):
        calls.append(('GET',path))
        if path.endswith('/profiles'):
            return {'profiles':[{'id':'qm','module_id':'qm_indicator'},
                                {'id':'scale','module_id':'cas_mwii_plus'}]}
        return sample(now=time.time()) if connected else {'state':'disconnected'}
    def post(path):
        nonlocal connected
        calls.append(('POST',path));connected=True
    client=UTMSerialClient('http://127.0.0.1:7861',get_json=get,post_json=post)
    assert client.read()['state']=='disconnected'
    assert not [c for c in calls if c[0]=='POST']
    assert client.read(reconnect=True)['state']=='connected'
    client.read(reconnect=True)
    assert [c for c in calls if c[0]=='POST']==[('POST','/api/serial/profiles/qm/connect')]
    with pytest.raises(ValueError):client.read(profile_id='scale',reconnect=True)


def test_ambiguous_profiles_not_selected_arbitrarily():
    client=UTMSerialClient('http://localhost:7861',get_json=lambda p:{'profiles':[
        {'id':x,'module_id':'qm_indicator'} for x in ('a','b')]})
    with pytest.raises(ValueError):client.read()


@pytest.mark.parametrize('broken',[
    {'state':'connected','measurement':None,'age_s':None,'stale':False},
    {**sample(),'stale':True},
    sample(now=time.time()-10),
])
def test_explicit_reconnect_reopens_connected_session_without_fresh_data(broken):
    snapshot=copy.deepcopy(broken);calls=[]
    def get(path):
        if path.endswith('/profiles'):
            return {'profiles':[{'id':'qm','module_id':'qm_indicator'},
                                {'id':'scale','module_id':'cas_mwii_plus'}]}
        return snapshot
    def post(path):
        nonlocal snapshot
        calls.append(path)
        if path.endswith('/disconnect'):snapshot={'state':'disconnected'}
        elif path.endswith('/connect'):snapshot=sample(now=time.time())
        else:raise AssertionError('Unexpected serial operation: '+path)
    client=UTMSerialClient('http://localhost:7861',get_json=get,post_json=post)
    state=GapState(123.)
    state.observe(client.read())
    assert not state.connected and state.gap==123. and calls==[]
    with pytest.raises(ValueError):client.read('scale',reconnect=True)
    assert calls==[]
    state.observe(client.read(reconnect=True))
    assert state.connected and state.gap==pytest.approx(121.20)
    assert calls==['/api/serial/profiles/qm/disconnect','/api/serial/profiles/qm/connect']


def test_reconnect_stops_if_closing_stalled_session_fails():
    calls=[]
    def get(path):
        if path.endswith('/profiles'):return {'profiles':[{'id':'qm','module_id':'qm_indicator'}]}
        return {'state':'connected','measurement':None,'age_s':None,'stale':False}
    def post(path):
        calls.append(path)
        raise OSError('Serial API unavailable')
    client=UTMSerialClient('http://localhost:7861',get_json=get,post_json=post)
    with pytest.raises(OSError):client.read(reconnect=True)
    assert calls==['/api/serial/profiles/qm/disconnect']


def test_reconnect_surfaces_saved_adapter_error(monkeypatch):
    def get(path):
        if path.endswith('/profiles'):
            return {'profiles':[{'id':'qm','module_id':'qm_indicator'}]}
        return {'state':'disconnected'}

    client=UTMSerialClient('http://localhost:7861',get_json=get)
    def missing(request, **kwargs):
        assert request.full_url.endswith('/qm/connect')
        detail={'code':'port_unavailable','message':'Saved device is unavailable or ambiguous'}
        raise HTTPError(request.full_url,409,'Conflict',{},io.BytesIO(json.dumps({'detail':detail}).encode()))

    monkeypatch.setattr(client.opener,'open',missing)
    with pytest.raises(RuntimeError,match='Saved device is unavailable or ambiguous'):
        client.read(reconnect=True)


def test_fast_polling_reuses_profile_list_but_reconnect_refreshes():
    calls=[]
    def get(path):
        calls.append(path)
        if path.endswith('/profiles'):return {'profiles':[{'id':'qm','module_id':'qm_indicator'}]}
        return sample(now=time.time())
    client=UTMSerialClient('http://localhost:7861',get_json=get)
    for _ in range(10):client.read()
    assert calls.count('/api/serial/profiles')==1
    client.read(reconnect=True)
    assert calls.count('/api/serial/profiles')==2


def test_corrupt_persistence_not_applied(tmp_path):
    path=tmp_path/'state.json';path.write_text('{"gap_mm": NaN}')
    with pytest.raises(ValueError):GapState.load(path,30.)
