from types import SimpleNamespace as N
import numpy as np
from ax4lab_scene_bridge import Bridge
from moveit_msgs.msg import CollisionObject
from shape_msgs.msg import Mesh

def layout(left=.1,right=.2):
    return {'entities':[dict(id=side,asset='printer',world_transform=np.eye(4).tolist(),bed_offset_m=offset)
                        for side,offset in [('left',left),('right',right)]]}

def node():
    return N(index={'printer':[{'group':'fixed','key':'frame'},{'group':'bed_z','key':'bed'}]},
             current_ids=set(),geometry=lambda key:Mesh(),applied_poses={})

def test_first_add_has_mesh_then_only_changed_bed_pose_is_sent():
    n=node();scene,_,ids=Bridge.build(n,layout())
    assert len(scene.world.collision_objects)==4
    assert all(o.operation==CollisionObject.ADD and len(o.meshes)==1 for o in scene.world.collision_objects)
    n.current_ids=ids;n.applied_poses={o.id:o.pose for o in scene.world.collision_objects}
    scene,markers,ids2=Bridge.build(n,layout(.12),bed_only=True)
    assert ids2==ids and not markers.markers
    assert len(scene.world.collision_objects)==1
    obj=scene.world.collision_objects[0]
    assert obj.id=='ax4lab_left_bed_z' and obj.operation==CollisionObject.MOVE
    assert not obj.meshes and obj.pose.position.z==.12
    n.applied_poses[obj.id]=obj.pose
    assert not Bridge.build(n,layout(.12),bed_only=True)[0].world.collision_objects

def test_missing_bed_is_added_back_with_geometry():
    n=node();n.current_ids={'ax4lab_left_fixed','ax4lab_right_fixed','ax4lab_right_bed_z'}
    scene,_,_=Bridge.build(n,layout(),bed_only=True)
    left=next(o for o in scene.world.collision_objects if o.id=='ax4lab_left_bed_z')
    assert left.operation==CollisionObject.ADD and left.meshes
