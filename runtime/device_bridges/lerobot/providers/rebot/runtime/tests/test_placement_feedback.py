"""Placement diagnostics use existing feedback, never gate or replan motion."""
from types import SimpleNamespace as NS
import numpy as np
import pytest


def test_release_height_distinguishes_command_and_measured_tcp():
    from placement_feedback import placement_height
    target=np.eye(4);target[2,3]=.1105
    actual=target.copy();actual[2,3]+=.004
    result=placement_height(target,actual,np.eye(4),[.05]*3,.085)
    assert result['planned_bottom_gap_mm']==pytest.approx(.5)
    assert result['measured_fk_bottom_gap_mm']==pytest.approx(4.5)
    assert result['tcp_error_mm']==pytest.approx([0,0,4])


def test_missing_diagnostic_feedback_never_prevents_release():
    from placement_feedback import log_placement_feedback
    logs=[];n=NS(log=lambda event,**data:logs.append((event,data)))
    log_placement_feedback(n,'place',None,None,None,None,None)
    assert logs[0][0]=='PLACEMENT_FEEDBACK_UNAVAILABLE'


@pytest.mark.parametrize('side',['left','right'])
def test_existing_feedback_is_logged_without_additional_io(side):
    from pathlib import Path
    from xml.etree import ElementTree
    from rebot_vr_mock.model import build_model
    from rebot_vr_mock.grasp_geometry import fk
    from placement_feedback import log_placement_feedback
    root=Path(__file__).resolve().parents[1]
    model=ElementTree.fromstring(build_model(root/'src/rebot_vr_mock/vendor')[0])
    joints={f'{side}_joint{i}':0. for i in range(1,7)}
    actual=fk(model,joints)[side+'_tcp'];target=actual.copy();target[2,3]-=.004
    logs=[];n=NS(side=side,model=model,log=lambda event,**data:logs.append((event,data)))
    log_placement_feedback(n,'place',({'timestamp':123.},joints),target,np.eye(4),[.05]*3,0.)
    event,data=logs[0]
    assert event=='PLACEMENT_FEEDBACK'
    assert data['measured_joints']==joints and data['feedback_timestamp']==123.
    assert data['tcp_error_mm']==pytest.approx([0,0,4])
