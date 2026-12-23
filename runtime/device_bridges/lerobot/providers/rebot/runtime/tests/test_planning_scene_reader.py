"""Fresh scene state with exact, bounded reuse of large immutable meshes."""
import json
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from moveit_msgs.msg import PlanningScene, CollisionObject, AttachedCollisionObject
from shape_msgs.msg import Mesh
from geometry_msgs.msg import Point
from rclpy.serialization import serialize_message


def fixture_scene(value=.1):
    scene=PlanningScene(robot_model_name='robot')
    scene.world.collision_objects=[CollisionObject(id='printer', meshes=[Mesh(vertices=[Point(x=value)])])]
    scene.robot_state.joint_state.name=['right_joint1']
    scene.robot_state.joint_state.position=[.2]
    return scene


def packet(folder, scene, *, epoch='one', ident=1, include=True):
    mesh=scene.world.collision_objects[0].meshes[0]
    scene.world.collision_objects[0].meshes=[Mesh()]
    (folder/'scene.cdr').write_bytes(serialize_message(scene))
    if include:(folder/f'mesh-{ident}.cdr').write_bytes(serialize_message(mesh))
    (folder/'snapshot.json').write_text(json.dumps(dict(epoch=epoch, meshes=[
        dict(id=ident, scope='world', object=0, mesh=0)])))


def test_current_pose_and_state_with_shared_mesh_then_same_id_geometry_change(tmp_path):
    from planning_scene_reader import SceneReader
    reader=SceneReader();requests=[]
    def request(folder,known):
        requests.append(known)
        scene=fixture_scene(.1 if len(requests)<3 else .4)
        scene.world.collision_objects[0].pose.position.z=float(len(requests))
        scene.robot_state.joint_state.position=[len(requests)*.1]
        packet(folder,scene,ident=1 if len(requests)<3 else 2,include=len(requests)!=2)
    one=reader.read(tmp_path,request)
    two=reader.read(tmp_path,request)
    assert two.world.collision_objects[0].pose.position.z==2.
    assert list(two.robot_state.joint_state.position)==[.2]
    assert one.world.collision_objects[0].meshes[0] is two.world.collision_objects[0].meshes[0]
    assert one.world.collision_objects[0].pose.position.z==1.
    three=reader.read(tmp_path,request)
    assert three.world.collision_objects[0].meshes[0].vertices[0].x==.4
    assert one.world.collision_objects[0].meshes[0].vertices[0].x==.1
    assert requests[1]=={'epoch':'one','known_meshes':[1]}
    assert len(reader.meshes)==1


def test_native_restart_does_not_reuse_old_mesh_id(tmp_path):
    from planning_scene_reader import SceneReader
    reader=SceneReader()
    reader.read(tmp_path,lambda f,k:packet(f,fixture_scene(.1)))
    result=reader.read(tmp_path,lambda f,k:packet(f,fixture_scene(.5),epoch='two'))
    assert result.world.collision_objects[0].meshes[0].vertices[0].x==.5


def test_missing_mesh_is_error_not_stale_fallback(tmp_path):
    from planning_scene_reader import SceneReader
    reader=SceneReader()
    with pytest.raises((OSError,ValueError)):
        reader.read(tmp_path,lambda f,k:packet(f,fixture_scene(),epoch='two',include=False))


def test_empty_scene_clears_cached_meshes(tmp_path):
    from planning_scene_reader import SceneReader
    reader=SceneReader();reader.read(tmp_path,lambda f,k:packet(f,fixture_scene()))
    def empty(folder,known):
        (folder/'scene.cdr').write_bytes(serialize_message(PlanningScene()))
        (folder/'snapshot.json').write_text(json.dumps(dict(epoch='one',meshes=[])))
    assert not reader.read(tmp_path,empty).world.collision_objects
    assert reader.meshes=={}


def test_attachment_transition_and_failed_decode_preserve_previous_snapshot(tmp_path):
    from planning_scene_reader import SceneReader
    reader=SceneReader();previous=reader.read(tmp_path,lambda f,k:packet(f,fixture_scene()))
    original=reader.meshes[1]
    def attached(folder,known):
        scene=PlanningScene(robot_model_name='robot')
        obj=AttachedCollisionObject(link_name='right_tcp',object=CollisionObject(id='payload',meshes=[Mesh()]))
        obj.object.pose.position.z=.7
        scene.robot_state.attached_collision_objects=[obj]
        (folder/'scene.cdr').write_bytes(serialize_message(scene))
        (folder/'snapshot.json').write_text(json.dumps(dict(epoch='one',meshes=[
            dict(id=1,scope='attached',object=0,mesh=0)])))
    current=reader.read(tmp_path,attached)
    assert not current.world.collision_objects
    assert current.robot_state.attached_collision_objects[0].object.meshes[0] is original
    assert current.robot_state.attached_collision_objects[0].object.pose.position.z==.7
    assert previous.world.collision_objects[0].id=='printer'
    with pytest.raises(OSError):
        reader.read(tmp_path,lambda f,k:packet(f,fixture_scene(.9),epoch='two',include=False))
    assert reader.epoch=='one' and reader.meshes=={1:original}
