"""Physical reset targets and a held continuation share one MoveIt world."""
from types import SimpleNamespace as NS

import numpy as np
import pytest

from bed_sampling import confirm_placement, disk_offset, next_index, pack_bed


def test_placement_advances_one_bed_only_after_release(tmp_path):
    left, right = 'printer_left', 'printer_right'
    sequence = [disk_offset(left, i, 30.) for i in range(16)]
    assert len(set(sequence)) == 16 and max(np.linalg.norm(sequence, axis=1)) <= 30.
    assert sequence[0] != disk_offset(right, 0, 30.)
    assert next_index(tmp_path, left) == 0
    for _ in range(2):
        confirm_placement(tmp_path, left, dict(index=0, offset_mm=sequence[0]))
    assert next_index(tmp_path, right) == 0
    assert disk_offset(left, next_index(tmp_path, left), 30.) == sequence[1]


def test_lanes_reserve_open_gripper_and_reverse_pick_order():
    spec = dict(width_mm=50, depth_mm=50, tool_width_mm=170, approach_mm=25)
    slots = pack_bed(3, **spec)['slots']
    assert [s['pick'] for s in slots] == [3, 2, 1]
    assert [s['xy_mm'] for s in slots] == [[0, 67.5], [0, -12.5], [0, -92.5]]
    with pytest.raises(ValueError, match='Only 3'):
        pack_bed(4, **spec)


def test_applied_utm_can_survive_loss_of_live_feed_without_reviving_other_surfaces():
    from grasp_search_surfaces import search_surfaces
    layout = dict(revision=71)
    live = dict(timestamp=100., utm=dict(layout_revision=71, mode='serial', applied=True,
        serial_connected=False, contacts=dict(lower=[-.285,.01,.085], upper=[-.285,.01,.452])),
        scale=dict(layout_revision=71, pan_surface_estimated=[.8,0,.04]))
    def read():
        return search_surfaces(layout, live, {}, (.9,.9), 130.,
                               allow_retained_utm=True, use_applied_utm=True)
    assert read()['utm_platen'].retained_gap
    assert read()['utm_platen'].clearance_m == pytest.approx(.367)
    assert 'scale_pan' not in read()
    live['utm']['contacts']['upper'][2] = .35
    assert read()['utm_platen'].clearance_m == pytest.approx(.265)
    live['utm']['applied'] = False
    assert 'utm_platen' not in read()
    live['utm'].update(applied=True, layout_revision=72)
    assert 'utm_platen' not in read()


def test_last_release_applies_world_offset_once_and_expires_on_pick(tmp_path):
    pytest.importorskip('moveit_msgs')
    from utm_setdown import recall, remember, setdown
    from rebot_vr_mock.grasp_search import Region
    platen = Region(-.285, .01, 0., .148, surface='utm_platen', z=.085, circle=True, ceiling=.367)
    tip = np.eye(4)
    tip[:3, 3] = [-.28, .01, .11]
    actual = tip.copy()
    actual[:3, 3] += [.003, -.002, .005]
    placement = dict(utm=dict(object_settled=tip, final=tip), dimensions=[.05]*3)
    hint = setdown(placement, actual, platen)
    assert np.allclose(np.asarray(hint['box_world'])[:3, 3], [-.277, .008, .11])
    assert tip[0, 3] == -.28
    worker = lambda: NS(a=NS(output=tmp_path))
    remember(worker(), hint)
    assert recall(worker()) == hint
    remember(worker(), None)
    assert recall(worker()) is None


@pytest.mark.parametrize('remove', [False, True])
def test_held_reset_includes_the_actual_platen_diff(monkeypatch, remove):
    pytest.importorskip('moveit_msgs')
    from copy import deepcopy
    from moveit_msgs.msg import PlanningScene, CollisionObject, AttachedCollisionObject
    from shape_msgs.msg import SolidPrimitive
    from held_route_bridge import environment_snapshot
    from mtc_printer_pick import prepare_continuation
    from scan_motion import pose

    base, diff = PlanningScene(), PlanningScene()
    fixed = CollisionObject(id='qm100t_fixed')
    extra = CollisionObject(id='utm_platen_other_returns')
    extra.header.frame_id = 'world'
    extra.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[.026, .014, .022])]
    loc = np.eye(4)
    loc[:3, 3] = [-.306, .037, .096]
    extra.primitive_poses = [pose(loc)]
    part = CollisionObject(id='grasp_search_specimen')
    base.world.collision_objects = [fixed]
    if remove:
        base.world.collision_objects.append(deepcopy(extra))
        extra.operation = CollisionObject.REMOVE
    diff.world.collision_objects = [part, extra]
    base.robot_state.joint_state.name = ['right_joint1', 'right_gripper_joint1', 'right_gripper_joint2']
    base.robot_state.joint_state.position = [0., .05, .05]
    saved = []
    monkeypatch.setattr('mtc_weigh_transfer.run_weigh_transfer',
                        lambda *a, **kw: saved.append(kw['scene_override']) or {})
    node = NS(side='right', pick_end_state=lambda state,path: deepcopy(state), log=lambda *a,**kw: None)
    attachment = AttachedCollisionObject(object=part, link_name='right_tcp')
    report = dict(arm_stages=['grasp','home'], _platen_attachment=attachment)
    prepare_continuation(node,dict(run_id='run',node_id='next'),diff,base,[1,2],report,.025)
    planned = saved[0]
    assert [o.id for o in planned.world.collision_objects] == ([fixed.id] if remove else [fixed.id,extra.id])
    assert len(base.world.collision_objects) == (2 if remove else 1)
    if not remove:
        # MoveIt may rebase the first primitive and return a different order.
        returned = deepcopy(planned)
        obstacle = returned.world.collision_objects.pop()
        obstacle.pose, obstacle.primitive_poses = pose(loc), [pose(np.eye(4))]
        returned.world.collision_objects.insert(0, obstacle)
        assert environment_snapshot(planned) == environment_snapshot(returned)
        obstacle.pose.position.x += .002
        assert environment_snapshot(planned) != environment_snapshot(returned)
