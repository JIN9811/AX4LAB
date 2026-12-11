import pytest
from types import SimpleNamespace as NS
from rebot_vr_mock.mtc_repeat import cycle_solution, RepeatClock

def segment(names, a, b):
    return NS(trajectory=NS(joint_trajectory=NS(joint_names=names, points=[NS(positions=a),NS(positions=b)])))

def test_cycle_drops_only_approach_and_preserves_closed_loop():
    s=NS(task_id='repeat',sub_trajectory=[segment(['j'],[0],[1]),segment(['j'],[1],[2]),segment(['j'],[2],[1])],sub_solution=[])
    c=cycle_solution(s)
    assert len(c.sub_trajectory)==2
    assert len(s.sub_trajectory)==3

@pytest.mark.parametrize('rows', [[],[segment(['j'],[0],[1])],
    [segment(['j'],[0],[1]),segment(['j'],[1],[2]),segment(['j'],[2],[3])]])
def test_incomplete_or_unclosed_solution_rejected(rows):
    with pytest.raises(ValueError):cycle_solution(NS(sub_trajectory=rows,sub_solution=[]))

def test_deadline_starts_at_exec_and_stops_at_600():
    c=RepeatClock(100.,600.)
    assert c.remaining(699.9)>0
    assert c.expired(700.) and c.expired(701.)
    assert not c.expired(100.)
