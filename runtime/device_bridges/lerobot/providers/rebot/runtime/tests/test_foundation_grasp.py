"""Metric object pose is shared by TCP generation and collision/placement."""
import numpy as np
import pytest
from rebot_vr_mock import foundation_grasp as fg


def fixture():
    # Arbitrary CAD +Y points up, as in the actual FoundationPose result.
    t=np.eye(4);t[:3,:3]=[[0,0,1],[1,0,0],[0,1,0]];t[:3,3]=[.6,.02,.016]
    return t,np.array([[-.015]*3,[.015]*3])


def test_non_centered_mesh_box_and_points_share_object_frame():
    t,b=fixture();b+=np.array([.03,.02,-.01]);g=fg.model_geometry(t,b)
    expected=t[:3,:3]@b.mean(0)+t[:3,3]
    np.testing.assert_allclose(np.array(g['box_world'])[:3,3],expected)
    np.testing.assert_allclose(g['dimensions_m'],[.032]*3)
    corners=np.array(g['corners_world']);np.testing.assert_allclose(corners.mean(0),expected)
    assert np.all(np.abs((corners-expected)@t[:3,:3])<np.array(g['dimensions_m'])/2)


def test_tcp_candidates_center_coupled_jaws_on_model():
    t,b=fixture();options=fg.model_candidates(t,b)
    assert len(options)==28
    for c in options:
        target,pre=np.array(c['target']),np.array(c['pre']);r=target[:3,:3]
        # Equal carriage travel keeps the model midpoint on the TCP.
        np.testing.assert_allclose(target[:3,3],t[:3,3])
        np.testing.assert_allclose(r.T@r,np.eye(3),atol=1e-10)
        assert np.linalg.det(r)==pytest.approx(1.) and r[2,0]<0
        np.testing.assert_allclose(pre[:3,3]-target[:3,3],-.08*r[:,0])
        assert c['width_m']==pytest.approx(.03)
    # Object orientation cannot be treated as the fingertip TCP orientation.
    assert not np.allclose(options[0]['target'],t)


@pytest.mark.parametrize('bad', ['nan','reflection','millimetres','zero_extent'])
def test_invalid_geometry_is_rejected(bad):
    t,b=fixture()
    if bad=='nan':t[0,3]=np.nan
    elif bad=='reflection':t[:3,0]*=-1
    elif bad=='millimetres':b*=1000
    else:b[1,0]=b[0,0]
    with pytest.raises(ValueError):fg.model_geometry(t,b)


def test_depth_gate_does_not_trust_network_score_or_unoccluded_iou():
    good=dict(target_depth_coverage_within_5mm=.86,overlapping_depth_residual_mm=[1.7,5.2,6.7],model_score=77.,silhouette_iou=.46)
    fg.validate_depth_fit(good,min_coverage=.8,max_median_mm=3.)
    for change in [dict(target_depth_coverage_within_5mm=.2),dict(overlapping_depth_residual_mm=[9,10,11]),dict(overlapping_depth_residual_mm=None),dict(target_depth_coverage_within_5mm=float('nan'))]:
        with pytest.raises(ValueError):fg.validate_depth_fit({**good,**change},min_coverage=.8,max_median_mm=3.)


def test_result_bound_to_exact_capture_and_camera_registration(tmp_path):
    import json,hashlib
    capture=tmp_path/'capture';capture.mkdir()
    (capture/'rgbd.npz').write_bytes(b'original RGBD')
    meta=capture/'registered-metadata.json';meta.write_text('{}')
    t,b=fixture()
    result=dict(accepted=True,capture=str(capture.resolve()),rgbd_sha256=hashlib.sha256((capture/'rgbd.npz').read_bytes()).hexdigest(),metadata_sha256=hashlib.sha256(meta.read_bytes()).hexdigest(),object_world=t.tolist(),mesh_bounds_m=b.tolist(),geometry=fg.model_geometry(t,b),target_depth_coverage_within_5mm=.9,overlapping_depth_residual_mm=[1,2,3],config={'depth_fit':{'min_coverage':.8,'max_median_mm':3.}})
    path=tmp_path/'result.json';path.write_text(json.dumps(result))
    assert fg.load_result(path,capture)['accepted']
    meta.write_text('{"changed":true}')
    with pytest.raises(ValueError,match='registration'):fg.load_result(path,capture)
    meta.write_text('{}');result['geometry']['box_world'][0][3]+=.1;path.write_text(json.dumps(result))
    with pytest.raises(ValueError,match='geometry'):fg.load_result(path,capture)


def test_table_clearance_limits_only_extra_margin_not_cad_pose_or_size():
    t,b=fixture();t[2,3]=.0157
    g=fg.model_geometry(t,b,margin_m=.001,table_z=0.)
    corners=np.array(g['corners_world']);box=np.array(g['box_world']);dims=np.array(g['dimensions_m'])
    assert g['margin_m']<.001 and g['margin_m']>=0
    np.testing.assert_array_equal(g['object_world'],t)
    np.testing.assert_allclose(dims-2*g['margin_m'],[.03]*3)
    assert box[2,3]-abs(box[2,:3])@(dims/2)>0
    t[2,3]=.014
    with pytest.raises(ValueError,match='table'):fg.model_geometry(t,b,table_z=0.)


def test_submillimetre_table_overlap_corrects_only_height_and_keeps_full_cad():
    t,b=fixture();t[2,3]=.014563239383
    corrected,info=fg.table_supported_pose(t,b,tolerance_m=.001)
    np.testing.assert_array_equal(corrected[:2],t[:2])
    np.testing.assert_array_equal(corrected[:3,:3],t[:3,:3])
    assert corrected[2,3]==pytest.approx(.015001)
    assert info['translation_z_m']==pytest.approx(.000437760617)
    assert info['numerical_clearance_m']==1e-6
    assert info['raw_bottom_m']==pytest.approx(-.000436760617)
    geometry=fg.model_geometry(corrected,b,table_z=0.)
    assert np.min(np.array(geometry['corners_world'])[:,2])>=0
    np.testing.assert_allclose(geometry['dimensions_m'],[.03]*3)
    for candidate in fg.model_candidates(corrected,b):
        target=np.array(candidate['target'])
        np.testing.assert_allclose(target[:3,3],corrected[:3,3])


def test_25_6mm_initial_pick_centers_pinned_finger_tip_surfaces_for_both_arms():
    import xml.etree.ElementTree as ET
    from pathlib import Path
    from rebot_vr_mock.model import build_model
    from rebot_vr_mock.handover_grasp import HandoverGeometry
    package=Path(__file__).resolve().parents[1]/'src/rebot_vr_mock'
    model=ET.fromstring(build_model(package/'vendor')[0]);fingers=HandoverGeometry(model,package)
    t,b=fixture();b=np.array([[0.,0.,0.],[.0256]*3])
    center=t[:3,:3]@b.mean(0)+t[:3,3]
    # Encoder values for a 25.6 mm tip gap, independent of candidate metadata.
    values=((.0256-.00014646)/2,)*2
    for candidate in fg.model_candidates(t,b):
        target=np.array(candidate['target'])
        for side in ('left','right'):
            edges=[]
            for finger,value,sign in zip(('left','right'),values,(1,-1)):
                parts,axis=fingers.parts[side,finger];c,h=parts[-1]
                edges.append(c[1]+sign*h[1]+axis[1]*value)
            assert abs(edges[1]-edges[0])==pytest.approx(.0256,abs=1e-6)
            midpoint=sum(edges)/2
            np.testing.assert_allclose(target[:3,3]+target[:3,1]*midpoint,center,atol=1e-6)


def test_table_tolerance_does_not_accept_larger_overlap_or_pull_down_valid_pose():
    t,b=fixture();t[2,3]=.01399
    with pytest.raises(ValueError,match='tolerance'):fg.table_supported_pose(t,b,tolerance_m=.001)
    t[2,3]=.016
    corrected,info=fg.table_supported_pose(t,b,tolerance_m=.001)
    np.testing.assert_array_equal(corrected,t)
    assert info['translation_z_m']==0


@pytest.mark.parametrize('gap', [0.,5e-7])
def test_exact_table_contact_retains_numerical_clearance(gap):
    t,b=fixture();t[2,3]=.015+gap
    corrected,info=fg.table_supported_pose(t,b,tolerance_m=0.)
    assert corrected[2,3]==pytest.approx(.015001)
    assert info['translation_z_m']==pytest.approx(1e-6-gap)
