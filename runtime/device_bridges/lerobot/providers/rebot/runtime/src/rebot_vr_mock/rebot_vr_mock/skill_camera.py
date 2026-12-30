"""One non-blocking RGB-D tap per existing camera owner. No device discovery."""
import fcntl
import mmap
import os
from pathlib import Path
import queue
import struct
import threading
import time

import numpy as np

from .media_core import Frame

BUS = Path('/dev/shm') / f'ax4lab-skills-{os.getuid()}'
HEADER = struct.Struct('<dIIf')


class FrameSlot:
    """One aligned RGB8 + Z16 exposure. Never wait on the consumer."""
    def __init__(self, path):
        self.path = path
        self.mem = self.file = None

    def close(self):
        if self.mem is not None:
            self.mem.close()
        if self.file is not None:
            self.file.close()
        self.mem = self.file = None

    def put(self, timestamp, rgb, depth, scale):
        h, w = depth.shape
        if rgb.shape != (h, w, 3) or rgb.dtype != np.uint8 or depth.dtype != np.uint16:
            raise ValueError('Unexpected camera channels')
        size = HEADER.size + h*w*5
        if self.mem is None:
            self.file = self.path.open('a+b')
            self.file.truncate(size)
            self.mem = mmap.mmap(self.file.fileno(), size)
        try:
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        try:
            np.ndarray(rgb.shape, np.uint8, buffer=self.mem, offset=HEADER.size)[:] = rgb
            np.ndarray(depth.shape, np.uint16, buffer=self.mem, offset=HEADER.size+h*w*3)[:] = depth
            HEADER.pack_into(self.mem, 0, timestamp, h, w, scale)
        finally:
            fcntl.flock(self.file, fcntl.LOCK_UN)

    def read(self, last):
        if self.mem is None:
            if not self.path.is_file():
                return None
            self.file = self.path.open('rb')
            if self.path.stat().st_size < HEADER.size:
                self.close()
                return None
            self.mem = mmap.mmap(self.file.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            fcntl.flock(self.file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        try:
            stamp, h, w, scale = HEADER.unpack_from(self.mem)
            if stamp <= last or len(self.mem) != HEADER.size + h*w*5:
                return None
            rgb = np.ndarray((h, w, 3), np.uint8, buffer=self.mem, offset=HEADER.size).copy()
            depth = np.ndarray((h, w), np.uint16, buffer=self.mem, offset=HEADER.size+h*w*3).copy()
        finally:
            fcntl.flock(self.file, fcntl.LOCK_UN)
        return Frame(stamp, rgb, depth.astype(np.float32) * scale)


class CameraTap:
    def __init__(self, name):
        self.slot = FrameSlot(BUS / name)
        self.check_at = 0.
        self.enabled = False
        self.thread = None
        self.queue = queue.Queue(1)
        self.stopped = False

    def observe(self, frames):
        now = time.monotonic()
        if now >= self.check_at:
            self.check_at = now + .25
            try:
                self.enabled = 0 <= time.time() - (BUS / 'capture').stat().st_mtime < 2.
            except OSError:
                self.enabled = False
        if not self.enabled or self.stopped:
            return
        try:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._publish, daemon=True, name='skill-rgbd')
                self.thread.start()
            self.queue.put_nowait((now, frames))
        except (queue.Full, RuntimeError):
            pass

    def _publish(self):
        import pyrealsense2 as rs
        align = rs.align(rs.stream.color)
        while not self.stopped:
            try:
                stamp, frames = self.queue.get(timeout=.5)
            except queue.Empty:
                continue
            try:
                aligned = align.process(frames)
                depth = aligned.get_depth_frame()
                color = aligned.get_color_frame()
                self.slot.put(stamp, np.asanyarray(color.get_data()),
                              np.asanyarray(depth.get_data()), depth.get_units())
            except (ValueError, OSError, RuntimeError, AttributeError):
                # An offline consumer must not affect the primary pipeline.
                continue
            finally:
                frames = aligned = depth = color = None
        self.slot.close()

    def close(self):
        self.stopped = True
