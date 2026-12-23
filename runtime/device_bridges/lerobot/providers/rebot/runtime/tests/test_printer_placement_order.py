"""Reject existing placement impossibilities before paying for pickup paths."""
from types import SimpleNamespace as NS
from pathlib import Path
import json
import threading
import time

import numpy as np
import pytest

pytest.importorskip('moveit_msgs')
from moveit_msgs.msg import CollisionObject
from shape_msgs.msg import SolidPrimitive
from scan_motion import pose
from rebot_vr_mock.grasp_search import Region
import mtc_printer_pick as pickup
import scale_transfer_geometry as geometry


def supports():
    return {
        'scale_pan': Region(.695, -.039, 0., .130, surface='scale_pan', z=.283, circle=True),
        'utm_platen': Region(-.285, .010, 0., .148, surface='utm_platen', z=.085,
                             circle=True, ceiling=.367),
    }


def test_recorded_rejected_routes_are_removed_but_successful_contact_survives():
    data = json.loads((Path(__file__).parent / 'fixtures/printer_placement_geometry.json').read_text())
    world = np.asarray(data['world_box'])
    scale, utm = Region(**data['scale']), Region(**data['utm'])
    for contact in data['contacts']:
        assert geometry.scale_transfer_supported(np.linalg.inv(contact['target']) @ world,
            world, data['dimensions'], scale, utm, 'right', .03) is contact['supported']


@pytest.mark.parametrize('side', ['left', 'right'])
def test_early_geometry_keeps_feasible_and_near_boundary_contacts(side):
    scale, utm = supports().values()
    reference = np.eye(4)
    relative = np.eye(4)
    for offset, expected in [(-.035, False), (-.010, True), (-.02475, True)]:
        relative[0, 3] = offset
        assert geometry.scale_transfer_supported(relative, reference, [.060, .060, .050],
                                                  scale, utm, side, .030) is expected
    # This boundary contact exceeds the real 62 mm footprint radius by
    # 0.43 mm. Keep it for the existing solve using the actual IK endpoint.
    with pytest.raises(RuntimeError, match='no supported reachable'):
        geometry.scale_transfer_candidates(relative, reference, [.060, .060, .050],
                                            scale, utm, side, .030, aligned_placements=True)
    assert scale.size == .130 and utm.size == .148 and utm.ceiling == .367


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('connected', [False, True])
def test_native_pick_only_sees_placeable_contacts_when_weighing_is_connected(monkeypatch, tmp_path, side, connected):
    world = np.eye(4); world[:3, 3] = [.8, -.3 if side == 'right' else .3, .32]
    choices, targets = [], {}
    for i, offset in enumerate((.035, .010, .010, .02475)):
        target = world.copy(); target[0, 3] += offset
        choices.append(dict(index=i))
        targets[i] = (i, target, False, .08 if i != 2 else .06)
    obj = CollisionObject(pose=pose(world), primitive_poses=[pose(np.eye(4))],
                          primitives=[SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[.060, .060, .050])])
    regions = supports()
    calls = []
    node = NS(run_dir=tmp_path, side=side, stop_event=threading.Event(), specimen_world=world,
              pick_object=obj, route_scene=lambda: NS(robot_state=None), publish=lambda: None,
              state=lambda _: (None, {}), log=lambda *a, **kw: None,
              read_search_surface=lambda name: (regions[name], 1))
    view = NS(region=Region(.8, world[1, 3], 0., .256, surface='printer_'+side, z=.295),
              revision=1, bed_revision=1)
    monkeypatch.setattr(pickup, '_checked_layout', lambda *a: {})
    monkeypatch.setattr(pickup, '_printer', lambda *a: (np.eye(4), None))
    monkeypatch.setattr(pickup, 'environment_snapshot', lambda *a: ())
    monkeypatch.setattr(pickup, 'graspnet_observation', lambda *a: (None, choices, targets, 100))
    monkeypatch.setattr(pickup, 'prepare_continuation', lambda *a: None)
    def solve(*a, candidates, **kw):
        calls.append([c['index'] for c in candidates])
        return candidates[0]['index'], ['path'], {'arm_stages': ['grasp'], 'mtc_graph': {}}
    monkeypatch.setattr(pickup, 'plan_segments', solve)
    continuation = {'mtc': {'grasp_profile': 'weigh_transfer'}} if connected else None
    pickup.specimen_route(node, NS(printer='printer_'+side), view, {}, (1., 1.),
                         capture=(tmp_path, {'joints': {}, 'time': time.time()}),
                         physical=False, continuation=continuation)
    assert calls == ([[1, 2, 3]] if connected else [[0, 1, 2, 3]])
    # Repeated approach distances and original target records stay available.
    assert [c['index'] for c in choices] == [0, 1, 2, 3]
    assert obj.pose == pose(world)
