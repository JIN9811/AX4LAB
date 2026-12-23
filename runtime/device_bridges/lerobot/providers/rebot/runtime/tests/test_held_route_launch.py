"""Exercise launch parameter normalization without starting ROS processes."""
import importlib.util
import json
from pathlib import Path

import pytest
from launch import LaunchContext
from launch_ros.utilities import evaluate_parameters


@pytest.mark.parametrize('recovery',[
    {},
    {'planning_recovery_joint_names':[], 'planning_recovery_lower':[], 'planning_recovery_upper':[]},
    {'planning_recovery_joint_names':['right_joint2'], 'planning_recovery_lower':[0.0], 'planning_recovery_upper':[3.14]},
])
def test_snapshot_launch_accepts_normal_and_recovery_starts(monkeypatch,recovery):
    path=Path(__file__).resolve().parents[1]/'tools/held_route.launch.py'
    spec=importlib.util.spec_from_file_location('held_route_launch_regression',path)
    launch=importlib.util.module_from_spec(spec);spec.loader.exec_module(launch)
    seed={'description':{'robot_description':'<robot name="test"/>',
                         'robot_description_semantic':'<robot name="test"/>'},'recovery':recovery}
    read=Path.read_text
    monkeypatch.setattr(Path,'read_text',lambda self,*a,**kw:json.dumps(seed) if str(self)=='/results/seed.json' else read(self,*a,**kw))
    monkeypatch.setenv('ROS_DOMAIN_ID','177')
    # The old launch raised TypeError while normalizing the three empty arrays.
    description=launch.generate_launch_description()
    assert len(description.entities)==2
    for node in description.entities:
        evaluated=evaluate_parameters(LaunchContext(),node._Node__parameters)
        if recovery.get('planning_recovery_joint_names') and node is description.entities[-1]:
            values={k:v for part in evaluated for k,v in part.items()}
            assert list(values['planning_recovery_joint_names'])==['right_joint2']
            assert list(values['planning_recovery_lower'])==[0.0]
            assert list(values['planning_recovery_upper'])==[3.14]
