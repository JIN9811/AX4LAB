"""Installed-wheel consumers must work without the checkout on sys.path."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

RUNTIME = Path(__file__).resolve().parents[2]


def test_all_installed_tire_geometry_sources_ship_in_both_distributions():
    manifest = json.loads((RUNTIME / 'distribution-files.json').read_text())
    module = RUNTIME / 'workspaces/design/modules/airless_tire_designer'
    files = {str(p.relative_to(RUNTIME)) for p in module.rglob('*')
             if p.is_file() and p.suffix in {'.py', '.yaml', '.svg'}}
    files.update(str(p.relative_to(RUNTIME)) for p in
                 (RUNTIME / 'workspaces/design/providers').glob('airless*.py'))
    for section in ('wheel', 'sdist'):
        assert not files - set(manifest[section]), (section, sorted(files - set(manifest[section])))


def test_main_binding_registers_design_without_numerical_imports(tmp_path):
    # Execute only the actual host's Design binding, not its equipment bootstrap.
    tree = ast.parse((RUNTIME / 'app/main.py').read_text())
    nodes = [node for node in tree.body if
             isinstance(node, ast.ImportFrom) and node.module == 'workspaces.design.host' or
             isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and
             isinstance(node.value.func, ast.Name) and node.value.func.id == 'install_design_workspace']
    script = """
import sys
from pathlib import Path
from types import SimpleNamespace
from fastapi import FastAPI
app = FastAPI()
RUNTIME_PATHS = SimpleNamespace(memory_root=Path('memory'), artifact_root=Path('artifacts'))
templates = None
""" + ast.unparse(ast.Module(body=nodes, type_ignores=[])) + """
assert str(app.url_path_for('workspace')) == '/design'
assert not Path('memory').exists()
assert not any(name in sys.modules for name in ('numpy', 'scipy', 'trimesh', 'serial', 'workspaces.design.service'))
"""
    # The host sets the verification-kit flag before the extracted binding.
    # Neither configuration should instantiate the numerical worker on import.
    for enabled in (False, True):
        result = subprocess.run([sys.executable, '-c', f'DISCONNECTED_LAB_ENABLED = {enabled}\n' + script],
            cwd=tmp_path, env={**os.environ, 'PYTHONPATH': str(RUNTIME)}, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr


def test_extracted_wheel_discovers_sources_and_serves_gui_api(tmp_path):
    from workspaces.design.catalog import DesignCatalog
    source_catalog = DesignCatalog()
    assert not source_catalog.errors, source_catalog.errors
    expected_geometries = sorted(source_catalog.geometries)
    build = subprocess.run([sys.executable, 'setup.py', 'egg_info', '--egg-base', str(tmp_path),
        'build', '--build-base', str(tmp_path/'build'), 'bdist_wheel',
        '--bdist-dir', str(tmp_path/'bdist'), '--dist-dir', str(tmp_path/'dist')],
        cwd=RUNTIME, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr[-6000:]
    wheel = next((tmp_path/'dist').glob('*.whl'))
    target = tmp_path/'installed'
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(target)
    script = """
import sys
import re
import json
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root = Path(sys.argv[1])
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from types import SimpleNamespace
from workspaces.design.host import install_design_workspace
assert not any(n in sys.modules for n in ('numpy', 'trimesh', 'serial'))
from workspaces.design.catalog import DesignCatalog
catalog = DesignCatalog()
assert not catalog.errors, catalog.errors
assert sorted(catalog.geometries) == [tuple(key) for key in json.loads(sys.argv[2])]
assert Path(sys.modules['workspaces.design.catalog'].__file__).is_relative_to(root)
for record in catalog.geometries.values():
    assert 'utils/source_identity.py' in record['source_files']
    assert 'workspaces/design/contracts.py' in record['source_files']
    assert record['provider_path'].is_file() and record['descriptor_path'].is_file()
from workspaces.design.engine import normalize_request
assert normalize_request(dict(module_id='metamaterial_unit_cell_designer',geometry_id='simple_cubic',provider_version='1.0.0'),catalog)['resolution'] == 128
from agents.design import geometry_adapter
assert Path(geometry_adapter.__file__).is_relative_to(root)
from workspaces.design.engine import generate_geometry
receipt = generate_geometry(dict(module_id='metamaterial_unit_cell_designer',geometry_id='simple_cubic',provider_version='1.0.0',quality='final',resolution=96),Path('mesh'),identity={},catalog=catalog)
assert receipt['final_geometry_valid'] and receipt['checks']['stl_reload'] == 'passed'
resources = root/'_autonomous_researcher_resources/web'
app = FastAPI()
app.mount('/static', StaticFiles(directory=resources/'static'), name='static')
install_design_workspace(app, SimpleNamespace(memory_root=Path('memory'),artifact_root=Path('artifacts')), Jinja2Templates(directory=resources/'templates'))
with TestClient(app, base_url='http://localhost', client=('127.0.0.1',1)) as c:
    page = c.get('/design')
    assert page.status_code == 200
    assert len(c.get('/api/design/modules/metamaterial_unit_cell_designer/geometries').json()['geometries']) == 14
    contract = c.get('/api/design/modules/metamaterial_unit_cell_designer/geometries/spinodoid/contract')
    assert contract.status_code == 200, contract.text
    assert contract.json()['request_template']['seed'] == 42
    layout = c.post('/api/design/layout', json={'request':dict(module_id='airless_tire_designer',geometry_id='airless_tpms_primitive',provider_version='1.0.0',parameters=dict(placement_mode='cylindrical_cells',cell_height_mm=20,cell_radius_mm=14,arc_count=8,density_mode='volume_fraction',target_volume_fraction=.3))})
    assert layout.status_code == 200, layout.text
    assert layout.json()['layout_mesh']['kind'] == 'placement_only'
    assert layout.json()['geometry_validated'] is False
    for asset in ('design_workspace.js','design_workspace.css','workspace_icons/design.svg'):
        assert c.get('/static/'+asset).status_code == 200, asset
    for asset in re.findall(r'(?:src|href)="(/static/[^" ]+)"', page.text):
        assert c.get(asset).status_code == 200, asset
"""
    result = subprocess.run([sys.executable, '-I', '-c', script, str(target), json.dumps(expected_geometries)], cwd=tmp_path,
        env={k:v for k,v in os.environ.items() if k != 'PYTHONPATH'}, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
