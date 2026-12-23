import json
from types import SimpleNamespace
from reorient_planner import VirtualPlanner

def test_stage_log_preserves_stage_name(tmp_path):
    p=SimpleNamespace(output=tmp_path)
    VirtualPlanner.event(p,'stage',name='pick_pre',points=3)
    row=json.loads((tmp_path/'events.jsonl').read_text())
    assert row['event']=='stage' and row['name']=='pick_pre'

def test_identical_joint_goal_needs_no_new_trajectory():
    import numpy as np
    calls=[]
    p=SimpleNamespace(q={'right_joint1':.2},validity=lambda:True,event=lambda *a,**k:calls.append(a))
    VirtualPlanner.motion(p,'right',np.eye(4),'already_there',joint_goal={'right_joint1':.2})
    assert calls==[('stationary_goal',)]

def test_transfer_cannot_skip_receiver_close_stage():
    import pytest
    p=SimpleNamespace(holder='right',stages=[])
    with pytest.raises(RuntimeError,match='receiver-close'):VirtualPlanner.transfer(p,'left')
    assert p.holder=='right'
