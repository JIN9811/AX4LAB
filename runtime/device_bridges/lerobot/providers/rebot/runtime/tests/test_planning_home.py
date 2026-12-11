from copy import deepcopy
from pathlib import Path
import xml.etree.ElementTree as ET
import pytest
from rebot_vr_mock.model import build_model
from rebot_vr_mock.moveit_config import load_moveit_config
from rebot_vr_mock.planning_home import measured_home_planning, START_ANGLE_TOLERANCE_RAD


def test_transit_clearance_is_disabled_with_existing_endpoint_transition():
    share=Path(__file__).parents[1]/'src/rebot_vr_mock'
    _,srdf=build_model(share/'vendor')
    original=load_moveit_config(share/'config/seeed')
    _,config=measured_home_planning(srdf,original)
    assert original['ompl']['planning_plugins']==['ompl_interface/OMPLPlanner']
    assert config['ompl']['planning_plugins']==['rebot_pinocchio_kinematics/ClearanceOMPLPlanner']
    assert config['planning_transit_clearance_m']==0.0
    assert config['planning_clearance_transition_rad']==.15
    assert config['planning_clearance_transition_m']==.05


def test_bimanual_paths_have_explicit_sampling_and_small_timing_deviation():
    share=Path(__file__).parents[1]/'src/rebot_vr_mock'
    _,srdf=build_model(share/'vendor')
    _,config=measured_home_planning(srdf,load_moveit_config(share/'config/seeed'))
    ompl=config['ompl']
    assert ompl['both_arms']['default_planner_config']=='RRTConnect'
    assert ompl['both_arms']['planner_configs']==['RRTConnect']
    assert ompl['both_arms']['longest_valid_segment_fraction']==.001
    assert ompl['totg']['path_tolerance']==.001


def test_home_exemptions_are_opt_in_and_coupled_to_validation():
    share = Path(__file__).parents[1] / 'src/rebot_vr_mock'
    _, original = build_model(share / 'vendor')
    config = load_moveit_config(share / 'config/seeed')
    before = deepcopy(config)
    srdf, configured = measured_home_planning(original, config)
    assert config == before
    for side in ('left', 'right'):
        query = f"disable_collisions[@link1='{side}_link2'][@link2='{side}_link5']"
        assert ET.fromstring(original).find(query) is None
        assert ET.fromstring(srdf).find(query) is not None
    responses = configured['ompl']['response_adapters']
    assert responses.index('rebot_pinocchio_kinematics/HomeContactValidation') < responses.index('default_planning_response_adapters/DisplayMotionPath')
    assert 'default_planning_response_adapters/ValidateSolution' in responses
    assert 'default_planning_request_adapters/CheckStartStateCollision' in configured['ompl']['request_adapters']

def test_recovery_model_extends_only_observed_start_and_records_official_limits():
 from rebot_vr_mock.planning_home import recovery_planning_model
 share = Path(__file__).parents[1] / 'src/rebot_vr_mock'
 original,_=build_model(share/'vendor')
 raw={s:[0.,0.,0.,0.,0.,0.,0.] for s in ('left','right')};raw['right'][1]=-.028
 updated,params=recovery_planning_model(original,raw)
 assert float(ET.fromstring(updated).find("joint[@name='right_joint2']/limit").get('lower'))==pytest.approx(-.028-START_ANGLE_TOLERANCE_RAD)
 assert float(ET.fromstring(original).find("joint[@name='right_joint2']/limit").get('lower'))==0.
 assert params['planning_recovery_joint_names']==['left_joint2','left_joint3','right_joint2','right_joint3']
 assert params['planning_recovery_lower']==[0.]*len(params['planning_recovery_joint_names'])


def test_startup_encoder_jitter_does_not_require_a_second_model_restart():
 from rebot_vr_mock.planning_home import recovery_planning_model
 from rebot_vr_mock.planning_model_state import check_held_bounds
 share=Path(__file__).parents[1]/'src/rebot_vr_mock'
 original,_=build_model(share/'vendor')
 raw={s:[0.]*7 for s in ('left','right')};raw['left'][1]=-.00017044279957190156
 updated,params=recovery_planning_model(original,raw)
 targets={f'{s}_joint{i}':raw[s][i-1] for s in raw for i in range(1,7)}
 targets['left_joint2']=-.0002130932261934504
 assert check_held_bounds(updated,targets)['valid']
 assert params['planning_recovery_lower']==[0.]*len(params['planning_recovery_joint_names'])
 raw['left'][1]=-.0498
 updated,_=recovery_planning_model(original,raw)
 assert float(ET.fromstring(updated).find("joint[@name='left_joint2']/limit").get('lower'))>=-.05


@pytest.mark.parametrize('arm',['left','right'])
@pytest.mark.parametrize('edge',['lower','upper'])
@pytest.mark.parametrize('offset_degrees',[0.,.0355,.0999,.1])
def test_session_model_accepts_encoder_jitter_up_to_point_one_degree(arm,edge,offset_degrees):
 import math
 from rebot_vr_mock.planning_home import recovery_planning_model
 from rebot_vr_mock.planning_model_state import check_held_bounds
 share=Path(__file__).parents[1]/'src/rebot_vr_mock'
 original,_=build_model(share/'vendor');xml=ET.fromstring(original)
 joint=f'{arm}_joint2';limit=xml.find(f"joint[@name='{joint}']/limit")
 bound=float(limit.get(edge));sign=-1 if edge=='lower' else 1
 raw={s:[0.]*7 for s in ('left','right')};raw[arm][1]=bound
 updated,params=recovery_planning_model(original,raw)
 targets={f'{s}_joint{i}':raw[s][i-1] for s in raw for i in range(1,7)}
 targets[joint]=bound+sign*math.radians(offset_degrees)
 assert check_held_bounds(updated,targets)['valid']
 targets[joint]=bound+sign*math.radians(.1001)
 assert not check_held_bounds(updated,targets)['valid']
 assert joint in params['planning_recovery_joint_names']
 # The runtime planner uses this same URDF; passing is not just a Python skip.
 actual_limit=ET.fromstring(updated).find(f"joint[@name='{joint}']/limit")
 assert float(actual_limit.get('lower'))<=bound+sign*math.radians(.1)<=float(actual_limit.get('upper'))
 assert float(xml.find(f"joint[@name='{joint}']/limit").get(edge))==bound
