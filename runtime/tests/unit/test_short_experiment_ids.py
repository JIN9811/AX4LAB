"""Short instrument identities without renaming persisted experiment scopes."""
import re
from copy import deepcopy
import pytest
from utils import ids
from agents.equipment.qm100t_cycle import trial_values

PARAMS = dict(x_mm=50., y_mm=50., z_mm=50., end_displacement_mm=35., speed_mm_min=50., load_range_kgf=2000)
LEGACY = "20261203_195553_KST_Experiment_e7e6e18d"

def test_new_number_fits_instrument_without_truncation():
    numbers = [ids.make_experiment_id() for _ in range(100)]
    assert len(set(numbers)) == 100
    for number in numbers:
        assert re.fullmatch(r"E-[0-9a-f]{16}", number)
        assert trial_values(PARAMS, number)["test_no"] == number

def test_long_legacy_id_has_stable_short_equipment_representation():
    original = deepcopy(PARAMS)
    number = trial_values(PARAMS, LEGACY)["test_no"]
    assert re.fullmatch(r"E-[0-9a-f]{16}", number)
    assert trial_values(PARAMS, LEGACY)["test_no"] == number
    assert trial_values(PARAMS, LEGACY[:-1] + "e")["test_no"] != number
    assert PARAMS == original
    assert trial_values(PARAMS, LEGACY)["sample_no"] == "0"

@pytest.mark.parametrize("number", ["AX-TEST", "123", "E-0123456789abcdef", "a" * 30])
def test_existing_compatible_number_is_not_renamed(number):
    assert trial_values(PARAMS, number)["test_no"] == number

@pytest.mark.parametrize("number", ["", "../123", "a" * 81, "abc def"])
def test_invalid_identity_is_not_disguised_as_hash(number):
    with pytest.raises(ValueError):
        trial_values(PARAMS, number)

def test_unrelated_run_session_and_event_formats_are_preserved():
    assert re.fullmatch(r"[0-9]{8}_[0-9]{6}_KST_planning_[0-9a-f]{8}", ids.make_run_id())
    assert re.fullmatch(r"[0-9]{8}_[0-9]{6}_KST_planning_[0-9a-f]{8}", ids.make_planning_session_id())
    assert re.fullmatch(r"evt-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{4}", ids.make_event_id())
