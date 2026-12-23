"""Dispatch AX4LAB's local RS commands without requiring the GUI server."""
import argparse
import json
import os
from pathlib import Path
import sys

from .provider import RebotProvider
from .runtime.rebot_paths import resolve_paths


def can_command(args):
    provider = RebotProvider()
    if args.action == 'register':
        result = provider.can_save({'left': args.left, 'right': args.right})
    elif args.action == 'on':
        result = provider.can_on()
    else:
        result = provider.can_status()
    print(json.dumps(result, indent=2))
    if not result['provisioned']:
        print('One-time administrator setup from the AX4LAB checkout: '
              'sudo bash runtime/install/install_rebot_can.sh --install '
              '--user LOGIN --left LEFT_SERIAL --right RIGHT_SERIAL', file=sys.stderr)
    return 1 if args.action == 'on' and not result['ready'] else 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(prog='ax4lab rebot')
    try:
        manifest = Path(__file__).parent / 'setup/cli_manifest.json'
        commands = json.loads(manifest.read_text())['commands']
        name = argv[0] if argv else ''
        command = name if name.startswith('rebot-') else 'rebot-' + name
        if command in commands:
            root = resolve_paths().runtime_root
            script = (root / commands[command]).resolve()
            if not script.is_relative_to(root) or not script.is_file():
                raise ValueError(f'{command} unavailable in active runtime: {root}')
            # Use the same host Python as the service lifecycle. Preserve caller-relative
            # file arguments, the original argv and the command's exit/signal behavior.
            python = '/usr/bin/python3' if Path('/usr/bin/python3').is_file() else sys.executable
            os.execve(python, [python, str(script), *argv[1:]], {**os.environ, 'PYTHONPATH': str(root)})

        tools = parser.add_subparsers(required=True)
        for key in commands:
            tools.add_parser(key.removeprefix('rebot-'), help=f'Forward arguments to {key}')
        can = tools.add_parser('can').add_subparsers(dest='action', required=True)
        can.add_parser('status')
        can.add_parser('on')
        register = can.add_parser('register', allow_abbrev=False)
        register.add_argument('--left', required=True)
        register.add_argument('--right', required=True)
        return can_command(parser.parse_args(argv))
    except (OSError, RuntimeError, ValueError) as exc:
        print(f'ax4lab rebot: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
