"""Independent wrist depth evidence for an idle owner's ambiguous gripper reading.

The camera has no motor interface. Nothing in this module publishes robot poses,
changes a turn reference or writes control state.
"""
from collections import deque
from pathlib import Path
from queue import Queue, Empty, Full
from threading import Event, Thread
import json
import math
import os
import time

from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS
from rebot_vr_mock.gripper_coordinates import opening_candidates
from rebot_vr_mock.gripper_reconnect import released_alias
from rebot_vr_mock.gripper_width import travel_profile
from rebot_vr_mock.side_identity import ADAPTER_SERIALS, SIDE_SCHEMA


def idle_sample(state, side, now):
    """A native encoder reading, never an absolute opening or control target."""
    interrupted = (state['enabled'] is False and
                   state['feedback_errors'].get(side, '').startswith('Gripper encoder turn unresolved'))
    if (state['controller_running'] is not True
            or state['tracking'].get(side) is not False or state['recovery']['busy'] is not False
            or state.get('local_trajectory') is not False or not 0 <= now-state['timestamp'] < 1.
            or state['side_schema'] != SIDE_SCHEMA or state['adapter_serials'] != ADAPTER_SERIALS
            or not (interrupted or released_alias(state, side))):
        return None
    coord = state['gripper_coordinates'][side]
    if (coord['zero_native_rad'], coord['open_travel_rad']) != travel_profile(side):
        return None
    native = coord['native_rad']
    if type(native) not in (int, float) or not math.isfinite(native):
        return None
    return state['pid'], native


def optical_estimate(side, observations):
    """Report a consistent optical match only. Never infer 'closed' from a missing tip."""
    if len(observations) != 3:
        return None
    times, widths, native = zip(*observations)
    if (not all(math.isfinite(v) for row in observations for v in row)
            or not times[0] < times[1] < times[2] or times[-1]-times[0] > 3.
            or max(widths)-min(widths) > 4. or max(native)-min(native) > .005):
        return None
    zero, span = travel_profile(side)
    gap = sorted(widths)[1]
    # The rail model is nominal (50 mm per finger). Display the competing
    # hypotheses only when one agrees with the independent tip separation.
    candidates = opening_candidates(native[-1], zero, span)
    if len(candidates) != 2 or not 45. < gap < 120.:
        return None
    matches = [v for v in candidates if abs(gap-100.*v/span) <= 8.]
    if len(matches) != 1:
        return None
    return dict(side=side, serial=CAMERA_SERIALS[side], frame_time=times[-1],
                gap_mm=round(gap, 1), frames=len(times), native_rad=native[-1],
                estimate_deg=round(math.degrees(matches[0]), 2), diagnostic_only=True)


class WristEvidence:
    def __init__(self, side, status_file, measure):
        self.side, self.status_file, self.measure = side, Path(status_file), measure
        self.pending = Queue(maxsize=1)
        self.stop = Event()
        self.requested = Event()
        self.snapshot = (None, None)
        self.thread = Thread(target=self.run, daemon=True, name='wrist-evidence')
        self.thread.start()

    def observe(self, frames):
        if self.requested.is_set():
            self.requested.clear()
            try:
                self.pending.put_nowait(frames.as_frameset())
            except (RuntimeError, Full):
                self.snapshot = (None, None)

    def sample(self):
        state = json.loads(self.status_file.read_bytes())
        return idle_sample(state, self.side, time.time())

    def run(self):
        window = deque(maxlen=3)
        owner = None
        while not self.stop.wait(.5):
            try:
                before = self.sample()
                if before is None:
                    self.snapshot = (None, None)
                    window.clear()
                    continue
                if before[0] != owner:
                    owner = before[0]
                    window.clear()
                    self.snapshot = (None, None)
                self.requested.set()
                frames = self.pending.get(timeout=.5)
                stamp, gap = self.measure(frames)
                del frames
                after = self.sample()
                if (after is None or after[0] != owner or abs(before[1]-after[1]) > .005
                        or not 0 <= time.time()-stamp < .5):
                    raise ValueError('Wrist sample changed')
                window.append((stamp, gap, after[1]))
                result = optical_estimate(self.side, window)
                worker = os.getppid()
                # Publish the original time/width/encoder triples separately.
                # The rounded diagnostic estimate is never a feedback source.
                readings = dict(side=self.side, camera=CAMERA_SERIALS[self.side],
                                adapter=ADAPTER_SERIALS[self.side], profile=travel_profile(self.side),
                                controller_pid=owner, worker_pid=worker, frames=list(window))
                self.snapshot = (dict(result, controller_pid=owner, worker_pid=worker) if result else None,
                                 readings if len(window)==3 else None)
            except (Empty, OSError, KeyError, TypeError, ValueError, RuntimeError, AttributeError, ArithmeticError):
                self.requested.clear()
                self.snapshot = (None, None)
                window.clear()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=1.)
