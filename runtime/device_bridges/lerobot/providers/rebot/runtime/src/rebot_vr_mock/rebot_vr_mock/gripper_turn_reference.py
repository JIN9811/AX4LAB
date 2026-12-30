"""Bounded, serial/calibration-bound gripper references; no motor commands."""
import json
import math
from pathlib import Path
from typing import NamedTuple


class TurnAnchor(NamedTuple):
    opening: float
    native: float
    verify_native: bool = False


NATIVE_RESUME_TOLERANCE = math.radians(3)
# A released carriage can relax slightly between the final teleop sample
# and the first planning sample. This is single-finger travel in metres.
IDLE_FINGER_SETTLE_M = .001
SCHEMA = 'gripper_turn_reference_v1'


def same_native_turn(side, native, confirmed_native, opening, profile):
    """Resume an adapter-matched turn after a small, signed encoder displacement."""
    if confirmed_native is None or opening is None:
        return False
    # A controller power cycle can change the turn counter. Never compare
    # modulo 2*pi here, even if both samples have an identical phase.
    delta = native - confirmed_native
    if not math.isfinite(delta):
        return False
    if abs(delta) <= NATIVE_RESUME_TOLERANCE:
        return True
    from .gripper_coordinates import opening_candidates
    from .gripper_width import travel_profile, width_map
    if not side or travel_profile(side) != profile:
        return False
    if abs(delta) >= math.pi or abs(delta) * width_map(side).slope > IDLE_FINGER_SETTLE_M:
        return False
    # The saved turn must predict a feasible current reading. The caller
    # still converts the live sample, never the saved angle or a clipped target.
    return any(abs(value - (opening + delta)) < 1e-6
               for value in opening_candidates(native, *profile))


def reference_path(status_path):
    return Path(status_path).with_name('gripper-turn-reference.json')


def read_document(path):
    try:
        value = json.loads(Path(path).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def valid_sample(value):
    try:
        opening, native, zero, maximum = (value[k] for k in
            ('opening_rad', 'native_rad', 'zero_native_rad', 'open_travel_rad'))
        return (all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                    for v in (opening, native, zero, maximum)) and maximum > 0
                and abs(math.remainder(native-zero-opening, math.tau)) < 1e-6)
    except (KeyError, TypeError, ValueError):
        return False


def load_turn_reference(status_path, serials, profiles):
    data = read_document(reference_path(status_path))
    if data.get('schema') != SCHEMA or data.get('adapter_serials') != serials:
        return {}
    result = {}
    records = data.get('anchors', {})
    if not isinstance(records, dict):
        return result
    for side, profile in profiles.items():
        value = records.get(side, {})
        if (profile and valid_sample(value) and value['zero_native_rad'] == profile[0]
                and value['open_travel_rad'] == profile[1]):
            # Old references require a matching absolute native reading before
            # reuse. A different unobserved encoder turn must not be guessed.
            result[side] = TurnAnchor(value['opening_rad'], value['native_rad'], True)
    return result


def save_turn_samples(status_path, serials, samples):
    """Merge only confirmed observations, independent of controller fault state."""
    if not status_path:
        return
    path = reference_path(status_path)
    data = read_document(path)
    if data.get('schema') != SCHEMA or data.get('adapter_serials') != serials:
        data = dict(schema=SCHEMA, adapter_serials=serials, anchors={})
    records = data.get('anchors')
    if not isinstance(records, dict):
        records = data['anchors'] = {}
    changed = False
    for side, value in samples.items():
        if side not in serials or not valid_sample(value):
            continue
        previous = records.get(side)
        old_stamp = previous.get('timestamp') if isinstance(previous, dict) else None
        new_stamp = value.get('timestamp')
        if (isinstance(old_stamp, (int, float)) and isinstance(new_stamp, (int, float))
                and new_stamp < old_stamp):
            continue
        changed |= records.get(side) != value
        records[side] = value
    if changed:
        # Two current samples, never an append-only history. Failed startup
        # samples leave confirmed records intact.
        data['anchors'] = {side: records[side] for side in serials if side in records}
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(data, allow_nan=False))
        temporary.replace(path)


def save_turn_reference(status_path, state):
    samples = {}
    for side, coord in state.get('gripper_coordinates', {}).items():
        raw = state.get('raw', {}).get(side, [])
        if not isinstance(coord, dict) or len(raw) != 7 or state.get('feedback_errors', {}).get(side):
            continue
        samples[side] = dict(coord, opening_rad=raw[6], timestamp=state.get('timestamp'))
    save_turn_samples(status_path, state.get('adapter_serials', {}), samples)
