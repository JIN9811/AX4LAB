"""Bindings for XRoboToolkit's official PXREARobotSDK C callback interface.

Uses PXREARobotSDK.h from PC-Service v1.0.0. No robot command API is exposed.
"""
import ctypes as C
from collections import deque
import threading
import time


class DeviceState(C.Structure):
    _fields_ = [('devID', C.c_char * 32), ('stateJson', C.c_char * 16352)]


Callback = C.CFUNCTYPE(None, C.c_void_p, C.c_int, C.c_int, C.c_void_p)


class FrameInbox:
    """Ordered callbacks; overflow latches a barrier instead of losing releases."""
    def __init__(self, capacity=64):
        self.capacity = capacity
        self.items = deque()
        self.lock = threading.Lock()
        self.overflow = False

    def put(self, item):
        with self.lock:
            if self.overflow:
                return
            if len(self.items) >= self.capacity:
                self.items.clear()
                self.overflow = True
            else:
                self.items.append(item)

    def take(self):
        with self.lock:
            if self.overflow:
                self.overflow = False
                return [('event', 8)]
            result = list(self.items)
            self.items.clear()
            return result


class SDKReader:
    def __init__(self, library):
        self.inbox = FrameInbox()
        self.lib = C.CDLL(str(library))
        self.callback = Callback(self._callback)  # Keep alive until native shutdown.
        self.lib.PXREAInit.argtypes = [C.c_void_p, Callback, C.c_uint]
        self.lib.PXREAInit.restype = C.c_int
        self.lib.PXREADeinit.argtypes = []
        self.lib.PXREADeinit.restype = C.c_int

    def send_haptic_json(self, device, payload):
        # Bound on demand: older SDKs lacking this symbol retain tracking support.
        fn = self.lib.PXREADeviceControlJson
        fn.argtypes = [C.c_char_p, C.c_char_p]
        fn.restype = C.c_int
        return fn(device.encode('utf-8'), payload.encode('utf-8'))

    def _callback(self, context, kind, status, data):
        try:
            if kind == 1 << 25 and data:
                state = C.cast(data, C.POINTER(DeviceState)).contents
                # Copy native-owned bytes before the callback returns.
                self.inbox.put(('frame', bytes(state.devID).decode('utf-8'),
                    bytes(state.stateJson).decode('utf-8'), time.time(), time.monotonic()))
            elif kind in (1 << 2, 1 << 3, 1 << 4, 1 << 5, 1 << 9):
                device = C.string_at(data).decode('utf-8') if data and kind in (16, 32, 512) else None
                self.inbox.put(('event', kind, device, status))
        except Exception:
            self.inbox.put(('event', 8))  # Invalid native input fails closed.

    def start(self):
        result = self.lib.PXREAInit(None, self.callback, 0xffffffff)
        if result != 0:
            raise RuntimeError(f'XRoboToolkit SDK initialization failed: {result}')

    def close(self):
        self.lib.PXREADeinit()
