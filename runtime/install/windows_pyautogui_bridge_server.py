"""Compatibility entry point for the bundled Windows PyAutoGUI worker."""

from importlib import import_module
from pathlib import Path
import sys


def _load_worker():
    runtime_root = Path(__file__).resolve().parents[1]
    package = "Pyautogui_server_for_window"
    script = "windows_pyautogui_bridge_server"
    if not (runtime_root / package / "bridge" / f"{script}.py").is_file():
        raise ImportError(f"{script}.py requires the {package} package beside install/.")
    # Direct script execution puts install/ on sys.path, not its sibling package.
    sys.path.insert(0, str(runtime_root))
    try:
        return import_module(f"{package}.bridge.{script}")
    finally:
        sys.path.pop(0)


if __name__ == "__main__":
    try:
        _worker = _load_worker()
    except ImportError as exc:
        raise SystemExit(str(exc)) from None
    _worker.main()
else:
    # Re-export the module object, not a copy of its functions and mutable state.
    _worker = _load_worker()
    sys.modules[__name__] = _worker

    def __getattr__(name):
        # Explicit file loaders may retain the pre-alias module object.
        return getattr(_worker, name)
