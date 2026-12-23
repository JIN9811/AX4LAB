import pytest
from rebot_vr_mock.hardware_vr_gate import HardwareVRGate

def ready():
 g=HardwareVRGate();g.feedback((0.,.01,.01,0.,0.,0.),10.);g.input(False,True,10.,10.);g.enable(10.);return g

def test_enable_requires_fresh_released_controller():
 g=HardwareVRGate();g.feedback((0.,)*6,10.)
 with pytest.raises(ValueError):g.enable(10.)
 g.input(True,True,10.,10.)
 with pytest.raises(ValueError):g.enable(10.)

def test_input_loss_cannot_be_hidden_by_new_ik():
 g=ready();g.input(True,True,10.01,10.01);g.ik((.02,.01,.01,0.,0.,0.),10.02)
 g.feedback((0.,.01,.01,0.,0.,0.),10.03)
 assert g.goal(10.03)[0]==.02
 g.feedback((0.,.01,.01,0.,0.,0.),10.25);g.ik((.02,.01,.01,0.,0.,0.),10.25)
 assert g.goal(10.25) is None
 g.input(True,True,10.26,10.26);g.ik((.02,.01,.01,0.,0.,0.),10.26)
 assert g.goal(10.26) is None
 g.input(False,True,10.27,10.27);g.input(True,True,10.28,10.28)
 assert g.goal(10.28) is None
 g.ik((.02,.01,.01,0.,0.,0.),10.29)
 assert g.goal(10.29)[0]==.02

def test_stale_feedback_and_invalid_goal_reject():
 g=ready();g.input(True,True,10.01,10.01)
 with pytest.raises(ValueError):g.ik((0.,-.01,0.,0.,0.,0.),10.02)
 with pytest.raises(RuntimeError):g.goal(10.2)

def test_preclutch_result_rejected_and_hold_clears_target():
 g=ready();g.ik((.02,.01,.01,0.,0.,0.),10.)
 g.input(True,True,10.01,10.01);assert g.goal(10.01) is None
 g.ik((.02,.01,.01,0.,0.,0.),10.02);assert g.goal(10.02) is not None
 g.hold();assert g.goal(10.02) is None
