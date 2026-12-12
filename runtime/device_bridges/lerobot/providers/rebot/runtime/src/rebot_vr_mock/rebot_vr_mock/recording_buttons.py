"""Recording-segment button gate. No robot commands or dataset writes."""
import math


class RecordingButtons:
    MAX_AGE = .2

    def __init__(self):
        self.token = None
        self.sequence = -1
        self.last_sample = -math.inf
        self.since = math.inf
        self.armed = False
        self.pending = None
        self.latched = False

    def begin(self, token, now):
        if not isinstance(token, str) or not 1 <= len(token) <= 128:
            raise ValueError('Invalid recording segment token')
        self.token = token
        self.since = now
        self.armed = False
        self.pending = None
        self.latched = False

    def end(self, token=None):
        if token is None or token == self.token:
            self.token = None
            self.armed = False
            self.pending = None

    def feed(self, packet, wall, now):
        if packet.get('side') != 'left':
            return
        seq = packet.get('seq')
        if type(seq) is not int or seq <= self.sequence:
            return
        self.sequence = seq
        stamp = packet.get('timestamp')
        axis = packet.get('record_axis')
        valid = (packet.get('tracking_valid') is True
                 and type(stamp) in (int, float) and math.isfinite(stamp)
                 and 0 <= wall-stamp <= self.MAX_AGE
                 and type(axis) in (int, float) and math.isfinite(axis) and -1 <= axis <= 1)
        if not valid:
            self.armed = False
            if self.pending is not None:
                self.latched = False
            self.pending = None
            return
        sample = now-(wall-stamp)
        if sample-self.last_sample > self.MAX_AGE:
            self.armed = False
        self.last_sample = sample
        if self.token is None or sample < self.since or self.latched:
            return
        if abs(axis) <= .25:
            self.armed = True
        elif abs(axis) >= .75 and self.armed:
            self.pending = ('right' if axis > 0 else 'left', sample)
            self.latched = True
            self.armed = False

    def poll(self, token, now):
        if token != self.token or self.pending is None:
            return None
        control, stamp = self.pending
        self.pending = None
        if 0 <= now-stamp <= self.MAX_AGE:
            return control
        self.latched = False
        self.armed = False
        return None
