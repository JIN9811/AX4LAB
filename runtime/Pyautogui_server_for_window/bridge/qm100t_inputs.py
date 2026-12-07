"""Resolve bounded QM settings using only controls in the registered worker program."""
from decimal import Decimal
import re

ACTION = "qm100t_trial_input"
RANGES = (2000, 5000, 10000)
MIN_SPEED, MAX_SPEED = Decimal("0.1"), Decimal("600")
SPEED_PATTERN = r"[0-9]{1,3}(?:\.[0-9]{1,8})?"


def field_matches(actual, expected, kind="text"):
    """Compare complete field values, accepting numeric display formatting only."""
    if not isinstance(actual, str) or not isinstance(expected, str):
        return False
    actual, expected = actual.strip(), expected.strip()
    if kind == "text":
        return bool(expected) and actual == expected
    pattern = r"[0-9]+(?:\.[0-9]+)?"
    if kind == "decimal":
        return bool(re.fullmatch(pattern, actual) and re.fullmatch(pattern, expected)
                    and Decimal(actual) == Decimal(expected))
    if kind == "dimensions":
        pattern = "("+pattern+r")\s*[xX×*]\s*("+pattern+")"
        a, e = re.fullmatch(pattern, actual), re.fullmatch(pattern, expected)
        return bool(a and e and all(Decimal(x) == Decimal(y) for x, y in zip(a.groups(), e.groups())))
    return False


def definition_error(action, validate_crop):
    field = action.get("field")
    if field in {"speed", "test_no", "sample_no", "x", "y", "z", "end_disp"} and set(action) == {"action", "field"}:
        return ""
    choices = action.get("controls")
    if (field != "load_range_kgf" or set(action) != {"action", "field", "controls"}
            or not isinstance(choices, dict) or set(choices) != {str(r) for r in RANGES}):
        return "QM100T requires a speed or recorded load range field"
    for label, control in choices.items():
        if (not isinstance(control, dict) or control.get("action") != "click"
                or control.get("target") != "range_" + label or control.get("required") is not True
                or control.get("coordinate_fallback") is not False or not control.get("image_candidates")
                or set(control) != {"action","target","required","coordinate_fallback","image_candidates","region"}):
            return "Invalid recorded QM100T range control"
        region = control["region"]
        if (not isinstance(region, list) or len(region) != 4 or any(type(n) is not int for n in region)
                or min(region[:2]) < 0 or min(region[2:]) < 1 or validate_crop(control)):
            return "Invalid QM100T range reference or screen region"
    return ""


def materialize(sequence, values, *, validate_crop):
    resolved = []
    for action in sequence:
        if action.get("action") != ACTION:
            resolved.append(action)
            continue
        issue = definition_error(action, validate_crop)
        if issue:
            raise ValueError(issue)
        field = action["field"]
        value = values.get(field)
        if field in {"test_no", "sample_no", "x", "y", "z", "end_disp"}:
            pattern = r"[A-Za-z0-9_-]{1,80}" if field == "test_no" else r"[0-9]+(?:\.[0-9]{1,8})?"
            if not isinstance(value, str) or not re.fullmatch(pattern, value):
                raise ValueError("Invalid QM trial field")
            if field == "sample_no" and value != "0":
                raise ValueError("A new QM trial uses sample number 0")
            if field in {"x", "y", "z", "end_disp"} and not 0 < Decimal(value) <= 10000:
                raise ValueError("QM dimension is out of bounds")
            resolved.append({"action": "write", "text": value})
        elif field == "speed":
            if (not isinstance(value, str) or not re.fullmatch(SPEED_PATTERN, value)
                    or not MIN_SPEED <= Decimal(value) <= MAX_SPEED):
                raise ValueError("Missing or invalid reviewed speed in mm/min")
            resolved.append({"action": "write", "text": value})
        else:
            if not isinstance(value, str) or value not in action["controls"]:
                raise ValueError("Missing or unsupported reviewed range in kgf")
            resolved.append(action["controls"][value])
    return resolved
