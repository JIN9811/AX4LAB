import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from rebot_vr_mock.grasp_search import Region


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('axis', [None, 'x', 'y'])
def test_recorded_printer_depth_tail_does_not_inflate_utm_footprint(side, axis):
    from rebot_vr_mock.specimen_collision import fit_specimen_box
    from rebot_vr_mock.point_place import placement_targets
    from utm_placement import utm_placement_point
    points = np.load(Path(__file__).parent/'fixtures/printer_rgbd/left_utm_footprint.npz')['points']
    support = Region(-.285, .010, 0., .148, surface='utm_platen', z=.085, circle=True)
    box, dimensions = fit_specimen_box(points, remove_sparse=True)
    supported = []
    for degrees in (0, 90, 180, 270):
        try:
            supported.append(placement_targets(np.eye(4), box, dimensions,
                utm_placement_point(support, side, table_regrasp_axis=axis),
                np.deg2rad(degrees), up_face=5, support=support))
        except ValueError:
            pass
    # The 21:00 left run rejected all 51 grasps on an inflated 68 x 64 mm
    # enclosing box, before IK/OMPL. Check both direct and regrasp routes.
    assert supported
    assert .055 < min(dimensions[:2]) < max(dimensions[:2]) < .068


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('pitch', [0, 15, 42])
def test_additional_five_mm_calibration_lowers_only_post_scale_targets_once(monkeypatch, side, pitch):
    import scale_transfer_geometry as geometry
    from scipy.spatial.transform import Rotation
    relative = np.eye(4)
    relative[:3,:3] = Rotation.from_euler('y', -pitch, degrees=True).as_matrix()
    relative[:3,3] = [-.024, .003, -.007]
    scale = Region(.6,-.2,0.,.13,surface='scale_pan',z=.083,circle=True)
    utm = Region(-.2,-.01,0.,.15,surface='utm_platen',z=.085,circle=True,ceiling=.15)
    def candidates():
        return geometry.scale_transfer_candidates(relative,np.eye(4),[.05]*3,scale,utm,side,.025,
                                                   aligned_placements=True)
    updated = geometry.UTM_REGRASP_TCP_Z_CORRECTION_M
    assert updated == -.010
    monkeypatch.setattr(geometry, 'UTM_REGRASP_TCP_Z_CORRECTION_M', -.005)
    baseline, _ = candidates()
    monkeypatch.setattr(geometry, 'UTM_REGRASP_TCP_Z_CORRECTION_M', updated)
    corrected, details = candidates()
    for old, new in zip(baseline, corrected, strict=True):
        for key in ('carry', 'hover', 'place', 'retreat'):
            expected = old[key].copy(); expected[2,3] -= .005
            np.testing.assert_allclose(new[key], expected, atol=1e-12)
        for key in geometry.POSE_TARGETS:
            if key.startswith('scale_') or key=='base_transit':
                np.testing.assert_allclose(new[key], old[key], atol=1e-12)
        item = details[new['index']]
        np.testing.assert_allclose(new['place'] @ item['regrasp_relative'],
                                   item['utm']['object_final'], atol=1e-12)
        assert item['utm']['object_final'][2,3]-.025 == pytest.approx(utm.z+.0005)


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('pitch', [0, 10, 15, 30, 42])
def test_cloud_placement_uses_held_transform_without_fixed_tcp_attitude(side, pitch):
    from scale_transfer_geometry import scale_transfer_candidates
    from scipy.spatial.transform import Rotation
    relative = np.eye(4)
    relative[:3,:3] = Rotation.from_euler('y', -pitch, degrees=True).as_matrix()
    relative[:3,3] = [-.024, .003, -.007]
    reference = np.eye(4)
    reference[:3,:3] = Rotation.from_euler('z', 23, degrees=True).as_matrix()
    scale = Region(.6,-.2,0.,.13,surface='scale_pan',z=.083,circle=True)
    utm = Region(-.2,-.01,0.,.15,surface='utm_platen',z=.085,circle=True,ceiling=.15)
    dims = np.array([.042,.055,.0501])
    choices, details = scale_transfer_candidates(relative, reference, dims, scale, utm, side, .0275,
                                                  aligned_placements=True)
    assert len(choices) == 4
    for choice in choices:
        item = details[choice['index']]
        # The scale gap is not inferred as slip; only the explicit -5 mm
        # placement calibration changes the regrasp frame.
        calibration = np.eye(4); calibration[2,3] = .010
        np.testing.assert_allclose(item['regrasp_relative'], relative @ calibration, atol=1e-12)
        np.testing.assert_allclose(choice['scale_regrasp_pose'],
                                   choice['scale_regrasp'] @ item['regrasp_relative'], atol=1e-12)
        for stage in ('scale_front', 'scale_carry', 'scale_hover', 'scale_place',
                      'scale_retreat', 'scale_regrasp', 'scale_lift'):
            np.testing.assert_allclose(choice[stage][:2,3], [scale.x, scale.y], atol=1e-10)
        np.testing.assert_allclose(item['scale_point'][:2],
                                   item['scale']['object_settled'][:2,3], atol=1e-10)
        placed = choice['place'] @ item['regrasp_relative']
        assert placed[2,3]-dims[2]/2 == pytest.approx(utm.z+.0005)
        np.testing.assert_allclose(abs(placed[:3,:3]).max(axis=0), np.ones(3), atol=1e-10)
        np.testing.assert_allclose(choice['scale_place'] @ relative, item['scale']['object_final'], atol=1e-10)
        assert item['scale']['object_final'][2,3]-dims[2]/2 == pytest.approx(scale.z+.005)
        expected=choice['scale_place'].copy();expected[2,3]+=.010
        np.testing.assert_allclose(choice['scale_retreat'], expected)
        np.testing.assert_allclose(choice['scale_place'], choice['scale_regrasp'])


@pytest.mark.parametrize('side,pitch', [('right',10),('left',15)])
def test_fixed_transfer_preserves_scale_attitude_and_uses_table_aligned_utm(side,pitch):
    from scale_transfer_geometry import scale_transfer_candidates,fixed_transfer_attitudes
    from scipy.spatial.transform import Rotation
    scale=Region(.6,-.2,0.,.13,surface='scale_pan',z=.083,circle=True)
    utm=Region(-.2,-.01,0.,.15,surface='utm_platen',z=.086,circle=True,ceiling=.15)
    for face in [0,90,180,270]:
        relative=np.eye(4)
        relative[:3,:3]=Rotation.from_euler('Y',-pitch,degrees=True).as_matrix() @ Rotation.from_euler('Z',face,degrees=True).as_matrix()
        relative[0,3]=-.024
        choices,details=scale_transfer_candidates(relative,np.eye(4),[.05]*3,scale,utm,side,.025,fixed_attitudes=True)
        assert len(choices)==4
        for choice in choices:
            np.testing.assert_allclose(choice['scale_place'][:3,:3],fixed_transfer_attitudes(side)[0],atol=1e-10)
            world=details[choice['index']]['utm']['object_settled']
            np.testing.assert_allclose(abs(world[:3,:3]).max(axis=0),np.ones(3),atol=1e-10)
        expected=Rotation.from_euler('Z',90 if side=='right' else 270,degrees=True).as_matrix()
        np.testing.assert_allclose(details[0]['utm']['object_settled'][:3,:3],expected,atol=1e-10)
        np.testing.assert_allclose(choices[0]['place'] @ details[0]['regrasp_relative'],
                                   details[0]['utm']['object_final'],atol=1e-10)


def test_fixed_transfer_rejects_incompatible_grasp_before_motion():
    from scale_transfer_geometry import scale_transfer_candidates
    scale=Region(.6,-.2,0.,.13,surface='scale_pan',z=.083,circle=True)
    utm=Region(-.2,-.01,0.,.15,surface='utm_platen',z=.086,circle=True,ceiling=.15)
    with pytest.raises(RuntimeError,match='MTC planning failed: grasp does not match'):
        scale_transfer_candidates(np.eye(4),np.eye(4),[.05]*3,scale,utm,'right',.025,fixed_attitudes=True)


@pytest.mark.parametrize('side', ['left', 'right'])
def test_no_rotation_is_first_preference_but_other_headings_remain_available(side):
    from scale_transfer_geometry import scale_transfer_candidates
    from scipy.spatial.transform import Rotation
    reference = np.eye(4)
    reference[:3,:3] = Rotation.from_euler('z', 23, degrees=True).as_matrix()
    scale = Region(.6, -.2, 0., .13, surface='scale_pan', z=.083, circle=True)
    utm = Region(-.2, -.01, 0., .15, surface='utm_platen', z=.086, circle=True, ceiling=.15)
    choices, details = scale_transfer_candidates(np.eye(4), reference, [.05]*3, scale, utm, side, .025)
    np.testing.assert_allclose(choices[0]['scale_place'][:3,:3], reference[:3,:3], atol=1e-12)
    np.testing.assert_allclose(choices[0]['place'][:3,:3], reference[:3,:3], atol=1e-12)
    assert any(not np.allclose(c['place'][:3,:3], reference[:3,:3]) for c in choices)


@pytest.mark.parametrize('side,offset', [('left', .010), ('right', -.010)])
def test_scale_release_regrasp_and_utm_use_table_placement(side, offset):
    from scale_transfer_geometry import scale_transfer_candidates
    relative = np.eye(4)
    relative[0, 3] = -.024
    reference = np.eye(4)
    reference[2, 3] = .025
    scale = Region(.6, -.2, 0., .13, surface='scale_pan', z=.083, circle=True)
    utm = Region(-.2, -.01, 0., .15, surface='utm_platen', z=.086, circle=True, ceiling=.15)
    choices, details = scale_transfer_candidates(relative, reference, [.05]*3, scale, utm, side, .025)
    assert choices
    result = details[choices[0]['index']]
    for key, support in [('scale', scale), ('utm', utm)]:
        place = result[key]
        assert place['object_final'][2, 3] - .025 - support.z == pytest.approx(.005 if key=='scale' else .0005)
        assert place['object_settled'][2, 3] - .025 == pytest.approx(support.z)
    regrasp_world = result['scale']['object_final'].copy(); regrasp_world[2,3] += .010
    assert np.allclose(result['scale']['regrasp'] @ result['regrasp_relative'], regrasp_world)
    assert result['utm']['object_final'][0, 3] == pytest.approx(utm.x - .025)
    assert result['utm']['object_final'][1, 3] == pytest.approx(utm.y + offset)
    assert result['utm']['yaw'] == pytest.approx(0.)
    assert result['utm']['pre'][2, 3] - result['utm']['final'][2, 3] == pytest.approx(.033)


@pytest.mark.parametrize('side', ['left', 'right'])
def test_weighing_lifts_ten_mm_then_regrasps_at_original_release_height(side):
    from scale_transfer_geometry import scale_transfer_candidates
    from scipy.spatial.transform import Rotation
    relative = np.eye(4)
    relative[:3,:3] = Rotation.from_euler('y', 30, degrees=True).as_matrix()
    relative[0,3] = -.024
    scale = Region(.6,-.2,0.,.13,surface='scale_pan',z=.083,circle=True)
    utm = Region(-.2,-.01,0.,.15,surface='utm_platen',z=.086,circle=True,ceiling=.15)
    choices, details = scale_transfer_candidates(relative,np.eye(4),[.05]*3,scale,utm,side,.025)
    for choice in choices:
        final, retreat, regrasp = (choice[name] for name in ('scale_place','scale_retreat','scale_regrasp'))
        assert retreat[2,3] == pytest.approx(final[2,3]+.010)
        np.testing.assert_allclose(regrasp,final)
        np.testing.assert_allclose(retreat[:2,:],final[:2,:])
        np.testing.assert_allclose(retreat[:3,:3],final[:3,:3])
        item = details[choice['index']]
        calibration = np.eye(4); calibration[2,3] = .010
        np.testing.assert_allclose(item['regrasp_relative'],relative @ calibration,atol=1e-12)
        np.testing.assert_allclose(regrasp @ item['regrasp_relative'],choice['scale_regrasp_pose'],atol=1e-12)
        np.testing.assert_allclose(choice['place'] @ item['regrasp_relative'],item['utm']['object_final'],atol=1e-12)


def test_scale_continuation_retains_actual_held_dimensions():
    from scale_transfer_geometry import scale_transfer_candidates
    scale = Region(.6, -.2, 0., .13, surface='scale_pan', z=.083, circle=True)
    utm = Region(-.2, -.01, 0., .15, surface='utm_platen', z=.086, circle=True, ceiling=.15)
    choices, details = scale_transfer_candidates(np.eye(4), np.eye(4), [.042,.061,.033], scale, utm, 'right', .0305)
    assert choices[0]['closed_finger'] == .0305
    assert details[0]['utm']['object_settled'][2,3] == pytest.approx(.086 + .033/2)


def test_table_reference_prioritizes_noncardinal_utm_heading_without_dropping_other_candidates():
    from scale_transfer_geometry import scale_transfer_candidates
    from rebot_vr_mock.point_place import placement_targets
    scale = Region(.6, -.2, 0., .13, surface='scale_pan', z=.083, circle=True)
    utm = Region(-.2, -.01, 0., .15, surface='utm_platen', z=.086, circle=True, ceiling=.15)
    preferred = placement_targets(np.eye(4), np.eye(4), [.05]*3, [utm.x,utm.y-.01,utm.z],
                                   np.deg2rad(210),up_face=5,support=utm)['pre']
    choices, details = scale_transfer_candidates(np.eye(4), np.eye(4), [.05]*3, scale, utm,
        'right', .025, preferred_frames={'scale_carry':np.eye(4),'carry':preferred})
    assert len(choices) > 60
    assert np.degrees(details[0]['utm']['yaw']) == pytest.approx(0)
    assert any(np.degrees(item['utm']['yaw']) == pytest.approx(195) for item in details.values())
    assert any(abs(np.degrees(v['utm']['yaw'])-210)<1e-6 for v in details.values())


@pytest.mark.parametrize('side', ['left','right'])
def test_waypoint_targets_keep_release_geometry_and_accept_authored_offsets(side):
    from scale_transfer_geometry import scale_transfer_candidates
    scale=Region(.6,-.2,0.,.13,surface='scale_pan',z=.083,circle=True)
    utm=Region(-.2,-.01,0.,.15,surface='utm_platen',z=.086,circle=True,ceiling=.15)
    choices,_=scale_transfer_candidates(np.eye(4),np.eye(4),[.05]*3,scale,utm,side,.025,aligned_placements=True)
    for choice in choices:
        # The authored offset is applied by the native MoveTo. These remain
        # support-relative anchors, so scale registration updates carry through.
        np.testing.assert_allclose(choice['scale_front'],choice['scale_carry'])
        np.testing.assert_allclose(choice['base_transit'],choice['scale_lift'])
