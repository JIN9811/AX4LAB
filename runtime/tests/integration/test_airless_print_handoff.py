"""Exercise the shared preparation boundary without device transports."""
import json
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
import pytest
from tests.unit.test_airless_printability import mesh_file, PROCESS
from utils.printing_requirements import initial_requirements, bind_requirements


requires_prusa = pytest.mark.skipif(
    find_spec("device_bridges.printer_fleet.providers.prusa") is None,
    reason="Optional Prusa provider is absent from this installation",
)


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
    assert resolved['process'] == mapped
    path = Path(paths['process']); path.write_text(json.dumps({'type':'process','layer_height':'.35'}))
    with pytest.raises(ValueError, match='layer_exceeds'):
        prepare_bambu_support(stl, tmp_path, paths['machine']+';'+paths['process'], paths['filament'], spec)


def test_local_slicer_profile_reassessment_does_not_require_a_driver(tmp_path):
    from device_bridges.printer_fleet.print_checks import prepare_prusa_support
    from utils.printing_requirements import digest

    stl = mesh_file(tmp_path)
    spec = {"printing_requirements": initial_requirements(stl)}
    source = tmp_path / "profile.ini"
    data = ("nozzle_diameter = 0.4\nlayer_height = 0.2\n"
            "bed_shape = 0x0,250x0,250x210,0x210\nmax_print_height = 220\nfilament_type = PLA\n")
    source.write_text(data, encoding="utf-8-sig")
    before = source.read_bytes()
    checked, evidence = prepare_prusa_support(stl, source, spec, ["--layer-height=0.15"])
    assert checked["stage"] == "preflight"
    assert checked["printable"] is None
    assert checked["process"]["layer_height_mm"] == pytest.approx(.15)
    assert checked["process"]["build_volume_mm"] == [250, 210, 220]
    assert evidence["profile_sha256"] == digest(evidence["profile"])
    with pytest.raises(ValueError):
        prepare_prusa_support(stl, source, spec, ["--layer-height=0.2", "--layer-height=0.3"])
    assert source.read_bytes() == before
    assert spec["printing_requirements"] == initial_requirements(stl)
    for bad in [data + "layer_height = 0.5\n", data.replace("0.4", "NaN"), "invalid"]:
        source.write_text(bad)
        with pytest.raises(ValueError):
            prepare_prusa_support(stl, source, spec, [])


@requires_prusa
def test_prusa_virtual_cannot_certify_printability(tmp_path):
    from device_bridges.printer_fleet.providers.prusa import PrusaSlicerRunner, SlicerConfig
    stl = mesh_file(tmp_path)
    result = PrusaSlicerRunner(SlicerConfig(), repo_root=tmp_path).slice(stl, specimen_id='sim', simulate=True,
        experiment_spec={'printing_requirements':initial_requirements(stl)})
    assert result['ok'] and result['printing_requirements']['stage'] == 'simulated'
    assert result['printing_requirements']['printable'] is None


GCODE = '; generated by PrusaSlicer\nG28\nG1 X10 Y10 E1\nM84\n'


def prusa_runner(tmp_path, extra_template=()):
    from device_bridges.printer_fleet.providers.prusa import PrusaSlicerRunner, SlicerConfig
    profile = tmp_path/'profile.ini'
    profile.write_text('nozzle_diameter = 0.4\nlayer_height = 0.2\n'
        'bed_shape = 0x0,256x0,256x256,0x256\nmax_print_height = 256\nfilament_type = PLA\n')
    config = SlicerConfig(enabled=True, executable_path='/bin/true',
        executable_env='AX4LAB_TEST_SLICER_UNSET', output_dir=str(tmp_path/'gcode'),
        profile_map={'test':str(profile)})
    config.command_template += list(extra_template)
    return PrusaSlicerRunner(config, repo_root=tmp_path)


@requires_prusa
def test_prusa_checked_attempt_never_accepts_previous_gcode(tmp_path, monkeypatch):
    runner = prusa_runner(tmp_path)
    stl = mesh_file(tmp_path)
    spec = {'printing_requirements':initial_requirements(stl)}
    legacy = runner._output_path(stl, 'repeat')
    legacy.write_text(GCODE)
    attempts = []
    def cli(argv, **kwargs):
        output = Path(argv[argv.index('--output')+1])
        attempts.append(output)
        if len(attempts) == 1:
            output.write_text(GCODE)
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    monkeypatch.setattr('subprocess.run', cli)
    first = runner.slice(stl, specimen_id='repeat', simulate=False, printer_profile='test', experiment_spec=spec)
    second = runner.slice(stl, specimen_id='repeat', simulate=False, printer_profile='test', experiment_spec=spec)
    assert first['ok'], first
    assert not second['ok'], second
    assert attempts[0] != attempts[1] != legacy
    assert legacy.read_text() == GCODE


@pytest.mark.parametrize('load_args', [('--load', '{profile_path}'), ('--load={profile_path}',)])
@requires_prusa
def test_prusa_checked_template_loads_assessed_profile_once(tmp_path, monkeypatch, load_args):
    runner = prusa_runner(tmp_path, load_args)
    stl = mesh_file(tmp_path)
    commands = []
    def cli(argv, **kwargs):
        commands.append(argv)
        Path(argv[argv.index('--output')+1]).write_text(GCODE)
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    monkeypatch.setattr('subprocess.run', cli)
    result = runner.slice(stl, specimen_id='profile', simulate=False, printer_profile='test',
        experiment_spec={'printing_requirements':initial_requirements(stl)})
    assert result['ok'], result
    argv = commands[0]
    assert sum(a.split('=')[0] == '--load' for a in argv) == 1
    assert argv[argv.index('--load')+1] == str(tmp_path/'profile.ini')


@pytest.mark.parametrize('args', [('--load', '/different.ini'), ('--load=/different.ini',),
                                   ('--rotate=90',), ('--load',)])
@requires_prusa
def test_prusa_checked_template_rejects_conflicting_profile_or_rotation(tmp_path, monkeypatch, args):
    runner = prusa_runner(tmp_path, args)
    stl = mesh_file(tmp_path)
    def no_cli(*args, **kwargs):
        pytest.fail('Conflicting request must not invoke slicer')
    monkeypatch.setattr('subprocess.run', no_cli)
    result = runner.slice(stl, specimen_id='conflict', simulate=False, printer_profile='test',
        experiment_spec={'printing_requirements':initial_requirements(stl)})
    assert result['failure_code'] == 'PRINT_CHECK_CONFLICTING_ARGUMENTS'


def test_bambu_checked_retry_uses_fresh_output_directory(tmp_path, monkeypatch):
    import zipfile
    from device_bridges.printer_fleet.bridge import BambuSlicerConfig, BambuStudioSlicerRunner
    stl = mesh_file(tmp_path)
    paths = profiles(tmp_path)
    runner = BambuStudioSlicerRunner(BambuSlicerConfig(enabled=True,
        executable_path='/bin/true', executable_env='AX4LAB_TEST_SLICER_UNSET',
        output_dir=str(tmp_path/'bambu')), repo_root=tmp_path)
    outputs = []
    def cli(argv, **kwargs):
        path = Path(argv[argv.index('--outputdir')+1])/argv[argv.index('--export-3mf')+1]
        outputs.append(path)
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('Metadata/plate_1.gcode', GCODE)
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    monkeypatch.setattr('subprocess.run', cli)
    for _ in range(2):
        result = runner.slice(stl, specimen_id='repeat', auto_orient=False,
            load_settings=paths['machine']+';'+paths['process'], load_filaments=paths['filament'],
            experiment_spec={'printing_requirements':initial_requirements(stl)})
        assert result['ok'], result
    assert outputs[0] != outputs[1]
    assert all(p.is_file() for p in outputs)


@requires_prusa
def test_prusa_final_evidence_reaches_specimen_fabrication_report(tmp_path, monkeypatch):
    from device_bridges.printer_fleet.providers.prusa import PrinterAgenticWorkflow, PrusaBridgeConfig
    from agents.specimen.agent import SpecimenMakingAgent
    from orchestrator.state import Mode, OrchestratorState, Stage
    from mcp_tools.printability import assess_mesh_printability
    from utils.printing_requirements import finalize_print_check
    stl = mesh_file(tmp_path)
    gcode = tmp_path/'final.gcode'; gcode.write_text(GCODE)
    preflight = assess_mesh_printability(stl, PROCESS)
    final = finalize_print_check(preflight, stl, gcode, {'profile':'tested'})
    config = PrusaBridgeConfig.from_devices_config({"devices": {"printer": {
        "mode": "test", "provider": "prusa_mk4s", "live": {"transport": "virtual"},
        "connection_memory_path": str(tmp_path / "unused.json"),
        "slicer": {"enabled": False, "output_dir": str(tmp_path / "sliced")},
    }}}, repo_root=tmp_path)
    workflow = PrinterAgenticWorkflow(config, repo_root=tmp_path)
    monkeypatch.setattr(workflow.slicer, 'slice', lambda *a, **k: {
        'ok':True, 'sliced_path':str(gcode), 'printing_requirements':final})
    response = workflow.prepare({'runtime_mode':'test', 'specimen_id':'evidence', 'stl_path':str(stl),
        'experiment_spec':{'printing_requirements':preflight}, 'ejection':{'enabled':False}})
    assert response['ok'], response
    report = SpecimenMakingAgent()._build_fabrication_report(
        state=OrchestratorState(run_id='evidence', experiment_id='test', mode=Mode.TEST, stage=Stage.SPECIMEN),
        spec={'printing_requirements':preflight}, candidate='c1', specimen_id='evidence',
        geometry_result={'ok':True}, mesh_result={'ok':True}, manufacturability_result={'ok':True},
        handoff_result={}, experiment_response={}, printer_response=response, printer_payload={},
        protocol_note='', live_gui_test_spec=False, printer_test_path='physical_print',
        top_cap_enabled=False, bottom_cap_enabled=False, geometry_payload={})
    assert report['digital_thread']['printing_requirements'] == final
