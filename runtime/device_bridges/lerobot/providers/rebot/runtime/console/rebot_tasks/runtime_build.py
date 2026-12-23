"""Content identity shared with the native CMake build; never uses file mtimes."""
import hashlib
from pathlib import Path


def source_build_id(root):
    root = Path(root)
    files = [root / 'CMakeLists.txt']
    files += list((root / 'src').rglob('*.cpp')) + list((root / 'include').rglob('*.hpp'))
    content = ''.join(f'{path.relative_to(root).as_posix()}:{hashlib.sha256(path.read_bytes()).hexdigest()}\n'
                      for path in sorted(files, key=lambda p: p.relative_to(root).as_posix()))
    return hashlib.sha256(content.encode()).hexdigest()


def expected_build_id():
    for root in (Path(__file__).resolve().parents[2] / 'src/rebot_bt_console',
                 Path('/workspace/src/rebot_bt_console'), Path('/opt/rebot-bt/src/rebot_bt_console')):
        if (root / 'CMakeLists.txt').is_file():
            return source_build_id(root)
    return None


def build_error(info, expected):
    actual = info.get('runtime_build_id')
    if not isinstance(actual, str) or len(actual) != 64:
        return 'MTC runtime is outdated: build identity is missing. Rebuild and apply the task runtime.'
    if expected is not None and actual != expected:
        return f'MTC runtime/source build mismatch ({actual[:12]} / {expected[:12]}). Rebuild and apply the task runtime.'
    return ''
