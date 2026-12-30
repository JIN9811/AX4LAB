"""Corroborate an interrupted encoder reference using independent idle jaw measurements.

Read camera files only on the telemetry worker. A frame never supplies a joint
angle, control target, reset or enable. Only a new encoder sample can be accepted.
"""
import math
from pathlib import Path
from typing import NamedTuple

from .gripper_coordinates import opening_candidates
from .gripper_turn_reference import NATIVE_RESUME_TOLERANCE, read_document
from .gripper_width import travel_profile, width_map
from .side_identity import ADAPTER_SERIALS, SIDE_SCHEMA


class TurnWindow(NamedTuple):
    side: str
    stamp: float
    native: float
    angle: float
    gap: float


def _numeric(value):
    return type(value) in (float, int) and math.isfinite(value)


def _match(window, side, controller, worker, coord, reported, now):
    from .grasp_geometry import CAMERA_SERIALS
    profile = travel_profile(side)
    if (not profile or window['side'] != side or window['camera'] != CAMERA_SERIALS[side]
            or window['adapter'] != ADAPTER_SERIALS[side] or window['controller_pid'] != controller
            or window['worker_pid'] != worker or list(profile) != window['profile']
            or (coord['zero_native_rad'], coord['open_travel_rad']) != profile):
        return None
    rows = window['frames']
    if (not isinstance(rows, list) or len(rows) != 3 or not all(
            isinstance(row, list) and len(row) == 3 and all(map(_numeric, row)) for row in rows)):
        return None
    times, gaps, native = zip(*rows)
    raw = coord['native_rad']
    if (not _numeric(raw) or not times[0] < times[1] < times[2] <= reported <= now
            or times[2]-times[0] > 3. or now-times[2] >= 2.
            or max(native+(raw,))-min(native+(raw,)) > .005
            or not 45. < min(gaps) <= max(gaps) < 120. or max(gaps)-min(gaps) > 4.):
        return None
    choices = opening_candidates(raw, *profile)
    mapping = width_map(side)
    matches = [angle for angle in choices
               if all(abs(gap - 2000.*mapping.motor_to_finger(angle)) <= 8. for gap in gaps)]
    if len(choices) == 2 and len(matches) == 1:
        return TurnWindow(side, times[-1], raw, matches[0], sorted(gaps)[1])
    return None


def released_alias(state, side):
    """A confirmed OFF arm can report the low alias without raising a read error."""
    if (side not in state.get('released_sides', ()) or state.get('off_unconfirmed')
            or state.get('fault') or state.get('feedback_errors', {}).get(side)
            or state.get('manual_enable') is not True or any(state['tracking'].values())
            or side in state.get('commanded_velocity', {}) or state.get('recovery', {}).get('busy') is not False):
        return False
    raw = state.get('raw', {}).get(side, [])
    coord = state.get('gripper_coordinates', {}).get(side, {})
    profile = travel_profile(side)
    if not profile or len(raw) != 7 or not _numeric(raw[6]) or not _numeric(coord.get('native_rad')):
        return False
    choices = opening_candidates(coord['native_rad'], *profile)
    return len(choices) == 2 and abs(raw[6] - choices[0]) < 1e-6


def idle_turn_windows(root, state, now):
    """Read one coherent three-frame measurement per stationary arm, if available."""
    if (state.get('controller_running') is not True or state.get('manual_enable') is not True
            or state.get('local_trajectory') is not False or state.get('recovery', {}).get('busy') is not False
            or state.get('adapter_serials') != ADAPTER_SERIALS or state.get('side_schema') != SIDE_SCHEMA
            or not 0 <= now-state['timestamp'] < 1.):
        return {}
    result = {}
    for side in ADAPTER_SERIALS:
        error = state.get('feedback_errors', {}).get(side, '')
        interrupted = (state.get('enabled') is False and not state.get('commanded_velocity')
                       and str(error).startswith('Gripper encoder turn unresolved'))
        if state['tracking'].get(side) is not False or not (interrupted or released_alias(state, side)):
            continue
        try:
            status = read_document(Path(root)/'status.json')
            cam = status['camera_status']['cameras']['d405_'+side]
            worker = status['worker_pid']
            if (type(worker) is not int or worker < 2 or status['busy'] is not False
                    or cam['in_use'] is not False or cam['state'] != 'streaming'
                    or not 0 <= now-status['timestamp'] < 2. or not 0 <= now-cam['last_frame_at'] < 2.):
                continue
            active = [f for f in Path(root).glob(f'.d405-{side}-*.json')
                      if not f.is_symlink() and f.is_file() and abs(now-f.stat().st_mtime) < 2.]
            if len(active) != 1:
                continue
            item = read_document(active[0])
            stamp = item['timestamp']
            if not 0 <= now-stamp < 2. or not abs(cam['last_frame_at']-stamp) < 1.:
                continue
            witness = _match(item['turn_window'], side, state['pid'], worker,
                             state['gripper_coordinates'][side], stamp, now)
            if witness:
                result[side] = witness
        except (OSError, KeyError, TypeError, ValueError, ArithmeticError, IndexError):
            continue
    return result


def corroborated_opening(window, side, now, native, previous):
    """Fast reader path. Require agreement with the last good turn AND a fresh encoder read."""
    if (window is None or window.side != side or not 0 <= now-window.stamp < 2.
            or not abs(native-window.native) <= .005 or previous is None):
        return None
    # Only carry the encoder's observed displacement after the image. The width
    # identifies a branch. It never sets the measured angle or a command target.
    measured = window.angle + (native-window.native)
    if abs(measured-previous) <= NATIVE_RESUME_TOLERANCE:
        return measured
    return None
