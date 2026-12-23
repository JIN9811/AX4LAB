"""Contact *estimate* from existing feedback; never issues motor commands."""
import json
import logging
import math
import queue
import threading
import time
import uuid


class ContactDetector:
    # Native motor radians/rad/s, not finger distance or measured contact force.
    ERROR = .15
    SPEED = .1
    DWELL = .15
    CLOSED_MARGIN = .15
    REOPEN = .15

    def __init__(self):
        self.since = None
        self.last = None
        self.contact_position = None

    def update(self, position, velocity, target, active, now):
        if not all(math.isfinite(v) for v in (position, velocity, target, now)):
            self.since = None
            return False
        if self.last is None or not 0 < now-self.last <= .1:
            self.since = None
        self.last = now
        if not active:
            self.since = None
            return False
        if self.contact_position is not None:
            if target > position and position-self.contact_position >= self.REOPEN:
                self.contact_position = None
            else:
                return False
        closing_stall = (position > self.CLOSED_MARGIN and position-target > self.ERROR
                         and abs(velocity) < self.SPEED)
        if not closing_stall:
            self.since = None
            return False
        if self.since is None:
            self.since = now
        if now-self.since < self.DWELL:
            return False
        self.contact_position = position
        self.since = None
        return True


def fresh_event(event, now):
    return (isinstance(event, dict) and event.get('type') == 'gripper_contact'
            and event.get('side') in ('left', 'right')
            and type(event.get('stamp')) in (int, float)
            and math.isfinite(event['stamp']) and 0 <= now-event['stamp'] <= .2)


class HapticSender:
    """Bounded SDK worker: native gRPC must never block tracking or CAN threads."""
    def __init__(self, send, device, arm_to_hand):
        self.send = send
        self.device = device
        self.arm_to_hand = arm_to_hand
        self.session = uuid.uuid4().hex
        self.sequence = 0
        self.queue = queue.Queue(maxsize=2)
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self._run, name='quest-haptic', daemon=True)
        self.thread.start()

    def submit(self, event):
        device = self.device()
        if self.closed.is_set() or not device or not fresh_event(event, time.monotonic()):
            return
        try:
            self.queue.put_nowait((device, dict(event)))
        except queue.Full:
            pass  # Drop rather than replay a contact later.

    def _run(self):
        while not self.closed.is_set():
            try:
                device, event = self.queue.get(timeout=.05)
            except queue.Empty:
                continue
            if (self.closed.is_set() or device != self.device()
                    or not fresh_event(event, time.monotonic())):
                continue
            self.sequence += 1
            value = dict(version=1, session_id=self.session, event_id=self.sequence,
                         hand=self.arm_to_hand[event['side']], amplitude=.3, duration_ms=100)
            payload = json.dumps(dict(functionName='RebotGripperContactHaptic',
                                      value=json.dumps(value)))
            try:
                result = self.send(device, payload)
                if result != 0:
                    logging.warning('Quest haptic transport rejected event: %s', result)
            except Exception:
                logging.exception('Quest haptic transport failed')

    def close(self):
        self.closed.set()
        self.thread.join(timeout=.5)
        return not self.thread.is_alive()
