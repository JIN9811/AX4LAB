"""The legacy Windows worker entry point must not become a second worker."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys


RUNTIME_ROOT = Path(__file__).resolve().parents[2]
WORKER_NAME = "windows_pyautogui_bridge_server.py"
CANONICAL = RUNTIME_ROOT / "Pyautogui_server_for_window" / "bridge" / WORKER_NAME
LEGACY = RUNTIME_ROOT / "install" / WORKER_NAME


def _python(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("WINDOWS_PYAUTOGUI_", "ATR_WINDOWS_BRIDGE_"))
    }
    env["WINDOWS_PYAUTOGUI_BRIDGE_ARTIFACT_ROOT"] = str(tmp_path / "artifacts")
    return subprocess.run([sys.executable, "-I", "-B", *args], cwd=tmp_path,
                          env=env, capture_output=True, text=True, timeout=10)


def test_legacy_import_shares_current_worker_without_starting_it(tmp_path: Path) -> None:
    script = """
import sys

def reject_external_effect(event, args):
    if event in {'socket.bind', 'socket.connect', 'subprocess.Popen', 'os.mkdir'} or (
        event == 'import' and args[0].split('.', 1)[0] in {'pyautogui', 'pynput'}
    ):
        raise SystemExit(f'Worker import attempted an external effect: {event}')

sys.addaudithook(reject_external_effect)
sys.path.insert(0, sys.argv[1])
from install import windows_pyautogui_bridge_server as legacy
from Pyautogui_server_for_window.bridge import windows_pyautogui_bridge_server as canonical

assert legacy is canonical, 'legacy import created a second worker module'
assert 'qm100t_trial_input' in legacy.ALLOWED_SEQUENCE_ACTIONS
assert legacy._capability_catalog()['computer_use_v1'] is True
assert legacy._bridge_package_root().name == 'Pyautogui_server_for_window'
assert legacy._COMPUTER_USE_CONTROLLER is None
"""
    result = _python(tmp_path, "-c", script, str(RUNTIME_ROOT))
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "artifacts").exists()


def test_legacy_cli_help_matches_canonical_worker_from_another_directory(tmp_path: Path) -> None:
    canonical = _python(tmp_path, str(CANONICAL), "--help")
    legacy = _python(tmp_path, str(LEGACY), "--help")

    assert canonical.returncode == 0, canonical.stderr
    assert legacy.returncode == 0, legacy.stderr
    assert legacy.stdout == canonical.stdout
    assert "--token-file" in legacy.stdout
    assert not (tmp_path / "artifacts").exists()


def test_legacy_file_loader_exposes_canonical_worker_members(tmp_path: Path) -> None:
    script = """
from importlib.util import module_from_spec, spec_from_file_location
import sys

spec = spec_from_file_location('legacy_worker_probe', sys.argv[1])
module = module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

canonical = sys.modules['Pyautogui_server_for_window.bridge.windows_pyautogui_bridge_server']
assert sys.modules[spec.name] is canonical
assert module.Handler is canonical.Handler
assert module._capability_catalog()['computer_use_v1'] is True
"""
    result = _python(tmp_path, "-c", script, str(LEGACY))
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "artifacts").exists()


def test_detached_legacy_entry_point_explains_missing_package(tmp_path: Path) -> None:
    detached = tmp_path / WORKER_NAME
    shutil.copyfile(LEGACY, detached)

    result = _python(tmp_path, str(detached), "--help")

    assert result.returncode != 0
    assert "requires the Pyautogui_server_for_window package" in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "artifacts").exists()
