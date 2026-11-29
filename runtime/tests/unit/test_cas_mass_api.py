"""Exercise the real serial HTTP adapter; only physical transport is synthetic."""
from copy import deepcopy
import json
import os
from pathlib import Path
import socket
import subprocess
import time

from fastapi import FastAPI
import httpx
import pytest

from tests.unit.test_serial_service import FakeTransport


@pytest.fixture
def cas(tmp_path, monkeypatch):
    def deny(*a, **kw):
        if a and isinstance(a[0], list) and a[0][:1] == ['fc-list']:
            raise FileNotFoundError('Font discovery is unavailable in the offline test')
        raise AssertionError('External transport/process is forbidden')
    monkeypatch.setattr(socket.socket, 'connect', deny)
    monkeypatch.setattr(socket.socket, 'connect_ex', deny)
    monkeypatch.setattr(subprocess, 'Popen', deny)
    from device_bridges.serial_communication.service import SerialService
    from device_bridges.serial_communication.api import create_router
    transport = FakeTransport(reply=False)
    service = SerialService(tmp_path/'serial.json', tmp_path/'logs',
        port_provider=lambda: [{'port':'/dev/synthetic-cas','device_id':'fixture-scale','available':True}],
        transport_factory=lambda settings: transport)
    profile = service.create_profile({'module_id':'cas_mwii_plus', 'settings':{'port':'/dev/synthetic-cas'}})
    service.connect(profile['id'])
    payload = dict(session_id=service.status(profile['id'])['session_id'], revision=profile['revision'], tolerance_kg=0.000001)
    for name, value in [('tare', 2), ('gross', 14.5)]:
        payload[name] = []
        for _ in range(3):
            prior = (service.latest(profile['id'])['measurement'] or {}).get('sequence')
            transport.queue.put(f'12:00:00 W: {value} g\r\n'.encode())
            end = time.monotonic()+1
            while (service.latest(profile['id'])['measurement'] or {}).get('sequence') == prior:
                assert time.monotonic() < end
                time.sleep(.002)
            payload[name].append(service.latest(profile['id'])['measurement']['sequence'])
    app = FastAPI()
    app.include_router(create_router(service))
    case = dict(app=app, service=service, transport=transport, profile=profile, payload=payload,
                url=f"/api/serial/profiles/{profile['id']}/mass-window")
    yield case
    assert transport.sent == []
    service.shutdown()


async def post(c, payload=None, **kwargs):
    client_host = kwargs.pop('client_host', '127.0.0.1')
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=c['app'], client=(client_host,123)),
                                 base_url='http://127.0.0.1') as client:
        return await client.post(c['url'], json=c['payload'] if payload is None else payload, **kwargs)


@pytest.mark.asyncio
async def test_read_only_mass_api_preserves_protocol_limits_and_repeat_safety(cas):
    before = cas['service'].status(cas['profile']['id'])
    response = await post(cas)
    assert response.status_code == 200, response.text
    row = response.json()
    assert row['schema'] == 'ax4lab.cas_mass_window.v1'
    assert row['net_kg'] == pytest.approx(.0125)
    assert row['unit'] == 'kg' and row['source'] == 'synthetic'
    assert row['stability'] == 'observed_range_not_device_stability_flag'
    assert row['attribution'] == {'status':'not_provided_by_protocol'}
    assert len(row['samples']) == 6
    assert all(sample['stable'] is None and 'run_id' not in sample and 'specimen_id' not in sample for sample in row['samples'])
    again = await post(cas)
    assert again.status_code == 200 and again.json()['samples'] == row['samples']
    assert cas['service'].status(cas['profile']['id'])['tx_bytes'] == before['tx_bytes'] == 0
    assert not cas['service'].recordings()
    if output := os.environ.get('AX4LAB_VERIFICATION_OUTPUT'):
        (Path(output)/'cas_api_trace.json').write_text(json.dumps({'request':cas['payload'], 'response':row,
            'transport_writes':0,'run_created':False,'equipment_authorized':False}, indent=2))


@pytest.mark.asyncio
@pytest.mark.parametrize('change', [
    {'revision':True}, {'tolerance_kg':True}, {'tolerance_kg':0}, {'tolerance_kg':'0.01'},
    {'tare':[1,2]}, {'gross':list(range(1,14))}, {'session_id':''}, {'revision':'1'},
    {'run_id':'invented-run'}, {'specimen_id':'invented-specimen'}, {'profile_id':'another'},
])
async def test_mass_api_rejects_malformed_or_invented_attribution(cas, change):
    assert (await post(cas, {**cas['payload'], **change})).status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize('fault', ['session','revision','unstable','stale','unit','missing','reordered','disconnected'])
async def test_mass_api_holds_unavailable_evidence(cas, fault):
    payload = deepcopy(cas['payload'])
    session = cas['service']._session(cas['profile']['id'])
    if fault == 'session': payload['session_id'] = 'foreign-session'
    elif fault == 'revision': payload['revision'] += 1
    elif fault == 'reordered': payload['gross'].reverse()
    elif fault == 'missing': payload['gross'][-1] += 50
    elif fault == 'disconnected': cas['service'].disconnect(cas['profile']['id'])
    else:
        with session.cv:
            row = next(row for row in session.history if row['sequence']==payload['gross'][-1])
            if fault == 'unstable': row['values']['weight'] += 5
            elif fault == 'stale': row['received_at'] -= 120
            elif fault == 'unit': row['units']['weight'] = 'PCS'
    response = await post(cas, payload)
    assert response.status_code == 409, response.text
    assert response.json()['detail']['code'] == 'mass_evidence_unavailable'


@pytest.mark.asyncio
@pytest.mark.parametrize('kwargs', [
    {'client_host':'198.51.100.2'}, {'headers':{'origin':'https://untrusted.invalid'}},
    {'headers':{'sec-fetch-site':'cross-site'}},
])
async def test_mass_api_keeps_existing_local_access_policy(cas, kwargs):
    assert (await post(cas, **kwargs)).status_code == 403
