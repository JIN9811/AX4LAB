from types import SimpleNamespace as NS
import threading
import numpy as np
import pytest
from moveit_msgs.msg import PlanningScene, CollisionObject
from shape_msgs.msg import SolidPrimitive
from scan_motion import pose
from held_place import HeldPlace


@pytest.mark.parametrize('success',[True,False])
def test_release_uses_one_acknowledged_scene_transaction_without_full_scene_read(monkeypatch,success):
    monkeypatch.setattr('held_place.save_display',lambda n:None)
    calls=[];cleared=[]
    released=PlanningScene()
    obj=CollisionObject(id='grasp_search_specimen',pose=pose(np.eye(4)),
        primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[.05]*3)],
        primitive_poses=[pose(np.eye(4))])
    released.world.collision_objects=[obj]
    n=NS(side='left',pick_apply=object(),pick_scene=object(),scene_points=[],scene_target=[],
        publish_lock=threading.Lock(),scene_has_payload=True,clear_candidates=lambda:cleared.append(True))
    def service(client,request):
        calls.append(request)
        assert client is n.pick_apply, 'Do not read all workcell meshes during release'
        return NS(success=success)
    n.pick_service=service
    if success:
        HeldPlace.release_point_scene(n,released,{'reference':np.eye(4)})
        assert not n.scene_has_payload and cleared
    else:
        with pytest.raises(RuntimeError,match='scene'):HeldPlace.release_point_scene(n,released,{'reference':np.eye(4)})
        assert n.scene_has_payload and not cleared
    assert len(calls)==1
    diff=calls[0].scene
    assert diff.is_diff and diff.robot_state.is_diff
    assert diff.robot_state.attached_collision_objects[0].object.operation==CollisionObject.REMOVE
    assert diff.world.collision_objects==[obj]
