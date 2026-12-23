"""Filter printer-bed display heights without changing saved collision geometry."""
from collections import deque
import math
from statistics import median


class BedVisualSamples:
    def __init__(self, names):
        self._samples = {name: deque(maxlen=3) for name in names}

    def update(self, observed):
        result = {}
        for name, samples in self._samples.items():
            value = observed.get(name)
            if value is None or not -20 <= value <= 280:
                samples.clear()
                continue
            samples.append(min(260., max(0., value)))
            if len(samples) == samples.maxlen:
                result[name] = median(samples)
        return result


class BedVisualMotion:
    """Ease toward the latest measured height, freezing when that input expires."""

    def __init__(self):
        self._revision = None
        self._previous = None
        self._saved = {}
        self._shown = {}
        self._from_saved = set()

    def update(self, revision, saved, observed, now):
        if revision != self._revision:
            self._revision = revision
            self._shown = dict(saved)
            self._saved = dict(saved)
            self._from_saved.clear()
            self._previous = now
            return dict(self._shown)

        dt = min(.1, max(0., now - self._previous))
        self._previous = now
        weight = -math.expm1(-dt / .11)
        for name, saved_height in saved.items():
            target = observed.get(name)
            if target is not None:
                self._from_saved.discard(name)
            elif self._saved[name] != saved_height:
                self._from_saved.add(name)
            if name in self._from_saved:
                target = saved_height
            if target is not None:
                shown = self._shown[name]
                if name in observed and abs(target-shown) < .5:
                    continue
                self._shown[name] = target if abs(target-shown) < .25 else shown + (target-shown) * weight
        self._saved = dict(saved)
        return dict(self._shown)
