import time
import re
from concurrent.futures import Future
from pathlib import Path
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from workspaces.design.engine import generate_geometry
from workspaces.design.catalog import DesignCatalog
from workspaces.design.service import DesignService, DesignError
from workspaces.design.api import create_router


class LocalGeometry:
    def submit(self, operation, payload, **kwargs):
        assert operation == 'geometry.design_generate'
        future = Future()
        try:
            future.set_result(generate_geometry(payload['request'], Path(payload['output_dir']),
                identity=payload['identity'], catalog=DesignCatalog()))
        except Exception as exc:
            future.set_exception(exc)
        return future, None


@pytest.mark.parametrize('geometry,parameters,expected_shape', [
    ('airless_straight', {}, [214, 214, 1]),
    ('airless_honeycomb', {'outer_diameter_mm':120, 'inner_diameter_mm':80,
        'width_mm':20, 'spoke_thickness_mm':1.8}, [201, 201, 1]),
])
def test_section_download_receipt_integrity_and_restart(tmp_path, geometry, parameters, expected_shape):
    memory, artifacts = tmp_path/'memory', tmp_path/'artifacts'
    service = DesignService(memory, artifacts, executor=LocalGeometry())
    app = FastAPI(); app.include_router(create_router(service))
    try:
        with TestClient(app, base_url='http://localhost', client=('127.0.0.1', 123)) as client:
            body = {'request': {'module_id': 'airless_tire_designer', 'geometry_id': geometry,
                'provider_version':'1.0.0', 'parameters':parameters}, 'idempotency_key':'actual-section'}
            submitted = client.post('/api/design/jobs', json=body)
            assert submitted.status_code == 202, submitted.text
            job = submitted.json()
            deadline = time.monotonic()+30
            while time.monotonic() < deadline:
                job = service.job(job['id'])
                if job['state'] in ('succeeded','failed'): break
                time.sleep(.05)
            assert job['state'] == 'succeeded', job
            assert job['receipt']['provider_metadata']['grid_shape'] == expected_shape
            assert job['receipt']['request']['parameters'] | parameters == job['receipt']['request']['parameters']
            stl = client.get(job['artifact_urls']['stl'])
            assert stl.status_code == 200 and len(stl.content) > 84
            assert stl.content == service.artifact(job['id'], 'stl').read_bytes()
            size = 'od142_id82_w28mm' if geometry == 'airless_straight' else 'od120_id80_w20mm'
            filename = stl.headers['content-disposition'].split('filename="')[1].rstrip('"')
            assert re.fullmatch(geometry + r'_planar_extruded_' + size + r'_[0-9a-f]{12}\.stl', filename)
            url = job['artifact_urls']['section_svg']
            result = client.get(url)
            assert result.status_code == 200
            assert result.headers['content-type'].startswith('image/svg+xml')
            assert result.headers['content-disposition'] == f'attachment; filename="{filename[:-4]}_section.svg"'
            assert 'sandbox' in result.headers['content-security-policy']
            assert client.get(url.replace('section_svg','unknown')).status_code == 404
            section = service.artifact(job['id'], 'section_svg')
            assert section.read_bytes() == result.content
            assert client.post('/api/design/jobs', json=body).json()['id'] == job['id']
    finally:
        service.shutdown()
    service = DesignService(memory, artifacts, executor=LocalGeometry())
    try:
        assert service.artifact(job['id'], 'section_svg').read_bytes() == result.content
        section.write_text('<svg/>')
        with pytest.raises(DesignError, match='hash'):
            service.artifact(job['id'], 'stl')
    finally:
        service.shutdown()
