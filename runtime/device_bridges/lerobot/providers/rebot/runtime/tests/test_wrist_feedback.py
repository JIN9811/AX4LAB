import math
import time
from types import SimpleNamespace as NS

import pytest
from wrist_feedback import (ADAPTER_SERIALS, SIDE_SCHEMA, optical_estimate, idle_sample,
                            travel_profile, WristEvidence)


def make_state(side):
    zero, span = travel_profile(side)
    native = zero + span - math.tau
    return dict(pid=101, timestamp=100., side_schema=SIDE_SCHEMA, adapter_serials=ADAPTER_SERIALS,
                controller_running=True, enabled=False, recovery=dict(busy=False), tracking={side:False},
                local_trajectory=False, feedback_errors={side:'Gripper encoder turn unresolved'},
                gripper_coordinates={side:dict(zero_native_rad=zero,open_travel_rad=span,native_rad=native)})


@pytest.mark.parametrize("side", ["left","right"])
def test_multi_turn_measured_opening_is_diagnostic_only(side):
    state=make_state(side)
    pid, native=idle_sample(state,side,100.1)
    obs=[(10.,99.,native),(10.6,100.,native),(11.2,98.,native)]
    result=optical_estimate(side,obs)
    assert result['estimate_deg']==pytest.approx(math.degrees(travel_profile(side)[1]),abs=.01)
    assert result['gap_mm']==99 and result['diagnostic_only']
    assert not set(result).intersection({'target','measured','raw','opening_rad','enabled','ready'})


@pytest.mark.parametrize('change', [dict(enabled=True),dict(local_trajectory=True),dict(timestamp=98.),
                                    dict(side_schema='legacy'),dict(adapter_serials={}),dict(feedback_errors={}),
                                    dict(tracking=dict(left=True)),dict(recovery=dict(busy=True))])
def test_observation_only_on_idle_matching_owner(change):
    assert idle_sample(dict(make_state('left'), **change),'left',100.1) is None


@pytest.mark.parametrize('last', [(10.,99.,-.052),(14.,99.,-.052),(11.,float('nan'),-.052),
                                  (11.,95.,-.052),(11.,99.,-.06),(11.,99.,float('nan'))])
def test_reject_disagreeing_samples(last):
    assert optical_estimate('left',[(10.,100.,-.052),(10.5,100.,-.052),last]) is None


def test_missing_or_inconsistent_depth_does_not_establish_a_turn():
    assert optical_estimate('left',[]) is None
    assert optical_estimate('left',[(i,65.,-.052) for i in range(3)]) is None
