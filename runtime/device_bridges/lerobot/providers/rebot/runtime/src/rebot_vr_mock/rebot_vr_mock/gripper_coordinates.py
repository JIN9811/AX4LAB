"""Software closed references for continuous RS motor-7 mechanical angles."""
import json
import math
from pathlib import Path
from .gripper_width import model_span, width_map


def motor_to_finger(side, angle):
    return width_map(side).motor_to_finger(angle)


def finger_to_motor(side, position):
    return width_map(side).finger_to_motor(position)


def model_finger_position(side, measured):
    """Project measured feedback onto the virtual carriage rails."""
    if not math.isfinite(measured):
        raise ValueError('Non-finite gripper feedback')
    mapping = width_map(side)
    lower = mapping.motor_to_finger(0.)
    upper = mapping.motor_to_finger(model_span(side))
    return min(upper, max(lower, measured))

# Both carriages share one drive. The upstream second-jaw 71.5mm limit
# pushes its carriage beyond the end stop; both model jaws use 50mm travel.
# These are uncalibrated defaults; measured WidthMap profiles override them.
# They are visualization/planning conversions, not motor travel limits.
FINGER_TRAVEL_M = .05
MODEL_MOTOR_SPAN_RAD = 5.

# Legacy single-turn profiles place the phase boundary below closed zero.
CLOSED_PHASE_MIN_RAD = math.radians(-3.)


def closed_relative_position(native, zero_native):
    """Align integer encoder turns; keep native diagnostics and signed noise.

    mechPos's accumulated turn count can change after motor power cycling.
    This selects the same mechanical gripper phase; it does not clamp to the
    0..270-degree command range or change the motor's firmware zero.
    """
    if not all(math.isfinite(v) for v in (native,zero_native)):
        raise ValueError('Non-finite gripper coordinate')
    delta=native-zero_native
    turns=math.floor((delta-CLOSED_PHASE_MIN_RAD)/math.tau)
    return delta-turns*math.tau


def opening_candidates(native, zero_native, maximum):
    """Enumerate calibrated positions without folding the encoder into one turn."""
    direct = native - zero_native
    lower = math.ceil((CLOSED_PHASE_MIN_RAD-direct)/math.tau)
    upper = math.floor((maximum+math.radians(5)-direct)/math.tau)
    return [direct + turns*math.tau for turns in range(lower,upper+1)]


def continuous_opening(native, zero_native, maximum, previous):
    """Disambiguate equal encoder phases using continuous, validated feedback."""
    if not all(math.isfinite(x) for x in (native, zero_native, maximum)):
        raise ValueError('Nonfinite gripper coordinate')
    if previous is not None:
        if not math.isfinite(previous):
            raise ValueError('Nonfinite previous gripper coordinate')
        direct = native - zero_native
        if abs(direct-previous) < math.pi-1e-8:
            return direct
        # Only a discontinuity in the encoder representation needs alignment.
        delta = math.remainder(direct - previous, math.tau)
        if not math.isclose(abs(delta), math.pi, abs_tol=1e-12):
            # A command endpoint is not a feedback limit. Preserve the known
            # turn even when measured end-stop compliance exceeds that endpoint.
            return previous + delta
        raise ValueError('Gripper encoder turn unresolved; discontinuous feedback')
    candidates = opening_candidates(native, zero_native, maximum)
    if len(candidates) != 1:
        raise ValueError('Gripper encoder turn unresolved; multiple openings match this encoder phase')
    return candidates[0]


def checked_gripper_resume(saved, zero_native, profile=None):
    gripper=saved.get('gripper')
    if gripper is not None and gripper.get('zero_native',0.)!=zero_native:
        raise RuntimeError('Stored gripper HOLD uses another coordinate reference; migrate confirmed HOLD before adoption')
    if gripper is None:return None
    if profile is not None:
        if gripper.get('open_travel_rad') != profile[1]:
            raise RuntimeError('Stored gripper HOLD uses another travel reference')
        return gripper
    # Older sessions persisted an unaligned negative opening after a power
    # cycle. Shift target AND observation by exactly the same integer turn;
    # preserve the impedance error instead of recapturing the HOLD target.
    measured=gripper.get('measured',[]);target=gripper.get('target',[])
    if len(measured)==1 and len(target)==1:
        shift=closed_relative_position(measured[0],0.)-measured[0]
        if shift:
            return dict(gripper,measured=[measured[0]+shift],target=[target[0]+shift])
    return gripper


def load_gripper_zeros(path, serials):
    serials=tuple(serials)
    data=json.loads(Path(path).read_text())
    if data.get('schema')!='gripper_closed_reference_v1':
        raise ValueError('Unsupported gripper reference schema')
    result={}
    for serial in serials:
        try:value=data['adapters'][serial]['closed_native_deg']
        except (KeyError,TypeError):raise ValueError('Gripper closed reference missing for adapter '+serial) from None
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
            raise ValueError('Non-finite or invalid gripper closed reference for '+serial)
        result[serial]=math.radians(value)
    # Validate any width profile against the ACTUAL reader zero-file override.
    from .gripper_width import config_path, load_maps
    from .side_identity import ADAPTER_SERIALS
    load_maps(config_path(),path,{side:serial for side,serial in ADAPTER_SERIALS.items() if serial in serials})
    return result
