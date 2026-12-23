import json
import numpy as np
import pytest
from rebot_vr_mock import tri_view as tv


@pytest.mark.parametrize('view,direction',[('front',[-1,0]),('right',[0,-1])])
def test_views_use_table_axes_and_look_at_object(view,direction):
    centre=np.array([.35,.02,.0256])
    cameras=list(tv.camera_candidates(centre,view))
    assert cameras
    for camera in cameras:
        delta=camera[:3,3]-centre
        np.testing.assert_allclose(delta[:2]/np.linalg.norm(delta[:2]),direction,atol=1e-10)
        assert 29.99<=np.rad2deg(np.arctan2(np.linalg.norm(delta[:2]),delta[2]))<=45.01
        np.testing.assert_allclose(camera[:3,2],-delta/np.linalg.norm(delta),atol=1e-10)
        assert np.linalg.det(camera[:3,:3])==pytest.approx(1.)


def test_bad_third_view_cannot_be_hidden_by_two_good_views():
    good=dict(target_depth_coverage_within_5mm=.95,overlapping_depth_residual_mm=[1.,2.,3.])
    bad={**good,'target_depth_coverage_within_5mm':.6}
    candidates=[{'views':[good,good,bad]},{'views':[good,good,good]}]
    assert tv.select_pose(candidates,dict(min_coverage=.8,max_median_mm=3.))==1
    with pytest.raises(ValueError,match='three'):tv.select_pose(candidates[:1],dict(min_coverage=.8,max_median_mm=3.))


def test_depth_metrics_count_missing_render_as_mismatch():
    depth=np.full((10,10),.2);mask=np.ones((10,10),bool);render=depth.copy();render[:3]=0
    result=tv.depth_metrics(render,depth,mask)
    assert result['target_depth_coverage_within_5mm']==pytest.approx(.7)
    assert result['overlapping_depth_residual_mm'][0]==0


def test_coverage_only_criteria_accept_exact_half_and_rank_by_fit():
    criteria=dict(min_coverage=.5,max_median_mm=None)
    half=dict(target_depth_coverage_within_5mm=.5,overlapping_depth_residual_mm=[4.,6.,7.])
    better={**half,'target_depth_coverage_within_5mm':.6}
    assert tv.select_pose([{'views':[half]*3}],criteria)==0
    assert tv.select_pose([{'views':[half]*3},{'views':[better]*3}],criteria)==1
    bad={**half,'target_depth_coverage_within_5mm':.499999}
    with pytest.raises(ValueError):tv.select_pose([{'views':[half,half,bad]}],criteria)


@pytest.mark.parametrize('residual',[None,[float('nan'),6.,7.],[-1.,6.,7.]])
def test_coverage_only_still_requires_valid_depth_measurements(residual):
    view=dict(target_depth_coverage_within_5mm=.6,overlapping_depth_residual_mm=residual)
    with pytest.raises(ValueError):
        tv.select_pose([{'views':[view]*3}],dict(min_coverage=.5,max_median_mm=None))


def test_camera_set_must_have_three_distinct_views():
    c=np.array([.35,0.,.025]);top=np.eye(4);top[:3,3]=c+[0,0,.22]
    top[:3,:3]=np.diag([1.,-1.,-1.])
    front=next(tv.camera_candidates(c,'front'));right=next(tv.camera_candidates(c,'right'))
    tv.validate_cameras([top,front,right])
    with pytest.raises(ValueError,match='distinct'):tv.validate_cameras([top,top,right])


def test_multiview_result_rejects_changed_second_capture(tmp_path):
    captures=[]
    for i in range(3):
        p=tmp_path/str(i);p.mkdir();(p/'rgbd.npz').write_bytes(b'data');(p/'registered-metadata.json').write_text('{}')
        (p/'yolo').mkdir();(p/'yolo/target-mask.npy').write_bytes(b'mask');captures.append(p)
    source=tv.source_records(captures)
    tv.validate_sources(source,captures)
    (captures[1]/'registered-metadata.json').write_text('{"changed":true}')
    with pytest.raises(ValueError,match='changed'):tv.validate_sources(source,captures)


def test_tight_utm_multiview_positions_have_a_clear_optical_ray():
    from rebot_vr_mock.grasp_search import Region
    region=Region(x=-.285,y=.01,z=.08,size=.148,depth=.148,circle=True,
                  surface='utm_platen',ceiling=.032)
    center=np.array([-.272, .003, .094])
    choices=[list(tv.camera_candidates(center,view,region=region)) for view in tv.VIEWS]
    assert all(choices)
    for batch in choices:
        for camera in batch:
            delta=camera[:3,3]-center
            crossing=center+delta*(region.z+region.ceiling-center[2])/delta[2]
            assert camera[2,3]<region.z+region.ceiling or np.linalg.norm(crossing[:2]-[region.x,region.y])>.074
            np.testing.assert_allclose(camera[:3,2],-delta/np.linalg.norm(delta))
    tv.validate_cameras([batch[0] for batch in choices])
