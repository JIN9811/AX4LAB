"""Offline checks. No ROS node, scene publication, or hardware dispatch."""
import numpy as np
import pytest
from moveit_msgs.msg import PlanningScene, CollisionObject
from shape_msgs.msg import SolidPrimitive
from geometry_msgs.msg import Pose
from platen_observation_review import observation_diff, verify_update, TARGET

def example():
    scene = PlanningScene()
    item = CollisionObject(id=TARGET)
    item.header.frame_id = 'world'
    item.pose.orientation.w = 1.
    pos = Pose()
    pos.position.x, pos.position.y, pos.position.z = -.3, .01, .1
    pos.orientation.w = 1.
    item.primitive_poses = [pos]
    item.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[.01,.02,.03])]
    scene.world.collision_objects = [item, CollisionObject(id='qm100t_fixed')]
    return scene, np.array([[-.305,0.,.085,-.295,.02,.115]])

def test_updates_only_the_exact_observation():
    scene, box = example()
    change, protected = observation_diff(scene,box)
    assert change.is_diff and change.robot_state.is_diff
    assert [(o.id,o.operation) for o in change.world.collision_objects]==[(TARGET,CollisionObject.REMOVE)]
    assert not change.allowed_collision_matrix.entry_names
    with pytest.raises(ValueError):
        verify_update(scene,protected)
    scene.world.collision_objects.pop(0)
    verify_update(scene,protected)
    scene.world.collision_objects.clear()
    with pytest.raises(ValueError):
        verify_update(scene,protected)

@pytest.mark.parametrize("case",["changed","shift","frame","duplicate","payload","bounds","nan","unknown","rotated"])
def test_rejects_uncertain_scenes(case):
    scene, box = example()
    item=scene.world.collision_objects[0]
    if case=='changed':item.primitive_poses[0].position.z+=.0001
    if case=='shift':item.pose.position.x=.01
    if case=='frame':item.header.frame_id='left_tcp'
    if case=='duplicate':scene.world.collision_objects.append(item)
    if case=='payload':scene.world.collision_objects.append(CollisionObject(id='grasp_search_specimen'))
    if case=='bounds':box[0,5]+=.0001
    if case=='nan':box[0,0]=np.nan
    if case=='unknown':item.id='qm100t_crosshead'
    if case=='rotated':item.primitive_poses[0].orientation.y=.5
    with pytest.raises(ValueError):observation_diff(scene,box)
