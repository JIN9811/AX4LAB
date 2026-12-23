"""Shared source/state locations for the existing workcell owner."""
from pathlib import Path
import sys

SOURCE_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(SOURCE_ROOT.parent / 'runtime'))
from rebot_paths import resolve_paths

PATHS = resolve_paths()
STATE_ROOT = PATHS.workcell_state_root
RUNTIME_ROOT = PATHS.runtime_root
MODEL_ROOT = PATHS.model_sources_root
WORK_ROOT = PATHS.work_root
