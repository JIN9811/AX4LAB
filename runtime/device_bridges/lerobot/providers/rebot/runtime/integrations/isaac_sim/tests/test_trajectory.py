import math
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pytest

def api():
    path=Path(__file__).resolve().parents[1]/'trajectory.py'
    assert path.exists(), 'Physics execution trajectory contract is missing'
    from trajectory import Path as Trajectory
    return Trajectory

def test_midpoint_and_final_hold():
    p=api()(['j'],[(0,[0],[]),(2,[1],[])],{'j':(-2,2)}, {'j':0})
    assert p.sample(1)==([.5],[.5])
    assert p.sample(3)==([1],[0.])

def test_velocity_aware_interpolation():
    p=api()(['j'],[(0,[0],[0]),(2,[1],[0])],{'j':(-2,2)}, {'j':0})
    q,v=p.sample(.5)
    assert q[0]==pytest.approx(.15625)
    assert v[0]==pytest.approx(.5625)

@pytest.mark.parametrize('points', [[(1,[float('nan')],[])],[(1,[3],[])],[(1,[0],[]),(1,[1],[])],[(1,[0,1],[])]])
def test_invalid_goals_rejected(points):
    with pytest.raises(ValueError):api()(['j'],points,{'j':(-2,2)},{'j':0})

def test_unknown_joint_rejected():
    with pytest.raises(ValueError):api()(['other'],[(1,[0],[])],{'j':(-2,2)},{'j':0})

def test_late_first_point_blends_from_measured():
    p=api()(['j'],[(2,[1],[])],{'j':(-2,2)},{'j':0})
    assert p.sample(0)[0]==[0]
    assert p.sample(1)[0]==[.5]

def test_cubic_overshoot_rejected():
    with pytest.raises(ValueError):api()(['j'],[(0,[0],[10]),(1,[0],[-10])],{'j':(-1,1)},{'j':0})
