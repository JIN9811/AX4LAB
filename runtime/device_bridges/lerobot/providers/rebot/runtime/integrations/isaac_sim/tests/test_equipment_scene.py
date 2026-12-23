"""Run in the ROS75 container; no physical node is constructed."""
import sys
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pytest

pytest.importorskip('moveit_msgs')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from equipment_scene import scale_scene
from grasp_support_scene import validate_support_scene
from scale_scene import has_table_support


def test_frozen_scale_preserves_native_cylinder_and_clearance_contract():
    from moveit_msgs.msg import AllowedCollisionMatrix
    transform=np.array([[0.,-1.,0.,.7],[1.,0.,0.,-.1],[0.,0.,1.,.192],[0.,0.,0.,1.]])
    snapshot={'entities':[{'id':'scale','world_transform':transform.tolist()}]}
    scene=scale_scene(snapshot,AllowedCollisionMatrix())
    center=transform@np.array([.043,0.,.083,1.])
    region=SimpleNamespace(surface='scale_pan',x=center[0],y=center[1],z=center[2],size=.13,depth=.13)
    validate_support_scene(scene,region)
    assert has_table_support(scene.allowed_collision_matrix)
    assert {o.id for o in scene.world.collision_objects}=={'cas_scale_body','cas_scale_pan','cas_scale_robot_clearance'}


def test_removed_specimen_contact_is_restored_without_relaxing_robot_or_pan():
    from moveit_msgs.msg import AllowedCollisionMatrix, AllowedCollisionEntry
    from equipment_scene import scale_contact_repair
    # MoveIt removes an object's ACM row when the previous specimen is deleted.
    names=['cas_scale_robot_clearance','cas_scale_pan','right_link6','unrelated_a','unrelated_b']
    acm=AllowedCollisionMatrix(entry_names=names,
        entry_values=[AllowedCollisionEntry(enabled=[False]*len(names)) for _ in names])
    acm.entry_values[3].enabled[4]=acm.entry_values[4].enabled[3]=True
    repair=scale_contact_repair(acm)
    assert repair is not None and repair.is_diff and repair.robot_state.is_diff
    assert not repair.world.collision_objects and not repair.robot_state.attached_collision_objects
    assert 'grasp_search_specimen' not in acm.entry_names
    fixed=repair.allowed_collision_matrix
    def allowed(a,b):return fixed.entry_values[fixed.entry_names.index(a)].enabled[fixed.entry_names.index(b)]
    assert allowed('cas_scale_robot_clearance','grasp_search_specimen')
    assert not allowed('cas_scale_pan','grasp_search_specimen')
    assert not allowed('cas_scale_robot_clearance','right_link6')
    assert allowed('unrelated_a','unrelated_b')
    assert scale_contact_repair(fixed) is None
