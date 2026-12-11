"""Owned host process for the shared editor; does not control robot hardware."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / '.runtime/target-gateway'
PID = STATE / 'pid'
PROC = Path('/proc')
SESSION_URL = 'http://127.0.0.1:8790/api/session'
START_TIMEOUT = 8.
STOP_TIMEOUT = 5.


@contextmanager
def lifecycle_lock():
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / 'lifecycle.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def process_identity(pid):
    try:
        if pid <= 1: return None
        directory = PROC / str(pid)
        argv = directory.joinpath('cmdline').read_bytes().split(b'\0')
        if argv[1:3] != [b'-m', b'rebot_tasks.target_gateway']:
            return None
        if directory.joinpath('cwd').resolve() != (ROOT / 'console').resolve(): return None
        fields = directory.joinpath('stat').read_text().rsplit(')', 1)[1].split()
        if fields[0] == 'Z': return None
        return {'pid': pid, 'start_time': fields[19], 'workspace': str(ROOT.resolve())}
    except (OSError, ValueError, IndexError):
        return None


def owned_pid():
    try:
        saved = json.loads(PID.read_text())
        # Adopt the previous integer format only after exact module/cwd checks.
        pid = saved if type(saved) is int else saved['pid']
        actual = process_identity(pid)
        if actual and (type(saved) is int or saved == actual): return pid
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def ready():
    try:
        with urlopen(SESSION_URL, timeout=.5) as response:
            value = json.load(response)
            return response.status == 200 and isinstance(value, dict) and isinstance(value.get('token'), str) and bool(value['token'])
    except (OSError, ValueError, AttributeError):
        return False


def wait_ready(pid):
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        if owned_pid() != pid: break
        if ready() and owned_pid() == pid: return
        time.sleep(.1)
    raise RuntimeError('Task gateway failed readiness; inspect ' + str(STATE / 'gateway.log'))


def start():
    with lifecycle_lock():
        pid = owned_pid()
        if pid:
            PID.write_text(json.dumps(process_identity(pid)))
            wait_ready(pid)
            return False
        # Another workspace/session may already provide the shared target router.
        if ready(): return False
        PID.unlink(missing_ok=True)
        with (STATE / 'gateway.log').open('a') as log:
            process = subprocess.Popen([sys.executable, '-m', 'rebot_tasks.target_gateway'],
                cwd=ROOT / 'console', env=os.environ | {'PYTHONPATH': str(ROOT / 'console')},
                stdout=log, stderr=log, start_new_session=True)
        try:
            identity = process_identity(process.pid)
            deadline = time.monotonic() + START_TIMEOUT
            while not identity and process.poll() is None and time.monotonic() < deadline:
                time.sleep(.01)
                identity = process_identity(process.pid)
            if not identity: raise RuntimeError('Task gateway exited before startup.')
            PID.write_text(json.dumps(identity))
            wait_ready(process.pid)
            return True
        except BaseException:
            # This Popen handle, unlike a stale PID, identifies our own child.
            if process.poll() is None:
                process.terminate()
                try: process.wait(timeout=STOP_TIMEOUT)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=STOP_TIMEOUT)
            else: process.wait()
            PID.unlink(missing_ok=True)
            raise


def stop():
    with lifecycle_lock():
        pid = owned_pid()
        if pid:
            # pidfd prevents the PID being reassigned between validation and signal.
            try:
                descriptor = os.pidfd_open(pid)
            except ProcessLookupError:
                descriptor = None
            if descriptor is not None:
                try:
                    if owned_pid() == pid: signal.pidfd_send_signal(descriptor, signal.SIGTERM)
                finally:
                    os.close(descriptor)
            deadline = time.monotonic() + STOP_TIMEOUT
            while owned_pid() == pid and time.monotonic() < deadline: time.sleep(.05)
            if owned_pid() == pid: raise RuntimeError('Previous task gateway did not exit')
            # If started in this interpreter, reap it without waiting on other PIDs.
            try: os.waitpid(pid, os.WNOHANG)
            except ChildProcessError: pass
        PID.unlink(missing_ok=True)
        return pid is not None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['start', 'stop', 'restart', 'status'])
    args = parser.parse_args()
    if args.command in ('stop', 'restart'): stop()
    if args.command in ('start', 'restart'): start()
    print('http://127.0.0.1:8790/' if ready() else 'Task gateway stopped or unavailable')


if __name__ == '__main__': main()
