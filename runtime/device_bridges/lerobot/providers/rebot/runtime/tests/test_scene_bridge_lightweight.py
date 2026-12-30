from types import SimpleNamespace as N
import numpy as np
from ax4lab_scene_bridge import Bridge, add_collision_geometry
from geometry_msgs.msg import Point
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

def test_changed_frame_is_replaced_while_existing_bed_only_moves(tmp_path,monkeypatch):
    import json
    import ax4lab_scene_bridge
    n=node()
    n.current_ids=Bridge.build(n,layout())[2]
    n.meshes={'frame':Mesh(), 'bed':Mesh()}
    monkeypatch.setattr(ax4lab_scene_bridge,'ASSETS',tmp_path)
    index={'printer':[{'group':'fixed','key':'new-frame'},{'group':'bed_z','key':'bed'}]}
    (tmp_path/'index.json').write_text(json.dumps(index))
    Bridge.refresh_assets(n,layout())
    assert set(n.meshes)=={'bed'}
    scene,markers,_=Bridge.build(n,layout())
    for obj in scene.world.collision_objects:
        assert obj.operation==(CollisionObject.ADD if obj.id.endswith('_fixed') else CollisionObject.MOVE)
    assert 'new-frame.dae' in markers.markers[0].mesh_resource

def test_box_only_proposals_see_the_existing_apron_and_straight_desk_edge():
    for asset,lower,upper,depth in [
        ('foamboard',(-.015,-.45,-.089),(.005,.45,.089),.020),
        ('desk',(-.76,-.31,.73),(.76,.3,.748),.010),
    ]:
        mesh=Mesh(vertices=[Point(x=x,y=y,z=z) for x in (lower[0],upper[0])
                            for y in (lower[1],upper[1]) for z in (lower[2],upper[2])])
        obj=CollisionObject()
        add_collision_geometry(obj,asset,mesh)
        assert bool(obj.meshes)==(asset=='desk')
        assert len(obj.primitives)==len(obj.primitive_poses)==1
        p=obj.primitive_poses[0].position
        center=np.array([p.x,p.y,p.z])
        size=np.array(obj.primitives[0].dimensions)
        np.testing.assert_allclose(center-size/2,lower)
        np.testing.assert_allclose(center+size/2,upper if asset=='foamboard' else (.76,-.30,.748))
        np.testing.assert_allclose(size[0 if asset=='foamboard' else 1],depth)
