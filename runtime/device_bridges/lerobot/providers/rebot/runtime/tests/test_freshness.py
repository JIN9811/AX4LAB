import pytest
from rebot_vr_mock.control import source_monotonic_time, command_current


def test_stale_transform_is_rejected_even_when_joint_feedback_is_fresh():
    with pytest.raises(ValueError,match='stale'):
        source_monotonic_time(10.0,10.101,20.101,0.1)


def test_receipt_does_not_extend_old_command_lifetime():
    source = source_monotonic_time(10.0,10.09,20.09,0.1)
    assert source == pytest.approx(20.0)
    assert command_current(source,19.99,20.095)
    assert not command_current(source,19.99,20.101)


def test_delayed_pre_clutch_command_is_rejected():
    source = source_monotonic_time(10.0,10.09,20.09,0.1)
    assert not command_current(source,20.05,20.09)


def test_nonfinite_and_future_timestamps_are_rejected():
    for source in [float('nan'),float('inf'),11.0]:
        with pytest.raises(ValueError):
            source_monotonic_time(source,10.0,20.0,0.1)
