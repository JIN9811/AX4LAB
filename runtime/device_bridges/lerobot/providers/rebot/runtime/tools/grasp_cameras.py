"""Camera policy and live state owned by the physical grasp worker."""
import json
import time
from pathlib import Path

from rcl_interfaces.msg import ParameterType
from rcl_interfaces.srv import SetParametersAtomically

from grasp_search_surfaces import read_json
from wrist_capture_session import WristCamera, WristCaptureSession


WRISTS = {'d405_left': 'left', 'd405_right': 'right'}


def wrist_usb_devices(root=Path('/sys/bus/usb/devices')):
    """USB arrivals are hints only. WristStream still selects the configured serial."""
    found = set()
    for product in root.glob('*-*/idProduct'):
        device = product.parent
        try:
            if (product.read_text().strip() == '0b5b'
                    and (device/'idVendor').read_text().strip() == '8086'):
                found.add((device.name, (device/'devnum').read_text().strip()))
        except OSError:
            continue  # Removed during enumeration.
    return found


class CameraControls:
    def __init__(self, output, python):
        self.output = output
        self.python = python
        self.settings = output/'wrist-cameras.json'
        self.resident = {}
        self.errors = {}
        self.usb_at_start = {}
        self.next_probe = 0.
        saved = read_json(self.settings)
        self.modes = {side: saved.get(side) if saved.get(side) in {'auto', 'connected', 'disabled'} else 'auto'
                      for side in WRISTS.values()}

    def d555_enabled(self):
        return (self.output/'tracking.enabled').is_file()

    def d555_status(self, now):
        try:
            enabled_at = (self.output/'tracking.enabled').stat().st_mtime
        except FileNotFoundError:
            return dict(mode='disabled', state='disabled', last_frame_at=None, error='')
        health = read_json(self.output/'tracking-camera.json')
        stamp = health.get('last_frame_at')
        # Older trackers already report a fresh registered frame.
        if not health:
            stamp = read_json(self.output/'tracking-surfaces.json').get('timestamp')
        fresh = isinstance(stamp, (int, float)) and 0 <= now-stamp < 3
        error = '' if fresh else health.get('error', '')
        if not fresh and not error and now-enabled_at > 6:
            error = 'D555 frame stream unavailable'
        return dict(mode='connected', state='streaming' if fresh else 'error' if error else 'connecting',
                    last_frame_at=stamp, error=error)

    def status(self, session=None, using_side=None):
        now = time.time()
        cameras = {'d555': {**self.d555_status(now), 'in_use': False}}
        active = session.cameras if session is not None else {}
        for ident, side in WRISTS.items():
            mode = self.modes[side]
            camera = active.get(side) or self.resident.get(side)
            if mode == 'disabled':
                phase, stamp, error = 'disabled', None, ''
            elif camera is not None:
                phase, stamp, error = camera.status(now)
            else:
                error = self.errors.get(side, '')
                phase, stamp = ('error' if error else 'standby'), None
            cameras[ident] = dict(mode=mode, state=phase, last_frame_at=stamp,
                                  error=error, in_use=side in active and side == using_side)
        return dict(available=True, timestamp=now, cameras=cameras)

    def start_pinned(self):
        for side, mode in self.modes.items():
            if mode == 'connected':
                try:
                    self.ensure_pinned(side)
                except (OSError, RuntimeError) as exc:
                    self.errors[side] = str(exc)

    def ensure_pinned(self, side):
        camera = self.resident.get(side)
        if camera is not None and camera.status(time.time())[0] != 'error':
            return
        self.usb_at_start[side] = wrist_usb_devices()
        if camera is not None:
            camera.close()
        self.resident[side] = WristCamera(self.python, side, self.output/'camera-workers.log')
        self.errors.pop(side, None)

    def recover_arrivals(self):
        """Reopen a failed pinned stream once per USB attachment, even after a run ended."""
        now = time.monotonic()
        if now < self.next_probe:
            return
        self.next_probe = now + 2.
        failed = [side for side, mode in self.modes.items() if mode == 'connected'
                  and (side not in self.resident or self.resident[side].status(time.time())[0] == 'error')]
        if not failed:
            return
        present = wrist_usb_devices()
        for side in failed:
            if present - self.usb_at_start.get(side, set()):
                try:
                    self.ensure_pinned(side)
                except (OSError, RuntimeError) as exc:
                    self.errors[side] = str(exc)
            else:
                self.usb_at_start[side] = present

    def recover_d555(self, *, force=False):
        if not self.d555_enabled():
            return False
        if not force and self.d555_status(time.time())['state'] in ('streaming', 'connecting'):
            return False
        from grasp_search_cli import tracking
        tracking(True, reconnect=True)
        return True

    def open_session(self, sides, log):
        selected = [side for side in sides if self.modes[side] != 'disabled']
        for side in selected:
            self.errors.pop(side, None)
            if self.modes[side] == 'connected':
                self.ensure_pinned(side)
        return WristCaptureSession(self.python, selected, log, resident=self.resident)

    def finish_session(self, session):
        for side, camera in session.cameras.items():
            if camera.error:
                self.errors[side] = camera.error
        session.close()

    def configure(self, ident, mode):
        if ident == 'd555' and mode in ('connected', 'disabled'):
            from grasp_search_cli import tracking
            if mode == 'connected' and self.d555_enabled():
                self.recover_d555()
            else:
                tracking(mode == 'connected')
            return
        if ident not in WRISTS or mode not in ('auto', 'connected', 'disabled'):
            raise ValueError('Unsupported camera or connection mode')
        side = WRISTS[ident]
        if mode == 'connected':
            self.ensure_pinned(side)
        else:
            camera = self.resident.pop(side, None)
            if camera is not None:
                camera.close()
        updated = {**self.modes, side: mode}
        temp = self.settings.with_suffix('.tmp')
        temp.write_text(json.dumps(updated))
        temp.replace(self.settings)
        self.modes = updated
        self.errors.pop(side, None)

    def close(self):
        for camera in self.resident.values():
            camera.close()


def register_camera_service(node, group):
    def configure(request, response):
        result = response.result
        try:
            params = {p.name: p.value.string_value for p in request.parameters
                      if p.value.type == ParameterType.PARAMETER_STRING}
            if len(request.parameters) != 2 or set(params) != {'camera', 'mode'}:
                raise ValueError('Expected camera and mode')
            with node.lock:
                if node.busy or node.recovery_required:
                    raise RuntimeError('Finish the current vision or transfer task before changing cameras')
                node.camera_controls.configure(params['camera'], params['mode'])
                result.reason = json.dumps(node.camera_controls.status())
                result.successful = True
        except (ValueError, RuntimeError, OSError) as exc:
            result.reason = str(exc)
            result.successful = False
        return response

    return node.create_service(SetParametersAtomically, '/grasp_search/cameras/config', configure, callback_group=group)
