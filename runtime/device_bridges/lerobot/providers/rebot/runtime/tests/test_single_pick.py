import pytest
from rebot_vr_mock.single_pick import run_single_pick
class Ops:
 def __init__(self,contact=True):self.calls=[];self.contact=contact
 def observe(self):self.calls.append('observe')
 def capture(self):self.calls.append('capture')
 def prepare(self):self.calls.append('prepare')
 def select(self):self.calls.append('select');return 'verified_plan'
 def open(self):self.calls.append('open')
 def approach(self,p):assert p=='verified_plan';self.calls.append('approach')
 def close(self):self.calls.append('close');return self.contact
 def lift(self,p):self.calls.append('lift')
def test_single_scan_full_sequence():
 o=Ops();run_single_pick(o)
 assert o.calls==['observe','capture','prepare','open','select','approach','close','lift']

def test_attached_object_check_precedes_gripper_open():
 o=Ops()
 def reject():raise RuntimeError('object attached')
 o.prepare=reject
 with pytest.raises(RuntimeError,match='attached'):run_single_pick(o)
 assert o.calls==['observe','capture']

def test_open_failure_never_selects_or_approaches():
 o=Ops()
 def reject():raise RuntimeError('did not open')
 o.open=reject
 with pytest.raises(RuntimeError,match='open'):run_single_pick(o)
 assert o.calls==['observe','capture','prepare']
def test_no_lift_without_contact():
 o=Ops(False)
 with pytest.raises(RuntimeError,match='contact'):run_single_pick(o)
 assert 'lift' not in o.calls

def test_stable_closing_obstruction_requires_dwell_and_nonempty_gap():
 from rebot_vr_mock.single_pick import ClosureEvidence
 c=ClosureEvidence()
 assert not c.update(1.,0.)
 assert not c.update(1.01,.3)
 assert c.update(1.005,.6)
 c=ClosureEvidence()
 assert not c.update(.05,0.)
 assert not c.update(.05,1.)

def test_moving_gripper_and_feedback_gap_reset_evidence():
 from rebot_vr_mock.single_pick import ClosureEvidence
 c=ClosureEvidence()
 assert not c.update(2.,0.)
 assert not c.update(1.8,.3)
 assert not c.update(1.6,.6)
 assert not c.update(1.6,1.5)


def test_duplicate_and_nonfinite_feedback_do_not_confirm_contact():
 from rebot_vr_mock.single_pick import ClosureEvidence
 c=ClosureEvidence()
 assert not c.update(1.,0.)
 for _ in range(100):assert not c.update(1.,0.)
 assert not c.update(float('nan'),.3)
 assert not c.update(1.,.6)
 assert not c.update(1.,.9)
 assert c.update(1.,1.2)
