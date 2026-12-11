"""Version adapters for AX4LAB commands; never opens hardware on import."""
from importlib import import_module
from importlib.metadata import version
import sys


def modern_runtime():
    return tuple(int(part) for part in version('lerobot').split('.')[:2]) >= (0, 7)


def script_module(workflow):
    if modern_runtime():
        return import_module(f'lerobot.scripts.lerobot_{workflow}')
    try:
        return import_module(f'lerobot.{workflow}')
    except ModuleNotFoundError as exc:
        if exc.name != f'lerobot.{workflow}':
            raise
        return import_module(f'lerobot.scripts.lerobot_{workflow}')


def rollout_arguments(argv):
    """Translate legacy recording/RTC arguments without changing motion settings."""
    result = []
    rtc = any(arg == '--rtc.enabled=true' for arg in argv)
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
        if key == '--dataset.fps' and value:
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
