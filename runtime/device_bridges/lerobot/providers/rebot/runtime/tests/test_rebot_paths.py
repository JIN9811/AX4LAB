"""Relocation keeps source and live state independent."""
import importlib.util
import sys
from pathlib import Path


def test_explicit_paths_survive_checkout_relocation(tmp_path):
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location('rebot_paths', root / 'rebot_paths.py')
    assert spec is not None and (root / 'rebot_paths.py').is_file()
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    moved = tmp_path / 'checkout/runtime'
    state = tmp_path / 'existing-owner'
    paths = module.resolve_paths(moved, {'REBOT_STATE_ROOT': str(state), 'REBOT_WORK_ROOT': str(tmp_path / 'dependencies'), 'AX4LAB_REBOT_PROFILE': str(tmp_path / 'absent.json')})
    assert paths.runtime_root == moved
    assert paths.state_root == state
    assert paths.workcell_root == moved.parent / 'workcell'
    assert paths.model_sources_root == moved.parent / 'model_sources'
    assert not state.exists()
