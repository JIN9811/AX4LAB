"""Target filesystem and positive distribution contracts; no app import."""
from pathlib import Path
import json
import os
import hashlib
import shutil
import subprocess
import sys
import stat
import tarfile
import zipfile

import pytest

RUNTIME = Path(__file__).resolve().parents[2]


def test_workcell_deployment_includes_queue_and_observation_owners():
    from scripts.check_live_deployment import files, ROUTES
    manifest = json.loads((RUNTIME / "distribution-files.json").read_text())
    required = {"app/specimen_pipeline.py", "app/workcell_review.py", "experiments/specimen_queue.py",
                "app/rs_startup.py", "app/workcell_display.py", "agents/manipulation/preparation.py",
                "experiments/transfer_mass.py", "experiments/removal.py", "orchestrator/cycle_progress.py",
                "agents/vision/agent.py", "agents/vision/pickup.py", "agents/manipulation/saved_task.py",
                "device_bridges/lerobot/saved_runs.py", "device_bridges/printer_fleet/dispatch.py"}
    assert required <= set(files(RUNTIME))
    assert required <= set(manifest["wheel"]) & set(manifest["sdist"])
    assert {"/workcell", "/workcell/recovery", "/workcell/proposal"} <= ROUTES["app/experiment_library.py"]


def test_installed_harness_and_domain_routes_ship_and_are_checked():
    from scripts.check_live_deployment import files
    manifest = json.loads((RUNTIME / "distribution-files.json").read_text())
    required = {
        "agents/core/orchestrator/owner.py",
        "app/equipment_requests.py",
        "app/lerobot_requests.py",
        "app/lerobot_routes.py",
        "app/objective_requests.py",
        "app/planning_display.py",
        "app/printer_requests.py",
        "app/runtime_requests.py",
        "device_bridges/dispatch.py",
        "orchestrator/module_tools.py",
    }
    assert required <= set(manifest["wheel"]) & set(manifest["sdist"]) & set(files(RUNTIME))
    checks = {"tests/unit/test_installed_harness.py", "tests/unit/test_installed_bridge.py",
              "tests/unit/test_core_boundaries.py"}
    assert checks <= set(manifest["sdist"]) and not checks.intersection(manifest["wheel"])


def test_native_owners_ship_with_matching_declarations_and_offline_probes():
    from scripts.check_live_deployment import files
    manifest = json.loads((RUNTIME / "distribution-files.json").read_text())
    required = {"agents/harness/owner_decision.py", "agents/equipment/agent.py",
                "agents/equipment/computer_use.py", "agents/equipment/decision.py",
                "agents/core/knowledge/decision.py", "agents/core/knowledge/source_curation.py",
                "agents/core/orchestrator/decision.py", "agents/design/decision.py",
                "agents/bo/decision.py", "agents/analysis/decisions.py", "agents/specimen/decision.py",
                "graphs/modules/orchestrator/module.yaml", "graphs/modules/equipment/module.yaml"}
    assert required <= set(files(RUNTIME))
    assert required <= set(manifest["wheel"]) & set(manifest["sdist"])
    assert {"tests/unit/test_cognitive_native_gaps.py", "tests/unit/test_operational_native_gaps.py",
            "tests/unit/test_orc_workcell_native.py"} <= set(manifest["sdist"])


def test_computer_use_distribution_contains_host_imports_and_browser_helper():
    contract = json.loads((RUNTIME / 'distribution-files.json').read_text())
    modules = {'agents/equipment/computer_use.py', 'utils/equipment_computer_use_settings.py',
               'Pyautogui_server_for_window/bridge/computer_use_contract.py',
               'Pyautogui_server_for_window/bridge/computer_use_runtime.py'}
    assert modules <= set(contract['wheel'])
    assert modules <= set(contract['sdist'])
    assert 'web/static/equipment_computer_use_settings.js' in contract['bound_resources']
    assert 'web/static/equipment_computer_use_settings.js' in contract['sdist']


def test_harness_package_import_closure_has_positive_distribution_selection():
    contract = json.loads((RUNTIME / 'distribution-files.json').read_text())
    modules = {'agents/harness/' + name + '.py' for name in
               ('__init__', 'tasks', 'journal', 'context', 'session', 'integration', 'owner_decision',
                'owner_lifecycle', 'projection')}
    assert 'agents.harness' in contract['packages']
    assert modules <= set(contract['wheel']) and modules <= set(contract['sdist'])
    checks = {'tests/unit/test_agent_harness_' + name + '.py' for name in ('tasks', 'session', 'integration')}
    checks.update({'tests/unit/test_owner_task_lifecycle.py', 'tests/unit/test_owner_task_projection.py',
                   'tests/unit/test_owner_adapter_contract.py', 'tests/integration/native_loop_wire.py',
                   'tests/integration/test_owner_lifecycle_pressure.py'})
    assert checks <= set(contract['sdist']) and not checks.intersection(contract['wheel'])


def test_distribution_delivers_equipment_and_planning_without_opt_in_routes():
    contract = json.loads((RUNTIME / 'distribution-files.json').read_text())
    installed_modules = {
        'Pyautogui_server_for_window/bridge/qm100t_inputs.py',
        'app/equipment_teaching_api.py', 'app/gyroid_unit_cell_50pct.json',
        'app/route_authoring.py', 'app/viewer_shutdown.py',
        'device_bridges/lab_equipment/host.py',
        'device_bridges/windows_pyautogui/program_request.py',
        'device_bridges/windows_pyautogui/qm100t_measurement.py',
    }
    ui = {'web/static/equipment_branch_modules.js', 'web/static/equipment_teaching.js',
          'web/static/experimental_route_planning.js', 'web/templates/equipment_teaching.html'}
    assert installed_modules <= set(contract['wheel'])
    assert ui <= set(contract['bound_resources'])
    assert installed_modules | ui <= set(contract['sdist'])
    assert {'app/disconnected_lab.py', 'experiments/disconnected_lab/observation_handoff.py',
            'tests/unit/test_b601_workcell_replay.py'} <= set(contract['sdist'])
    assert {'app/disconnected_lab.py', 'app/offline_airless_api.py'}.isdisjoint(contract['wheel'])
    assert 'web/static/offline_airless.js' in contract['sdist']
    assert 'web/static/offline_airless.js' not in contract['bound_resources']


def test_source_maintenance_receipts_are_separate_and_validated():
    from copy import deepcopy
    from tools.repository_layout.checks import public_release_records, source_maintenance_records
    identity = {'sha256': 'a' * 64, 'size': 10, 'mode': '100644'}
    changed = {**identity, 'sha256': 'b' * 64, 'size': 11}
    original = {'base_revision': '1' * 40, 'files': {
        'runtime/install/bootstrap_linux.sh': {'previous_identity': None, 'current_identity': identity}}}
    manifest = {'public_release': deepcopy(original), 'source_maintenance': {
        'base_revision': '2' * 40, 'files': {
            'runtime/install/bootstrap_linux.sh': {'previous_identity': identity, 'current_identity': changed}}}}
    assert source_maintenance_records({}) == {}
    assert source_maintenance_records(manifest) == manifest['source_maintenance']['files']
    assert public_release_records(manifest) == original['files']
    assert manifest['public_release'] == original
    manifest['source_maintenance']['base_revision'] = 'unpinned'
    with pytest.raises(ValueError, match='pinned base'):
        source_maintenance_records(manifest)


def test_live_and_workspace_resources_ship_with_their_templates():
    selection = json.loads((RUNTIME / 'distribution-files.json').read_text())
    assert 'utils/artifact_catalog.py' in selection['wheel']
    assert {'app/live_conversation.py', 'app/system_changes.py', 'knowledge/chat_memory.py'} <= set(selection['wheel'])
    for target in ('sdist', 'wheel'):
        assert {'app/chat_evidence.py', 'backends/chat_cards.py', 'knowledge/chat_research.py'} <= set(selection[target])
    resources = set(selection['bound_resources'])
    for template, assets in {
        'planning': ['live_conversation.js', 'live_conversation.css', 'live_frame.js', 'live_frame.css',
                     'artifact_catalog.js', 'artifact_explorer.js', 'artifact_explorer.css'],
        'index': ['operator_interaction.js', 'experiment_devices.js', 'experiment_devices.css'],
        'printer': ['printer.js', 'printer_tabs.css'],
        'runtime_ide': ['operator_interaction.js', 'runtime_workbench.js', 'runtime_workbench.css'],
        'windows_equipment': ['knowledge_source_upload.js', 'knowledge_source_upload.css'],
    }.items():
        page = f'web/templates/{template}.html'
        assert page in resources
        html = (RUNTIME / page).read_text()
        for asset in assets:
            assert f'/static/{asset}' in html
            assert f'web/static/{asset}' in resources, asset
    assert 'web/templates/knowledge_source_upload.html' in resources


def test_distribution_uses_positive_per_file_selection():
    selection = RUNTIME / 'distribution-files.json'
    assert selection.is_file(), 'positive code/resource selection is missing'
    contract = json.loads(selection.read_text())
    assert len(set(contract['packages'])) == len(contract['packages']) == 47
    assert {'device_bridges.printer_fleet', 'device_bridges.printer_fleet.providers'} <= set(contract['packages'])
    assert {'device_bridges/printer_fleet/dispatch.py', 'device_bridges/printer_fleet/management.py',
            'device_bridges/printer_fleet/instances.py', 'experiments/device_assignment.py',
            'experiments/resource_claims.py'} <= set(contract['wheel'])
    assert {'objectives', 'integrations.isaac_lab_robotis_omx',
            'device_bridges.serial_communication',
            'integrations.isaac_lab_robotis_omx.mdp',
            'integrations.isaac_lab_robotis_omx.robomimic'} <= set(contract['packages'])
    assert {p for p in contract['wheel'] if p.startswith('memory/')} == {
        'memory/__init__.py', 'memory/experiment_db.py', 'memory/failure_memory.py',
        'memory/retrieval.py', 'memory/schemas.py'}
    assert not any(p.startswith('models/') for p in contract['bound_resources'])
    assert set(contract['wheel']) | set(contract['bound_resources']) <= set(contract['sdist'])
    for role in ('wheel', 'bound_resources', 'sdist'):
        assert len(contract[role]) == len(set(contract[role]))
        assert all(not any(c in p for c in ('*', '\\', ':')) and '..' not in Path(p).parts
                   and not p.startswith('/') for p in contract[role])
        assert not any(p.split('/')[0] in {'runs', 'artifacts', 'outputs', 'output', 'user_files',
                                          'workspace', 'logs', 'test-results'} for p in contract[role])


def test_runtime_move_targets_match_exact_phase_identities():
    outer = RUNTIME.parent
    manifest = json.loads((outer / 'system/maintenance/repository_layout_manifest.json').read_text())
    phase = manifest['runtime_phase']
    assert 'files' in phase, 'runtime final identity accounting is missing'
    assert set(phase['files']) == set(phase['moves'])
    # Later phases are explicit overlays, never refreshed earlier proof hashes.
    subsequent = {**manifest.get('task10_phase', {}).get('files', {}),
                  **manifest.get('task11_phase', {}).get('files', {}),
                  **manifest.get('task11_phase', {}).get('current_source_identities', {})}
    from tools.repository_layout.checks import latest_main_records
    integration = latest_main_records(manifest)
    retired = {row['previous_destination']: row for row in integration.values() if row['status'] == 'D'}
    subsequent.update({row['destination']: row['current_identity']
                       for row in integration.values() if row['destination']})
    subsequent.update(manifest.get('latest_main_integration', {}).get('supporting_files', {}))
    from tools.repository_layout.checks import ax4lab_naming_records
    subsequent.update({path: row['current_identity']
                       for path, row in ax4lab_naming_records(manifest).items()})
    from tools.repository_layout.checks import public_release_records, source_maintenance_records
    release = {**public_release_records(manifest), **source_maintenance_records(manifest)}
    omitted = {path for path, row in release.items() if row['current_identity'] is None}
    for path in omitted:
        assert not os.path.lexists(outer / path), path
    subsequent.update({path: row['current_identity'] for path, row in release.items()
                       if row['current_identity'] is not None})
    for source, record in phase['files'].items():
        if phase['moves'][source] in omitted:
            continue
        if phase['moves'][source] in retired:
            retirement = retired[phase['moves'][source]]
            assert retirement['old_path'] == source
            assert retirement['previous_identity'] == {k: record[k] for k in ('sha256', 'size', 'mode')}
            assert not os.path.lexists(outer / retirement['previous_destination'])
            continue
        record = subsequent.get(phase['moves'][source], record)
        path = outer / phase['moves'][source]
        assert path.is_file() and not path.is_symlink(), source
        data = path.read_bytes()
        assert len(data) == record['size'], source
        assert hashlib.sha256(data).hexdigest() == record['sha256'], source
        assert ('100755' if path.stat().st_mode & 0o111 else '100644') == record['mode'], source
    for source, record in phase['post_move_additions'].items():
        if source in omitted:
            continue
        record = subsequent.get(source, record)
        assert hashlib.sha256((outer / source).read_bytes()).hexdigest() == record['sha256'], source
    for source, record in manifest.get('task10_phase', {}).get('additions', {}).items():
        if source in omitted:
            continue
        record = subsequent.get(source, record)
        assert hashlib.sha256((outer / source).read_bytes()).hexdigest() == record['sha256'], source
    for source, record in {**manifest.get('task11_phase', {}).get('files', {}),
                           **manifest.get('task11_phase', {}).get('current_source_identities', {})}.items():
        if source in omitted:
            continue
        record = subsequent.get(source, record)
        path = outer / source
        assert path.is_file() and not path.is_symlink(), source
        data = path.read_bytes()
        assert len(data) == record['size'], source
        assert hashlib.sha256(data).hexdigest() == record['sha256'], source
        assert ('100755' if path.stat().st_mode & 0o111 else '100644') == record['mode'], source
    assert len(phase['generated_deferrals']) == 39
    for source, record in phase['generated_deferrals'].items():
        assert record['current_location'] == source and record['handoff'] == 'Task 10'
        path = outer / source
        original = manifest['entries'][source]
        retirement = manifest.get('generated_output_rebuilds', {}).get(source, {}).get('source_retirement')
        if retirement is not None:
            assert retirement['status'] == 'removed_from_source'
            assert retirement['baseline_identity'] == {key: original[key] for key in ('mode', 'git_blob', 'sha256', 'size')}
            assert len(retirement['rebuild_receipt_sha256']) == 64
            assert not os.path.lexists(path), source
            assert not os.path.lexists(outer / original['destination']), source
            continue
        # Generated links may deliberately be dangling; certify link bytes,
        # never follow them into old build/install or external locations.
        if original['mode'] == '120000':
            assert path.is_symlink(), source
            data = os.readlink(path).encode()
        else:
            assert path.is_file() and not path.is_symlink(), source
            data = path.read_bytes()
            assert ('100755' if path.stat().st_mode & 0o111 else '100644') == original['mode'], source
        assert hashlib.sha256(data).hexdigest() == original['sha256'], source


@pytest.mark.skipif(os.environ.get('ATR_DISTRIBUTION_BUILD') != '1',
                    reason='explicit bounded archive build gate')
def test_built_archives_match_positive_manifest_and_reject_injected_files(tmp_path):
    contract = json.loads((RUNTIME / 'distribution-files.json').read_text())
    project = tmp_path / 'project'
    project.mkdir()
    for name in contract['sdist']:
        target = project / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(RUNTIME / name, target)
    for name in ('memory/private_payload.py', 'memory/nested/__init__.py',
                 'configs/local-secret.yaml', 'web/static/operator-token.json',
                 'runs-public-looking/secret.txt', 'app/novel_payload.py'):
        target = project / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('PRIVATE_SENTINEL_NOT_FOR_DISTRIBUTION')
    result = subprocess.run([sys.executable, '-m', 'build', '--no-isolation'],
                            cwd=project, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    wheel = next((project / 'dist').glob('*.whl'))
    sdist = next((project / 'dist').glob('*.tar.gz'))
    expected = {name: name for name in contract['wheel']}
    expected.update({'_autonomous_researcher_resources/' + name: name for name in contract['bound_resources']})
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        assert len(names) == len(set(names))
        assert all(stat.S_IFMT(info.external_attr >> 16) in {0, stat.S_IFREG}
                   for info in archive.infolist())
        metadata = {'ax4lab-0.1.0.dist-info/' + name for name in
                    ('METADATA', 'WHEEL', 'top_level.txt', 'RECORD', 'licenses/LICENSE')}
        assert set(names) == set(expected) | metadata
        for name, source in expected.items():
            assert archive.read(name) == (RUNTIME / source).read_bytes(), name
            mode = archive.getinfo(name).external_attr >> 16
            assert mode & 0o777 == (RUNTIME / source).stat().st_mode & 0o777, name
            assert not mode & 0o170000 == 0o120000
        extracted = tmp_path / 'installed-wheel'
        archive.extractall(extracted)
    # Materialize only the wheel's own explicitly bound resources as the
    # installed runtime expects, without borrowing anything from the checkout.
    shutil.copytree(extracted / '_autonomous_researcher_resources', extracted, dirs_exist_ok=True)
    # -I removes cwd/PYTHONPATH: these must really import from the wheel, never
    # the source checkout or an editable-install fallback. Dependencies remain
    # the existing interpreter's public site-packages.
    check = subprocess.run([sys.executable, '-I', '-c', '''
import importlib, pathlib, sys
root = pathlib.Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
for name in ('Pyautogui_server_for_window.bridge.computer_use_contract',
             'Pyautogui_server_for_window.bridge.computer_use_runtime',
             'Pyautogui_server_for_window.bridge.qm100t_inputs',
             'app.bootstrap', 'app.equipment_teaching_api', 'app.route_authoring',
             'app.live_conversation', 'app.system_changes', 'knowledge.chat_memory',
             'app.experiment_recipes', 'graphs.recipe_bindings', 'agents.analysis.compression_rehearsal',
             'agents.harness.integration', 'agents.harness.tasks', 'agents.harness.session',
             'agents.harness.owner_lifecycle', 'agents.harness.projection',
             'app.research_branch_readiness', 'app.scientific_preflight', 'app.viewer_shutdown',
             'device_bridges.lab_equipment.host', 'device_bridges.windows_pyautogui.program_request',
             'utils.equipment_computer_use_settings', 'agents.equipment.computer_use',
             'device_bridges.serial_communication.host'):
    module = importlib.import_module(name)
    assert pathlib.Path(module.__file__).resolve().is_relative_to(root), module.__file__
assert importlib.util.find_spec('app.disconnected_lab') is None
assert importlib.util.find_spec('app.offline_airless_api') is None
from app.experiment_recipes import example, installation, rehearse
result = rehearse(example("transfer"), installation())
assert result["status"] == "rehearsed" and result["measurement"]["value"] == 200.0
assert (root / "web/static/experiment_recipes.js").is_file()
from utils.equipment_computer_use_settings import normalize_settings
assert normalize_settings(None)['execution_mode'] == 'skill_flow'
from device_bridges.serial_communication.catalog import ModuleCatalog
catalog = ModuleCatalog()
assert {m['id'] for m in catalog.list()} == {'cas_mwii_plus', 'qm_indicator'}
assert catalog.protocol('cas_mwii_plus').request() == b'P'
assert catalog.protocol('qm_indicator').request() is None
for m in catalog.list():
    assert catalog.icon(m['id']).is_file()
''', str(extracted)], cwd=tmp_path, capture_output=True, text=True)
    assert check.returncode == 0, check.stdout + check.stderr
    with tarfile.open(sdist) as archive:
        members = [m for m in archive.getmembers() if not m.isdir()]
        names = [m.name.split('/', 1)[1] for m in members]
        assert len(names) == len(set(names))
        assert all(m.isfile() and not m.name.startswith('/') and '..' not in Path(m.name).parts
                   and '\\' not in m.name and ':' not in m.name for m in members)
        metadata = {'PKG-INFO', 'setup.cfg'} | {'ax4lab.egg-info/' + name for name in
                    ('PKG-INFO', 'SOURCES.txt', 'dependency_links.txt', 'requires.txt', 'top_level.txt')}
        assert set(names) == set(contract['sdist']) | metadata
        for member, name in zip(members, names):
            if name in contract['sdist']:
                assert archive.extractfile(member).read() == (RUNTIME / name).read_bytes(), name
                assert member.mode == (RUNTIME / name).stat().st_mode & 0o777, name


def test_executable_project_is_contained_under_runtime():
    # This test is intentionally RED in the pre-move disposable checkout.
    here = Path(__file__).resolve()
    root = here.parents[3] if here.parents[2].name == 'runtime' else here.parents[2]
    assert sorted(p.name for p in root.iterdir() if p.is_file() and not p.name.startswith('.')) == ['README.md']
    assert (root / 'runtime/pyproject.toml').is_file()
    assert (root / 'runtime/LICENSE').is_file()
    assert (root / 'runtime/README.md').is_file()
    assert not (root / 'runtime/__init__.py').exists()
