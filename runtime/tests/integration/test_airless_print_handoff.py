"""Exercise the shared preparation boundary without device transports."""
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from tests.unit.test_airless_printability import mesh_file, PROCESS
from utils.printing_requirements import initial_requirements, bind_requirements


def test_legacy_omission_and_stale_stl_binding(tmp_path):
    stl = mesh_file(tmp_path)
    payload = {'stl_path':str(stl), 'experiment_spec':{'material':'PLA'}}
    assert bind_requirements(payload) == payload
    payload['printing_requirements'] = initial_requirements(stl)
    bound = bind_requirements(payload)
    assert bound['experiment_spec']['printing_requirements'] == payload['printing_requirements']
    assert 'printing_requirements' not in payload['experiment_spec']
    with pytest.raises(ValueError, match='pre-sliced'):
        bind_requirements({**payload, 'print':{'artifact_url':'http://localhost/old.3mf'}})
    stl.write_bytes(b'changed')
    with pytest.raises(ValueError, match='hash'): bind_requirements(payload)


def test_generic_preflight_is_shared_and_handoff_carries_requirements(tmp_path):
    from agents.design.geometry_adapter import check_manufacturing
    from mcp_tools.mock_tools import _create_specimen_handoff
    stl = mesh_file(tmp_path)
    result = check_manufacturing({'stl_path':str(stl), 'geometry_request':{
        'module_id':'metamaterial_unit_cell_designer','geometry_id':'simple_cubic','provider_version':'1.0.0'},
        'constraints':{'nozzle_diameter_mm':.4,'layer_height_mm':.2,'max_specimen_size_mm':[30,30,30]},
        'material':'PLA','mesh_report':{'ok':True}})
    assert result['ok'], result
    assert result['printing_requirements']['printable'] is None
    handoff = _create_specimen_handoff({'specimen_id':'test', 'geometry_result':{'stl_path':str(stl)},
        'experiment_spec':{'printing_requirements':result['printing_requirements']},
        'manufacturability_result':result})
    assert handoff['handoff_package']['printing_requirements'] == result['printing_requirements']


def profiles(tmp_path):
    values = {'machine':{'type':'machine','nozzle_diameter':['.4'], 'printable_area':['0x0','256x0','256x256','0x256'],'printable_height':'256'},
              'process':{'type':'process','layer_height':'.2','enable_support':'0'},
              'filament':{'type':'filament','filament_type':['PLA']}}
    result = {}
    for key, value in values.items():
        path = tmp_path/(key+'.json'); path.write_text(json.dumps(value)); result[key] = str(path)
    return result


def test_bambu_effective_profile_support_and_stale_profile_reassessment(tmp_path):
    from device_bridges.printer_fleet.print_checks import prepare_bambu_support
    stl = mesh_file(tmp_path, True); paths = profiles(tmp_path)
    spec = {'printing_requirements':initial_requirements(stl), 'support_removal_verified':True}
    settings, req, resolved = prepare_bambu_support(stl, tmp_path, paths['machine']+';'+paths['process'], paths['filament'], spec)
    assert req['support_required'] is True and req['printable'] is None
    mapped = json.loads(Path(settings.split(';')[-1]).read_text())
    assert mapped['enable_support'] == '1'
    assert json.loads(Path(paths['process']).read_text())['enable_support'] == '0'
    old = resolved
    path = Path(paths['process']); path.write_text(json.dumps({'type':'process','layer_height':'.35'}))
    with pytest.raises(ValueError, match='layer_exceeds'):
        prepare_bambu_support(stl, tmp_path, paths['machine']+';'+paths['process'], paths['filament'], spec)


def test_prusa_virtual_cannot_certify_printability(tmp_path):
    from device_bridges.printer_fleet.providers.prusa import PrusaSlicerRunner, SlicerConfig
    stl = mesh_file(tmp_path)
    result = PrusaSlicerRunner(SlicerConfig(), repo_root=tmp_path).slice(stl, specimen_id='sim', simulate=True,
        experiment_spec={'printing_requirements':initial_requirements(stl)})
    assert result['ok'] and result['printing_requirements']['stage'] == 'simulated'
    assert result['printing_requirements']['printable'] is None
