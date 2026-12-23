import math
import pytest
from rebot_vr_mock.base_probe import target_at, validate_feedback

def test_bounded_return_and_speed():
    values=[target_at(i*.02, -.04) for i in range(1201)]
    assert values[0]==pytest.approx(-.04)
    assert max(values)==pytest.approx(-.04+math.pi/6)
    assert values[-1]==pytest.approx(-.04)
    assert max(abs(b-a)/.02 for a,b in zip(values,values[1:])) <= math.radians(3)+1e-9

@pytest.mark.parametrize('q,target,age,fault',[(0,0,.2,0),(float('nan'),0,.01,0),(.7,.5,.01,0),(0,.2,.01,0),(0,0,.01,1)])
def test_abort_bad_feedback(q,target,age,fault):
    with pytest.raises(RuntimeError): validate_feedback(q,target,0,age,fault)

def test_accept_fresh_near_target():
    validate_feedback(.1,.11,0,.02,0)


def test_probe_requires_exactly_one_explicit_arm():
    from rebot_vr_mock.base_probe import parse_probe_args
    args=parse_probe_args(['--execute-right-30-return','--output','result.json'])
    assert args.side=='right'
    assert parse_probe_args(['--execute-left-30-return','--output','r.json']).side=='left'
    with pytest.raises(SystemExit):parse_probe_args(['--output','r.json'])
    with pytest.raises(SystemExit):parse_probe_args(['--execute-left-30-return','--execute-right-30-return','--output','r.json'])
