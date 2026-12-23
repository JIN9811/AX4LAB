"""Own the console's BT runtime independently of the HTTP and MoveIt servers."""
import signal
import subprocess
import threading


class BtProcess:
    def __init__(self, config):
        self.command = [
            '/opt/rebot-bt/install/rebot_bt_console/lib/rebot_bt_console/bt_console',
            '--ros-args', '--params-file', str(config),
        ]
        self.lock = threading.Lock()
        self.process = None
        self.closed = False

    def restart(self):
        with self.lock:
            if self.closed:
                raise RuntimeError('Task console is shutting down.')
            self._stop()
            self.process = subprocess.Popen(self.command)

    def _stop(self):
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
            try:
                self.process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process = None

    def running(self):
        with self.lock:
            return self.process is not None and self.process.poll() is None

    def close(self):
        with self.lock:
            self.closed = True
            self._stop()
