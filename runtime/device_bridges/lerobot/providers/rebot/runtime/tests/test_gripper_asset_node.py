from types import SimpleNamespace
import pytest
pytest.importorskip('rclpy')
from rebot_vr_mock.gripper_asset_node import make_scene, make_interactive


def test_scene_is_diff_and_only_owns_four_finger_objects():
    scene=make_scene({'left':'soft','right':'hard'})
    assert scene.is_diff and scene.robot_state.is_diff
    assert not scene.world.collision_objects and not scene.allowed_collision_matrix.entry_names
    objects=scene.robot_state.attached_collision_objects
    assert len(objects)==4
    for obj in objects:
        assert obj.object.id==obj.link_name+'_asset'
        assert obj.object.header.frame_id==obj.link_name
        arm=obj.link_name.split('_')[0]
        assert all(name.startswith(arm+'_') for name in obj.touch_links)
        assert len(obj.object.meshes[0].triangles)>0


def test_interactive_menus_are_on_each_finger_without_pose_controls():
    for arm in ('left','right'):
        for jaw in ('left','right'):
            marker=make_interactive(arm,jaw,'soft')
            assert marker.header.frame_id==f'{arm}_gripper_{jaw}'
            assert marker.name==f'{arm}_{jaw}'
            assert len(marker.controls[0].markers)==2
            assert marker.controls[0].interaction_mode==marker.controls[0].MENU


def test_original_opposite_finger_exclusion_also_covers_attached_fingers():
    scene=make_scene({'left':'soft','right':'hard'})
    for obj in scene.robot_state.attached_collision_objects:
        arm=obj.link_name.split('_')[0]
        other='right' if obj.link_name.endswith('_left') else 'left'
        assert f'{arm}_gripper_{other}_asset' in obj.touch_links


def test_held_specimen_parser_ignores_only_known_tooling():
    from tests.test_held_place import held_state
    from held_place import attachment_geometry
    state=held_state('right')
    state.attached_collision_objects+=make_scene({'left':'soft','right':'hard'}).robot_state.attached_collision_objects
    attached,_,_=attachment_geometry(state,'right')
    assert attached.object.id=='grasp_search_specimen'


def test_audit_detects_stale_geometry_even_when_all_ids_still_exist():
    from rebot_vr_mock.gripper_asset_node import scene_matches
    selected={'left':'soft','right':'soft'}
    state=make_scene(selected).robot_state
    assert scene_matches(state,selected)
    old=make_scene({'left':'hard','right':'soft'}).robot_state
    assert not scene_matches(old,selected)
    state.attached_collision_objects[0].object.meshes[0].vertices[0].x+=.01
    assert not scene_matches(state,selected)


def test_live_virtual_tooling_refreshes_but_snapshot_remains_locked(tmp_path,monkeypatch):
    from reorient_planner import VirtualPlanner
    from rebot_vr_mock.gripper_assets import AssetConfig
    p=tmp_path/'assets.json';monkeypatch.setenv('REBOT_GRIPPER_CONFIG',str(p));store=AssetConfig(p)
    n=SimpleNamespace(managed_tooling=True,tooling_locked=False,tooling_selection=None,tooling=[],q={},holder=None)
    hard=VirtualPlanner.state(n)
    store.select('left','soft')
    soft=VirtualPlanner.state(n)
    assert len(hard.attached_collision_objects[0].object.meshes[0].triangles)!=len(soft.attached_collision_objects[0].object.meshes[0].triangles)
    n.tooling_locked=True;store.select('left','hard')
    assert VirtualPlanner.state(n).attached_collision_objects==soft.attached_collision_objects
