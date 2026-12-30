"""Regression for observed printer yaw reaching the scale with no alternate headings."""
from math import radians, sin, cos, degrees, atan2

import numpy as np
import pytest
from rebot_vr_mock.grasp_search import Region
from scale_transfer_geometry import scale_transfer_candidates, scale_transfer_supported


def captured(side, heading):
    reference = np.eye(4)
    yaw = radians(heading)
    reference[:2,:2] = [[cos(yaw), -sin(yaw)], [sin(yaw), cos(yaw)]]
    # Observed box and a level-jaw contact using a 16 degree approach.
    relative = np.eye(4)
    pitch = radians(16.)
    relative[:3,:3] = [[cos(pitch),0,-sin(pitch)],[0,1,0],[sin(pitch),0,cos(pitch)]]
    relative[:3,3] = [-.012,0,-.012*np.tan(pitch)]
    dims = np.array([.053386044,.055715403,.045120382])
    scale = Region(.6,-.2,0.,.13,surface='scale_pan',z=.083,circle=True)
    platen = Region(-.2,-.01,0.,.15,surface='utm_platen',z=.085,circle=True,ceiling=.15)
    return relative, reference, dims, scale, platen, side, dims[1]/2


@pytest.mark.parametrize('side,heading', [('left', 8.074), ('right', -8.074), ('left', 0.), ('right',90.)])
def test_connected_entry_reuses_legacy_geometry_then_tries_distinct_scale_ik_targets(side, heading):
    args = captured(side, heading)
    relative, ref, dims, scale, dest, _, _ = args
    kw = dict(aligned_placements=True,approach_heights=(.033,.055))
    first,_ = scale_transfer_candidates(*args, **kw)
    choices,details = scale_transfer_candidates(*args, **kw, scale_entry_search=True)
    for before,after in zip(first,choices):
        assert set(before)==set(after)
        for key in before:
            np.testing.assert_array_equal(before[key],after[key])
    entries=set()
    for c in choices:
        s=details[c['index']]['scale']
        angle=degrees(atan2(s['object_settled'][1,0],s['object_settled'][0,0]))
        approach=c['scale_carry'][2,3]-c['scale_place'][2,3]
        entries.add((round(angle,3),round(approach,3)))
        assert abs(angle-heading)<=15.00001
        np.testing.assert_allclose(c['scale_place'][:2,3],[scale.x,scale.y],atol=1e-10)
        np.testing.assert_allclose(c['scale_place']@relative, s['object_final'],atol=1e-10)
        np.testing.assert_allclose(c['scale_regrasp'], c['scale_place'])
        assert c['scale_retreat'][2,3]-c['scale_place'][2,3]==pytest.approx(.010)
        assert s['object_final'][2,3]-dims[2]/2==pytest.approx(scale.z+.005)
        assert details[c['index']]['utm']['object_final'][2,3]-dims[2]/2==pytest.approx(dest.z+.0005)
        np.testing.assert_allclose(abs(c['object_settled_pose'][:3,:3]).max(axis=0),np.ones(3),atol=1e-10)
    expected=[heading,heading/2,0.] if 0 < abs(heading)<9 else [heading]
    assert entries=={(round(a,3),h) for a in expected for h in (.033,.055)}
    assert len(choices)==len(entries)*len(first)


def test_filter_accepts_low_approach_supported_by_native_search():
    from dataclasses import replace
    args=list(captured('left',8.074))
    args[4]=replace(args[4],ceiling=.090)
    assert scale_transfer_supported(*args)
    args[4]=replace(args[4],ceiling=.055)
    assert not scale_transfer_supported(*args)


@pytest.mark.parametrize('side', ['left','right'])
def test_nearby_printer_adds_clearance_about_pan_center_without_losing_other_headings(side):
    args = captured(side, 4.4)
    kw = dict(aligned_placements=True, scale_entry_search=True)
    original, _ = scale_transfer_candidates(*args, **kw)
    expanded, _ = scale_transfer_candidates(*args, **kw, scale_clearance_yaw_deg=-5.)
    def headings(items):
        return {round(degrees(atan2(p[1,0],p[0,0])), 2) for p in (c['scale_place'] for c in items)}
    assert headings(expanded) == headings(original) | {-5.}
    for c in expanded:
        np.testing.assert_allclose(c['scale_place'][:2,3], [args[3].x,args[3].y])
        np.testing.assert_allclose(c['scale_regrasp'], c['scale_place'])
        np.testing.assert_allclose(c['scale_retreat'][2,3]-c['scale_place'][2,3], .010)


@pytest.mark.parametrize('side', ['left', 'right'])
def test_open_jaw_clearance_keeps_registered_pan_and_center_candidates(side):
    from dataclasses import replace
    from scale_transfer_geometry import pan_clearance_offset
    args = list(captured(side, 3.))
    args[0][:2, 3] = 0.
    pan = args[3] = replace(args[3], x=.73256, y=-.04416)
    body = np.eye(4)
    body[:2, :2] = [[0., 1.], [-1., 0.]]
    body[:2, 3] = [.8442, -.30274]
    assert pan_clearance_offset(replace(pan, y=0.), body) is None
    kw = dict(aligned_placements=True, scale_entry_search=True)
    orig, _ = scale_transfer_candidates(*args, **kw)
    opts, detail = scale_transfer_candidates(*args, **kw, right_printer_body=body)
    assert len(opts) > len(orig)
    assert any(np.allclose(c['scale_place'], orig[0]['scale_place']) for c in opts)
    c = opts[0]
    np.testing.assert_allclose(c['scale_place'][:2, 3], [pan.x-.008, pan.y+.012])
    for stage in ('scale_regrasp', 'scale_retreat', 'scale_hover', 'scale_carry'):
        np.testing.assert_allclose(c[stage][:2, 3], c['scale_place'][:2, 3])
    assert c['scale_place'][2, 3] == pytest.approx(orig[0]['scale_place'][2, 3])
    assert detail[0]['scale']['object_settled'][2, 3] == pytest.approx(pan.z + args[2][2] / 2)


def test_long_contact_shortens_reach_offset_to_keep_all_corners_on_pan():
    from dataclasses import replace
    args = list(captured('left', 2.))
    args[2] = np.array([.05807, .05632, .05132])
    args[3] = replace(args[3], x=.73256, y=-.04416)
    body = np.eye(4)
    body[:2, :2] = [[0., 1.], [-1., 0.]]
    body[:2, 3] = [.8442, -.30274]
    opts, _ = scale_transfer_candidates(*args, aligned_placements=True, scale_entry_search=True,
                                        right_printer_body=body)
    assert any(np.allclose(c['scale_place'][:2, 3], [.73256, -.03216]) for c in opts)
