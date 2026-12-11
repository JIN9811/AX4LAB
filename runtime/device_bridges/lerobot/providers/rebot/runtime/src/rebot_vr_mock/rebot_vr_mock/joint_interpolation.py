"""Final joint-angle interpolation; no ROS, bus, IK, or worker thread.

Adapted from JIN9811/joint-linear-interpolation, commit
1640943ce7035ae07e99174f55ee43afe953367d (MIT; see vendor/licenses).
The quadratic progress weight is a local extension.
"""
from dataclasses import dataclass
import math
from collections.abc import Sequence


@dataclass(frozen=True)
class InterpolationConfig:
    mode: str = 'none'
    duration_s: float = 1 / 30

    def __post_init__(self):
        if self.mode not in ('none', 'linear', 'quadratic'):
            raise ValueError('command_interpolation must be none, linear or quadratic')
        if not math.isfinite(self.duration_s) or self.duration_s <= 0:
            raise ValueError('command_interpolation_duration_s must be finite and positive')


class JointInterpolator:
    def __init__(self, mode: str, duration_s: float):
        self.config = InterpolationConfig(mode, duration_s)
        self.clear()

    def clear(self):
        self.start = self.goal = self.started = None

    def retarget(self, applied: Sequence[float], goal: Sequence[float], now: float):
        start, target = tuple(applied), tuple(goal)
        if (not start or len(start) != len(target) or
                not all(math.isfinite(v) for v in (*start, *target, now))):
            raise ValueError('Invalid joint interpolation vector')
        # Use the last command actually sent, never sample an unfinished ramp
        # ahead of the motor write. Joint order, signs and units stay unchanged.
        self.start, self.goal, self.started = start, target, now

    def sample(self, now: float) -> tuple[float, ...]:
        if self.started is None or not math.isfinite(now) or now < self.started:
            raise ValueError('Missing interpolation target or invalid sample time')
        t = min(1., (now - self.started) / self.config.duration_s)
        if self.config.mode == 'none' or t >= 1.:
            return self.goal
        weight = t * t if self.config.mode == 'quadratic' else t
        return tuple(a + weight * (b - a) for a, b in zip(self.start, self.goal))

    def advance(self, applied: Sequence[float], goal: Sequence[float], now: float) -> tuple[float, ...]:
        """Return this tick's command before replacing an in-flight segment.

        The caller sends the returned value in the same tick. Replacements start
        there, so incoming goals cannot repeatedly erase elapsed progress.
        """
        target = tuple(goal)
        if self.started is None or self.config.mode == 'none':
            self.retarget(applied, target, now)
            return self.sample(now)
        current = self.sample(now)
        if self.goal != target:
            self.retarget(current, target, now)
        return current
