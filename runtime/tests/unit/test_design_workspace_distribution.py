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
DISCONNECTED_LAB_ENABLED = False
""" + ast.unparse(ast.Module(body=nodes, type_ignores=[])) + """
assert str(app.url_path_for('workspace')) == '/design'
assert not Path('memory').exists()
assert not any(name in sys.modules for name in ('numpy', 'scipy', 'trimesh', 'serial', 'workspaces.design.service'))
"""
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path,
        env={**os.environ, 'PYTHONPATH': str(RUNTIME)}, capture_output=True, text=True)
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

    # Use explicit private roots outside the wheel. Never depend on the checkout
    # or start service lifespans, camera sessions, workers or live hardware.
    resources = target / '_autonomous_researcher_resources'
    layout = json.loads((resources / 'configs/repository_layout.json').read_text())
    layout.update(repository_root=str(tmp_path / 'private'), runtime_root=str(resources),
                  workspace_root=str(tmp_path / 'private/workspace'),
                  system_root=str(tmp_path / 'private/system'), candidates={})
    guide = Path(layout['system_root']) / 'project/Project_guide.txt'
    guide.parent.mkdir(parents=True)
    guide.write_text('AX4LAB installed application test workspace.', encoding='utf-8')
    config = tmp_path / 'layout.json'
    config.write_text(json.dumps(layout))
    env = {k: v for k, v in os.environ.items() if k not in {'PYTHONPATH', 'ATR_PATH_BINDINGS'}}
    env['ATR_LAYOUT_CONFIG'] = str(config)
    live = '''
import importlib
import re
import sys
from pathlib import Path
root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
from fastapi.testclient import TestClient
from app.main import app, RUNTIME_PATHS
assert RUNTIME_PATHS.runtime_root == root / '_autonomous_researcher_resources'
for name in ('app.main', 'app.saved_runs', 'app.tool_evidence', 'app.virtual_lab_progress',
             'utils.run_outcomes', 'app.planning_schedule', 'workspaces.design.campaign',
             'app.research_setups', 'app.setup_inputs', 'app.virtual_lab_evidence'):
    module = importlib.import_module(name)
    assert Path(module.__file__).resolve().is_relative_to(root), module.__file__
# These handlers load on demand. Some need optional device extras at runtime.
for helper in ('audit_bambu_autoejection_completion', 'lab_equipment_live_utm_validation',
               'lerobot_isaac_data_augmentation', 'lerobot_managed_replay', 'lerobot_synthetic_e2e_smoke'):
    spec = importlib.util.find_spec('scripts.' + helper)
    assert spec is not None and Path(spec.origin).resolve() == root / 'scripts' / (helper + '.py'), helper
client = TestClient(app, base_url='http://localhost', client=('127.0.0.1', 1))
try:
    page = client.get('/live')
    assert page.status_code == 200, page.text[:500]
    assert 'live_cards.js' in page.text and 'virtual-lab.html#progress' in page.text
    for asset in re.findall(r'(?:src|href)="(/static/[^" ]+)"', page.text):
        assert client.get(asset).status_code == 200, asset
    for asset in ('virtual-lab.html', 'virtual-lab-progress.html', 'virtual_lab_progress.js',
                  'saved_runs.js', 'tool_evidence.js', 'run_outcomes.js',
                  'research_setups.js', 'research_setups.css', 'experimental_setup.js'):
        assert client.get('/static/' + asset).status_code == 200, asset
    import xml.etree.ElementTree as ET
    root_url = '/assets/robotis-omx/'
    xml = client.get(root_url + 'omx.xml')
    assert xml.status_code == 200
    model = ET.fromstring(xml.content)
    shapes = [item.attrib['file'] for item in model.findall('.//mesh[@file]')]
    assert len(shapes) == 8
    folder = model.find('compiler').attrib['meshdir'].rstrip('/') + '/'
    for filename in shapes:
        response = client.get(root_url + folder + filename)
        assert response.status_code == 200 and len(response.content) > 84, filename
    scene = client.get(root_url + 'scene/omx_table_layout.web.json')
    assert scene.status_code == 200 and scene.json()['schema'] == 'atr.omx_web_scene.v1'
    progress = client.get('/api/virtual-lab/progress')
    assert progress.status_code == 200, progress.text[:500]
finally:
    client.close()
'''
    check = subprocess.run([sys.executable, '-I', '-c', live, str(target)],
                           cwd=tmp_path, env=env, capture_output=True, text=True)
    assert check.returncode == 0, check.stderr[-6000:]
