from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from device_bridges.lab_equipment.api import create_router
from device_bridges.lab_equipment.service import LabEquipmentBridge


QM = 'utm_6db4e847e56c439a'
SHIMADZU = 'utm_windows_v1'
PARAMETERS = dict(x_mm=31.5, y_mm=42.5, z_mm=55.5,
                  end_displacement_mm=12.5, speed_mm_min=12.5, load_range_kgf=10000)


@pytest.fixture
def fixture(tmp_path):
    calls = []
    flow = {'flow_digest': 'reviewed-flow', 'flow': {'enabled': True},
            'readiness': {'ready': True}, 'execution': {}}
    def profile(key):
        if key not in (QM, SHIMADZU, 'unbound'):
            raise ValueError('unknown profile')
        return {'profile_id': key}
    async def run(key, payload):
        calls.append(('run', key, deepcopy(payload)))
        return {'ok': True, 'summary': 'completed', 'execution_scope': {'experiment_id': 'E-new'},
                'data': {'equipment_handoff': {'ready_for_analysis': True}}}
    async def stop(key):
        calls.append(('stop', key))
        return {'ok': True, 'status': 'idle', 'cancel_requested': True}
    async def preflight(key):
        return {'ok': True, 'non_actuating': True}
    def measurement(key, tool):
        calls.append(('measurement', key, tool))
        return {'ok': True, 'measurement': {'values': {'load': 0, 'disp2': 314.46}}}
    host = SimpleNamespace(profile=profile, flow=lambda key: deepcopy(flow), run=run,
        stop=stop, preflight=preflight, measurement=measurement, latest=lambda key: None)
    service = LabEquipmentBridge(host, tmp_path)
    app = FastAPI()
    app.include_router(create_router(service))
    return SimpleNamespace(client=TestClient(app), service=service, host=host,
                           root=tmp_path, calls=calls, flow=flow)


def route(profile, operation=''):
    return f'/api/equipment/profiles/{profile}/bridge' + (f'/{operation}' if operation else '')


def request(**changes):
    return {'confirm_execute': True, 'flow_digest': 'reviewed-flow',
            'parameters': PARAMETERS, **changes}


def test_discovery_describes_both_devices_without_contacting_hardware(fixture):
    modules = fixture.client.get('/api/equipment/bridge/modules').json()['modules']
    assert {m['module_id'] for m in modules} == {'qm100t', 'shimadzu_trapezium'}
    qm = fixture.client.get(route(QM)).json()
    shimadzu = fixture.client.get(route(SHIMADZU)).json()
    assert qm['parameters_schema']['properties']['load_range_kgf']['enum'] == [2000, 5000, 10000]
    assert shimadzu['parameter_source'] == 'instrument_method'
    assert shimadzu['capabilities']['measurement'] is False
    assert qm['position_presets']['write_supported'] is False
    assert fixture.calls == []


@pytest.mark.parametrize('patch', [dict(speed_mm_min=0), dict(load_range_kgf=1234),
    dict(end_displacement_mm=60), dict(extra='ignored?')])
def test_invalid_parameters_never_dispatch(fixture, patch):
    response = fixture.client.post(route(QM, 'run'), json=request(parameters={**PARAMETERS, **patch}))
    assert response.status_code == 422
    assert fixture.calls == []


def test_validation_preserves_decimals_without_applying_them(fixture):
    response = fixture.client.post(route(QM, 'parameters/validate'), json={'parameters': PARAMETERS})
    assert response.status_code == 200
    assert response.json()['parameters'] == PARAMETERS
    assert response.json()['non_actuating'] is True
    assert fixture.calls == []


@pytest.mark.parametrize('profile', [QM, SHIMADZU])
@pytest.mark.parametrize('patch,status', [({'confirm_execute': False}, 422),
    ({'confirm_execute': 'true'}, 422), ({'flow_digest': 'old'}, 409)])
def test_confirmation_and_digest_are_required_for_each_module(fixture, profile, patch, status):
    parameters = PARAMETERS if profile == QM else {}
    response = fixture.client.post(route(profile, 'run'), json=request(parameters=parameters, **patch))
    assert response.status_code == status
    assert fixture.calls == []


def test_shimadzu_rejects_qm_settings_instead_of_ignoring_them(fixture):
    response = fixture.client.post(route(SHIMADZU, 'run'), json=request())
    assert response.status_code == 422
    assert fixture.calls == []


@pytest.mark.parametrize('profile,parameters', [(QM, PARAMETERS), (SHIMADZU, {})])
def test_same_run_route_preserves_canonical_engine_and_profile_scoped_results(fixture, profile, parameters):
    response = fixture.client.post(route(profile, 'run'), json=request(parameters=parameters))
    assert response.status_code == 200
    data = response.json()
    assert data['execution_scope']['experiment_id'] == 'E-new'
    assert data['profile_id'] == profile
    assert data['data']['equipment_handoff']['ready_for_analysis'] is True
    dispatch = fixture.calls[0]
    assert dispatch[:2] == ('run', profile)
    assert dispatch[2]['flow_digest'] == 'reviewed-flow'
    assert dispatch[2].get('qm100t_trial') == (PARAMETERS if profile == QM else None)
    reopened = LabEquipmentBridge(fixture.host, fixture.root)
    assert reopened.result(profile)['result']['execution_scope']['experiment_id'] == 'E-new'
    other = SHIMADZU if profile == QM else QM
    assert reopened.result(other)['result'] is None


def test_disabled_or_unready_flow_cannot_run(fixture):
    fixture.flow['readiness']['ready'] = False
    assert fixture.client.post(route(QM, 'run'), json=request()).status_code == 409
    fixture.flow['readiness']['ready'] = True
    fixture.flow['flow']['enabled'] = False
    assert fixture.client.post(route(QM, 'run'), json=request()).status_code == 409
    assert fixture.calls == []


def test_stop_preserves_profile_and_requires_explicit_confirmation(fixture):
    assert fixture.client.post(route(QM, 'stop'), json={}).status_code == 422
    response = fixture.client.post(route(QM, 'stop'), json={'confirm_execute': True})
    assert response.json()['cancel_requested'] is True
    assert fixture.calls == [('stop', QM)]


def test_measurement_is_profile_scoped_and_unsupported_device_never_reads_qm(fixture):
    assert fixture.client.get(route(SHIMADZU, 'measurement')).status_code == 501
    assert fixture.calls == []
    response = fixture.client.get(route(QM, 'measurement'))
    assert response.json()['measurement']['values']['disp2'] == 314.46
    assert fixture.calls == [('measurement', QM, 'equipment.pyautogui.qm100t_measurement')]


@pytest.mark.parametrize('profile', ['missing', 'unbound', '..'])
def test_unknown_or_unbound_profiles_do_not_fall_back_to_selected_device(fixture, profile):
    assert fixture.client.post(route(profile, 'run'), json=request()).status_code == 404
    assert fixture.calls == []
