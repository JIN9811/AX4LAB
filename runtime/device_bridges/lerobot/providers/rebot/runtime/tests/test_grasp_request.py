"""Actual ROS message serialization without a planner or motor connection."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pytest
from rclpy.serialization import serialize_message

spec=importlib.util.spec_from_file_location('grasp_preview',Path(__file__).parents[1]/'tools/grasp_planning_preview.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

@pytest.mark.parametrize('side',['left','right'])
def test_candidate_routes_to_correct_arm_and_serializes(side):
    calls=[]
    def send(req):
        calls.append(req);assert serialize_message(req)
        return SimpleNamespace(add_done_callback=lambda f:None)
    g=np.r_[.9,.04,.02,.03,np.eye(3).ravel(),[.1,.2,.3],-1]
    node=SimpleNamespace(busy=False,data={side:({'joints':{side+'_joint1':0.}},None,np.array([g]),np.eye(4))},
        last_joints={side+'_joint1':0.},client=SimpleNamespace(service_is_ready=lambda:True,call_async=send))
    assert module.Preview.plan(node,side,0,True)
    req=calls[0].motion_plan_request
    assert req.group_name==side+'_arm'
    assert req.goal_constraints[0].position_constraints[0].link_name==side+'_tcp'
    assert req.start_state.is_diff and req.pipeline_id=='ompl'
    assert req.goal_constraints[0].position_constraints[0].constraint_region.primitive_poses[0].position.x==pytest.approx(.02)

def test_moved_snapshot_cannot_plan():
    node=SimpleNamespace(busy=False,data={'left':({'joints':{'left_joint1':0.}},None,np.zeros((1,17)),np.eye(4))},
        last_joints={'left_joint1':.1},client=SimpleNamespace(service_is_ready=lambda:True),
        get_logger=lambda:SimpleNamespace(error=lambda text:None))
    assert module.Preview.plan(node,'left',0,True) is False
