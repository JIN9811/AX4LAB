"""Version adapters for AX4LAB commands; never opens hardware on import."""
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
import sys


def modern_runtime():
    try:
        installed = version('lerobot')
    except PackageNotFoundError:
        # The web process can configure an external LeRobot interpreter.
        return False
    return tuple(int(part) for part in installed.split('.')[:2]) >= (0, 7)


def script_module(workflow):
    if modern_runtime():
        return import_module(f'lerobot.scripts.lerobot_{workflow}')
    try:
        return import_module(f'lerobot.{workflow}')
    except ModuleNotFoundError as exc:
        if exc.name != f'lerobot.{workflow}':
            raise
        return import_module(f'lerobot.scripts.lerobot_{workflow}')


_VALUE_FLAGS = {
    '--rtc.enabled', '--inference.type', '--strategy.type', '--return_to_initial_position',
    '--action_queue_size_to_get_new_actions', '--dataset.fps', '--fps',
}


def _normalized_options(argv):
    """Handle both forms supported by the launcher without splitting paths."""
    i = 0
    while i < len(argv):
        option = argv[i]
        i += 1
        if option in _VALUE_FLAGS and i < len(argv) and not argv[i].startswith('--'):
            option += '=' + argv[i]
            i += 1
        yield option


def rtc_requested(argv):
    selected = None
    legacy = False
    for item in _normalized_options(argv):
        key, _, value = item.partition('=')
        if key == '--inference.type':
            selected = value.strip().lower() == 'rtc'
        elif key == '--rtc.enabled':
            legacy = value.strip().lower() in {'1', 'true', 'yes', 'on'}
    return legacy if selected is None else selected


def rollout_arguments(argv):
    """Translate legacy recording/RTC arguments without changing motion settings."""
    result = []
    argv = list(_normalized_options(argv))
    rtc = rtc_requested(argv)
    explicit_fps = any(arg.startswith('--fps=') for arg in argv)
    episodic = any(arg.startswith('--dataset.') for arg in argv)
    for arg in argv:
        key, sep, value = arg.partition('=')
        if key == '--rtc.enabled':
            continue
        if key.startswith('--rtc.'):
            key = key.replace('--rtc.', '--inference.rtc.', 1)
        elif key == '--action_queue_size_to_get_new_actions':
            key = '--inference.queue_threshold'
        result.append(key + sep + value)
        if key == '--dataset.fps' and value and not explicit_fps:
            result.append('--fps=' + value)
    if not any(arg.startswith('--strategy.type=') for arg in result):
        result.append('--strategy.type=' + ('episodic' if episodic else 'base'))
    if not any(arg.startswith('--inference.type=') for arg in result):
        result.append('--inference.type=' + ('rtc' if rtc else 'sync'))
    # Legacy rollout did not introduce an extra automatic return motion.
    if not any(arg.startswith('--return_to_initial_position=') for arg in result):
        result.append('--return_to_initial_position=false')
    return result


def modern_rollout_main():
    sys.argv[1:] = rollout_arguments(sys.argv[1:])
    return script_module('rollout').main()
