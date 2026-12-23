"""Open the AX4LAB MTC editor in the desktop browser for containerized RViz."""

import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from types import SimpleNamespace
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'console'))
from rebot_tasks import cli, gateway_control

MTC_EDITOR_URL = 'http://127.0.0.1:7861/manipulation/tasks/'
STANDALONE_EDITOR_URL = 'http://127.0.0.1:8787/'
START_TIMEOUT = 5.


def editor_ready():
    # Editing is available independently of motor torque / execution readiness.
    try:
        request = Request('http://127.0.0.1:8787/api/status', headers={'X-AX4LAB-Target': 'physical'})
        with urlopen(request, timeout=1.) as response:
            return response.status == 200 and json.load(response).get('backend', {}).get('connected') is True
    except (OSError, ValueError, AttributeError):
        return False


def ensure_gateway_running():
    return gateway_control.start()


def gateway_running():
    return gateway_control.ready()


def stop_gateway():
    return gateway_control.stop()


def ensure_editor_running(*, planning=False):
    started_gateway = ensure_gateway_running()
    # The existing console lifecycle replaces only stopped containers with the
    # current image, validates workspace ownership, and waits for its backend.
    try:
        result=cli.lifecycle(SimpleNamespace(command='start', mode='planning', ros_domain=73,
            external_planning=True, preserve_existing=True, require_planning=planning,
            manage_gateway=False))
        return dict(result,gateway_started=bool(started_gateway))
    except BaseException:
        if started_gateway: stop_gateway()
        raise


def stop_editor():
    # SIGTERM reaches the existing run cancellation/shutdown before Docker exits.
    return cli.lifecycle(SimpleNamespace(command='stop', planning_only=True))


def editor_url():
    # The managed workspace and the physical execution API have separate origins.
    try:
        with urlopen(MTC_EDITOR_URL, timeout=2.) as response:
            if response.status == 200 and b'__REBOT_CONSOLE__' in response.read(4096):
                return MTC_EDITOR_URL
    except OSError:
        pass
    return STANDALONE_EDITOR_URL


def open_editor():
    ensure_editor_running()
    subprocess.Popen(['xdg-open', editor_url()])


def unit_name():
    workspace_id = hashlib.sha256(os.fsencode(ROOT)).hexdigest()[:12]
    return f'rebot-rviz-mtc-browser-{workspace_id}'


def start():
    unit = unit_name()
    status = subprocess.run(['systemctl', '--user', 'is-active', '--quiet', unit], timeout=5)
    started = status.returncode != 0
    endpoint = ROOT / '.runtime/mtc-browser.sock'
    if started:
        endpoint.unlink(missing_ok=True)
        subprocess.run([
            'systemd-run', '--user', '--quiet', '--collect', f'--unit={unit}',
            '--property=Type=exec', '--property=Restart=on-failure',
            sys.executable, str(Path(__file__).resolve()),
        ], check=True, timeout=5)
    deadline = time.monotonic() + START_TIMEOUT
    try:
        while time.monotonic() < deadline:
            if endpoint.is_socket():
                status = subprocess.run(['systemctl', '--user', 'is-active', '--quiet', unit], timeout=5)
                if status.returncode == 0: return started
            time.sleep(.05)
        raise RuntimeError('MTC browser socket did not become ready.')
    except BaseException:
        if started: stop()
        raise


def stop():
    result = subprocess.run(['systemctl', '--user', 'stop', unit_name()],
                            capture_output=True, text=True, timeout=10)
    if result.returncode and 'not loaded' not in result.stderr:
        raise RuntimeError('Cannot stop MTC browser: ' + result.stderr.strip())
    (ROOT / '.runtime/mtc-browser.sock').unlink(missing_ok=True)


def serve():
    runtime = ROOT / '.runtime'
    runtime.mkdir(exist_ok=True)
    os.chdir(runtime)  # Keep the bound Unix socket address short on the host.
    endpoint = Path('mtc-browser.sock')
    endpoint.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(endpoint))
        endpoint.chmod(0o600)
        server.listen()
        while True:
            request, _ = server.accept()
            request.close()
            # A connection is the request. RViz cannot pass a URL or a command.
            try:
                open_editor()
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                print(f'Cannot open MTC editor: {error}', file=sys.stderr, flush=True)


if __name__ == '__main__':
    serve()
