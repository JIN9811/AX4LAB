import pytest
from rebot_vr_mock.planning_model_state import check_held_bounds

def model(lower=0.):
 return '<robot name="x">'+''.join(f'<joint name="{s}_joint{i}" type="revolute"><limit lower="{lower}" upper="3"/></joint>' for s in ('left','right') for i in range(1,7))+'</robot>'

def target():return {f'{s}_joint{i}':.1 for s in ('left','right') for i in range(1,7)}

def test_reset_hold_outside_old_model_needs_refresh():
 q=target();q['left_joint2']=-.003
 r=check_held_bounds(model(),q)
 assert not r['valid'] and r['refresh_required'];assert r['joints'][0]['name']=='left_joint2'
 assert check_held_bounds(model(-.003),q)['valid']

def test_valid_hold_does_not_restart():
 assert check_held_bounds(model(),target())==dict(valid=True,refresh_required=False,joints=[])

@pytest.mark.parametrize('bad',[{},dict(target(),left_joint1=float('nan'))])
def test_missing_or_invalid_feedback_is_not_a_refresh_request(bad):
 with pytest.raises(ValueError):check_held_bounds(model(),bad)
