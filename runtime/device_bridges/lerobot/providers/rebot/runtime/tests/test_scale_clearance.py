import numpy as np
import pytest
from moveit_msgs.msg import AllowedCollisionMatrix
from scale_scene import ScaleScene, allow_table_support, has_table_support


def test_scale_buffer_preserves_physical_pan_and_support_height():
    t = np.eye(4); t[:3,3] = [.6, -.2, .19]
    scene = ScaleScene.scene(None, t)
    objects = {o.id:o for o in scene.world.collision_objects}
    pan = objects['cas_scale_pan']
    assert list(pan.primitives[0].dimensions) == [.006, .065]
    assert pan.primitive_poses[0].position.z + .003 == pytest.approx(.273)
    guard = objects['cas_scale_robot_clearance']
    assert len(guard.primitives) == 2
    body, protected_pan = guard.primitives
    assert list(body.dimensions) == pytest.approx([.280, .200, .087])
    assert list(protected_pan.dimensions) == pytest.approx([.016, .070])
    assert guard.primitive_poses[1].position.z + .008 == pytest.approx(.278)


def test_buffer_exempts_only_payload_and_static_table_not_robot():
    acm = allow_table_support(AllowedCollisionMatrix())
    assert has_table_support(acm)
    i = acm.entry_names.index('cas_scale_robot_clearance')
    allowed = {name for j,name in enumerate(acm.entry_names) if acm.entry_values[i].enabled[j]}
    assert allowed == {'table_top','grasp_search_specimen'}
    # Resetting a scene permission must be noticed and restored.
    j = acm.entry_names.index('grasp_search_specimen')
    acm.entry_values[i].enabled[j] = False
    assert not has_table_support(acm)
