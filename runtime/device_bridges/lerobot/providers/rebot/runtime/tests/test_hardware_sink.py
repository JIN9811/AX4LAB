from rebot_vr_mock.gripper_width import open_position
import math
import pytest
from rebot_vr_mock.hardware_sink import OutputLease, canonical_gripper

def frame():
 return {s:[0.,.1,.1,0.,0.,0.,.025] for s in ('left','right')}

def test_same_joint_targets_no_second_hand_swap():
 gate=OutputLease();gate.status('HOLD',{'left':False,'right':False},1.)
 q=frame();q['left'][0]=.3;q['right'][0]=-.4
 gate.reference(q,1.01);gate.status('TELEOP',{'left':True,'right':False},1.02)
 assert gate.goal('left',1.03)[:6]==tuple(q['left'][:6])
 assert gate.goal('right',1.03) is None
 assert gate.goal('left',1.03)[6]==pytest.approx(open_position('left')/2)

def test_stale_reference_status_release_and_no_auto_activation():
 gate=OutputLease();gate.reference(frame(),1.)
 gate.status('TELEOP',{'left':True,'right':True},1.)
 assert not gate.ready_to_enable
 gate.status('HOLD',{'left':False,'right':False},1.01)
 gate.status('TELEOP',{'left':True,'right':True},1.02)
 assert gate.ready_to_enable
 assert gate.goal('left',1.11) is None
 gate.reference(frame(),1.12)
 assert gate.goal('left',1.13) is not None
 gate.status('TELEOP',{'left':False,'right':True},1.14)
 assert gate.goal('left',1.15) is None
 assert gate.goal('right',1.6) is None

def test_gripper_encoder_turn_representation():
 assert canonical_gripper(-1.6015)==pytest.approx(-1.6015)
 assert canonical_gripper(4.6815)==pytest.approx(4.6815)
 assert canonical_gripper(0.)==0.
 with pytest.raises(ValueError):canonical_gripper(float('nan'))

def test_closed_gripper_negative_feedback_is_not_a_full_turn_open():
 for position in (-.027, -.102):
  assert canonical_gripper(position)==pytest.approx(position)
  assert canonical_gripper(position+2*math.pi)==pytest.approx(position+2*math.pi)

def test_closed_full_turn_is_not_aliased_to_the_open_end():
 opened=canonical_gripper(math.radians(-15.236))
 closed=canonical_gripper(math.radians(-368.868))
 assert math.degrees(opened-closed)==pytest.approx(353.632)

def test_outside_limit_can_only_recover_inward_without_changing_default_gate():
 from rebot_vr_mock.hardware_sink import recovery_step
 assert recovery_step([-.028],[ -.02],[(0.,3.14)])
 assert recovery_step([-.028],[ -.028],[(0.,3.14)])
 assert not recovery_step([-.028],[-.03],[(0.,3.14)])
 assert recovery_step([-.02],[.01],[(0.,3.14)])
 assert not recovery_step([.01],[-.001],[(0.,3.14)])
 assert recovery_step([3.16],[3.15],[(0.,3.14)])
 assert not recovery_step([3.16],[3.17],[(0.,3.14)])
 q=frame();q['right'][1]=-.02
 with pytest.raises(ValueError):OutputLease().reference(q,1.)
 held={s:list(v[:6]) for s,v in q.items()};held['right'][1]=-.028
 gate=OutputLease();gate.reference(q,1.,recovery_from=held)
 assert gate.values['right'][1]==-.02
 q['right'][1]=-.03
 with pytest.raises(ValueError):gate.reference(q,1.1,recovery_from=held)

def test_inactive_outside_arm_does_not_discard_active_arm_goal():
 gate=OutputLease();q=frame();q['right'][1]=-.028080357238650322
 held={s:list(v[:6]) for s,v in q.items()};held['right'][1]=-.02782469429075718
 gate.reference(q,1.,recovery_from=held,active_sides={'left'})
 assert gate.values['left'][:6]==tuple(q['left'][:6])
 assert 'right' not in gate.values
 # The same farther-out target remains rejected when that arm is executing.
 with pytest.raises(ValueError):
  gate.reference(q,1.1,recovery_from=held,active_sides={'right'})

def test_planning_roundoff_is_snapped_inward_before_strict_output_check():
 from rebot_vr_mock.hardware_sink import recovery_step
 gate=OutputLease();q=frame();held={s:list(v[:6]) for s,v in q.items()}
 held['right'][1]=-.030707882200;q['right'][1]=-.030707886359
 held['left'][1]=.000003843645;q['left'][1]=-.000014435594
 gate.reference(q,1.,recovery_from=held)
 assert gate.values['right'][1]==held['right'][1]
 assert gate.values['left'][1]==0.
 assert recovery_step(held['right'],gate.values['right'][:6])
 assert recovery_step(held['left'],gate.values['left'][:6])
 assert q['left'][1]==-.000014435594  # input untouched


def test_numeric_correction_never_accumulates_outward_motion():
 gate=OutputLease();q=frame();held={s:list(v[:6]) for s,v in q.items()};held['right'][1]=-.03
 for i in range(1000):
  q['right'][1]=held['right'][1]-.00001
  gate.reference(q,float(i),recovery_from=held)
  held['right']=list(gate.values['right'][:6])
 assert held['right'][1]==-.03
 q['right'][1]=-.0302
 with pytest.raises(ValueError):gate.reference(q,1001.,recovery_from=held)


def test_numeric_correction_does_not_change_nonplanning_gate():
 q=frame();q['left'][1]=-.00001
 with pytest.raises(ValueError):OutputLease().reference(q,1.)
