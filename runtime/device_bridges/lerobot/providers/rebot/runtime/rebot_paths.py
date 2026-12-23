"""Resolve repository, artifact and local state paths without starting services."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class RuntimePaths:
    runtime_root: Path
    state_root: Path
    work_root: Path
    workcell_root: Path
    workcell_state_root: Path
    model_sources_root: Path
    artifact_root: Path
    lerobot_root: Path
    curobo_python: Path | None = None


def resolve_paths(root: Path | None = None, environ: Mapping[str, str] | None = None) -> RuntimePaths:
    env = os.environ if environ is None else environ
    profile_path = Path(env.get('AX4LAB_REBOT_PROFILE', str(Path.home() / '.config/ax4lab/rebot.json'))).expanduser()
    try:
        profile = json.loads(profile_path.read_text()).get('paths', {})
    except FileNotFoundError:
        profile = {}
    if not isinstance(profile, dict):
        raise ValueError('Rebot profile paths must be an object')

    def path(key: str, default: Path, *aliases: str) -> Path:
        value = next((env[name] for name in (key, *aliases) if env.get(name)), profile.get(key, str(default)))
        return Path(value).expanduser().resolve()

    runtime = Path(root).expanduser().resolve() if root is not None else path('REBOT_RUNTIME_ROOT', Path(__file__).parent)
    local = Path(env.get('XDG_STATE_HOME', str(Path.home() / '.local/state'))) / 'ax4lab/rebot'
    work = path('REBOT_WORK_ROOT', local)
    state = path('REBOT_STATE_ROOT', work / 'rs-observer')
    return RuntimePaths(
        runtime, state, work,
        path('AX4LAB_WORKCELL', runtime.parent / 'workcell', 'AX4LAB_SCENE_ASSETS'),
        path('REBOT_WORKCELL_STATE_ROOT', state.parent / 'workcell'),
        path('REBOT_MODEL_SOURCES_ROOT', runtime.parent / 'model_sources'),
        path('REBOT_ARTIFACT_ROOT', Path.home() / '.local/share/ax4lab/rebot/artifacts'),
        path('REBOT_LEROBOT_ROOT', Path.home() / '.local/share/ax4lab/rebot/upstream/lerobot'),
        # Preserve the venv interpreter path, including its final symlink.
        Path(env.get('REBOT_CUROBO_PYTHON') or profile.get('REBOT_CUROBO_PYTHON')
             or runtime / '.runtime/curobo-v2/bin/python').expanduser(),
    )
