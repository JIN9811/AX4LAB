import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'tools'))


def test_measurement_happens_after_release_withdrawal_and_before_regrasp():
    from mtc_weigh_transfer import execute_weigh_steps
    events=[]
    steps=[{'target':'scale_place'}, {'target':'scale_open'}, {'action':'scale_detach'},
           {'target':'scale_retreat'}, {'operation':'read_weight','timeout_s':12},
           {'action':'scale_allow_contact'}, {'target':'scale_regrasp'}, {'target':'scale_close'},
           {'action':'scale_attach'}, {'target':'scale_lift'}, {'target':'carry'}]
    def read(timeout):
        assert events[-1]==('move','scale_retreat')
        events.append(('weight',12.3))
        return 12.3
    result=execute_weigh_steps(steps,move=lambda target:events.append(('move',target)),
        gripper=lambda opening:events.append(('gripper',opening)) or True,
        scene_action=lambda action:events.append(('scene',action)),read_weight=read)
    assert result==12.3
    assert events.index(('weight',12.3)) < events.index(('move','scale_regrasp'))
    assert events.index(('scene','scale_attach')) < events.index(('move','scale_lift'))


def test_failed_measurement_does_not_regrasp_or_transport():
    from mtc_weigh_transfer import execute_weigh_steps
    events=[]
    def fail(_): raise RuntimeError('No scale response')
    with pytest.raises(RuntimeError,match='No scale response'):
        execute_weigh_steps([{'operation':'read_weight','timeout_s':12},{'target':'scale_regrasp'}],
            move=events.append,gripper=lambda _:True,scene_action=events.append,read_weight=fail)
    assert events==[]


def test_failed_regrasp_does_not_lift():
    from mtc_weigh_transfer import execute_weigh_steps
    events=[]
    with pytest.raises(RuntimeError,match='contact'):
        execute_weigh_steps([{'target':'scale_close'},{'action':'scale_attach'},{'target':'scale_lift'}],
            move=events.append,gripper=lambda _:False,scene_action=events.append,read_weight=lambda _:1.)
    assert events==[]


@pytest.mark.parametrize('transit',['base_transit','home_transit'])
def test_waypoints_dispatch_one_continuous_move_then_keep_gripper_boundary(transit):
    from mtc_weigh_transfer import execute_weigh_steps
    events=[]
    steps=[{'target':x} for x in ['scale_front','scale_carry','scale_hover','scale_place','scale_open','scale_close',transit,'carry','place','open']]
    continuous={start:{'targets':[start,end]} for start,end in [('scale_front','scale_carry'),(transit,'carry')]}
    execute_weigh_steps(steps,move=lambda target:events.append(target),gripper=lambda opening:events.append('open' if opening else 'close') or True,scene_action=lambda _:None,read_weight=lambda _:None,continuous=continuous)
    assert events==['scale_front','scale_hover','scale_place','open','close',transit,'place','open']


def test_scale_exit_home_carry_sends_one_motion_without_opening_or_waiting_at_home():
    from mtc_weigh_transfer import execute_weigh_steps
    events=[]
    targets=['scale_lift','base_transit','home_transit','carry','place','open']
    execute_weigh_steps([{'target':target} for target in targets],move=lambda x:events.append(('move',x)),
        gripper=lambda opening:events.append(('gripper',opening)) or True,scene_action=lambda x:events.append(('scene',x)),
        read_weight=lambda _:events.append(('weight',)),
        continuous={'base_transit':{'targets':['base_transit','home_transit','carry']}})
    assert events==[('move','scale_lift'),('move','base_transit'),('move','place'),('gripper',True)]
