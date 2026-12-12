"""Pre-warmed USB wrist cameras with independent worker connections."""
import json
from pathlib import Path
import socket
import subprocess
import time
import uuid

from grasp_model_pool import ModelError, Worker

SCRIPT = Path(__file__).resolve().with_name('grasp_capture.py')


class WristCamera:
    def __init__(self, python, side, log):
        self.side = side
        self.health = log.parent / f'.d405-{side}-{uuid.uuid4().hex}.json'
        self.worker = Worker([str(python), '-u', str(SCRIPT), '--health-file', str(self.health), '--warm', side], log)
        self.start_deadline = time.monotonic()+12
        self.ready = False
        self.closed = False
        self.error = ''

    def status(self, now):
        try:
            stamp = float(json.loads(self.health.read_text())['timestamp'])
        except (OSError, ValueError, KeyError, TypeError):
            stamp = None
        if not self.closed and self.worker.process.poll() is None:
            if stamp is not None and 0 <= now-stamp < 2:
                return 'streaming', stamp, ''
            if stamp is None and time.monotonic() < self.start_deadline:
                return 'connecting', None, ''
        return 'error', stamp, self.error or 'D405 frame stream unavailable'

    def wait_ready(self, canceled):
        if self.closed:
            raise RuntimeError(f'D405 {self.side} capture session closed')
        if not self.ready:
            try:
                # Planning can take longer than camera startup. Read a reply
                # already queued while planning before treating it as late.
                deadline = max(self.start_deadline, time.monotonic()+.25)
                self.worker.reply(deadline,canceled)
            except InterruptedError:
                self.close()
                raise
            except Exception as exc:
                self.error = f'D405 {self.side} startup failed: {exc}'
                self.close()
                raise RuntimeError(self.error) from exc
            self.ready = True

    def capture(self, args, timeout, canceled):
        self.wait_ready(canceled)
        if canceled():
            raise InterruptedError('Wrist capture canceled')
        try:
            self.worker.socket.sendall((json.dumps({'script':SCRIPT.name,'argv':list(map(str,args))})+'\n').encode())
            self.worker.reply(time.monotonic()+timeout,canceled)
        except ModelError as exc:
            self.error = str(exc)
            raise  # The response was consumed; another observation can retry.
        except InterruptedError:
            self.close()  # A late reply must never be used by the next observation.
            raise
        except Exception as exc:
            self.error = f'D405 {self.side} capture failed: {exc}'
            self.close()
            raise RuntimeError(self.error) from exc
        else:
            self.error = ''

    def close(self):
        if self.closed:
            return
        self.closed = True
        # EOF lets the worker close both USB pipelines before releasing ownership.
        try:
            self.worker.socket.shutdown(socket.SHUT_WR)
            self.worker.process.wait(timeout=3)
        except (OSError,subprocess.TimeoutExpired):
            pass
        finally:
            self.worker.close()
            self.health.unlink(missing_ok=True)


class WristCaptureSession:
    def __init__(self, python, sides, log, resident=None):
        self.cameras = {}
        self.owned = []
        resident = resident or {}
        try:
            for side in dict.fromkeys(sides):
                if side in resident:
                    self.cameras[side] = resident[side]
                else:
                    camera = WristCamera(python, side, log)
                    self.cameras[side] = camera
                    self.owned.append(camera)
        except BaseException:
            self.close()
            raise

    def camera(self, side):
        if side not in self.cameras:
            raise RuntimeError(f'D405 {side} is disabled or was not pre-warmed')
        return self.cameras[side]

    def wait_ready(self, side, canceled):
        self.camera(side).wait_ready(canceled)

    def capture(self, side, args, timeout, canceled):
        self.camera(side).capture(args, timeout, canceled)

    def close(self):
        for camera in self.owned:
            camera.close()
