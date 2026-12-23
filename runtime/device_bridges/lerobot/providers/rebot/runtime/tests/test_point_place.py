import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from rebot_vr_mock.point_place import TOUCHDOWN_MARGIN_M, placement_targets, release_check, validate_point


def test_offset_rotated_grasp_places_selected_face_flat_at_requested_point():
    relative=np.eye(4);relative[:3,:3]=Rotation.from_euler('xyz',[.3,-.4,.2]).as_matrix();relative[:3,3]=[.03,-.01,.02]
    reference=np.eye(4);reference[:3,:3]=Rotation.from_euler('xyz',[.13,-.09,.7]).as_matrix()
    result=placement_targets(relative,reference,[.03,.04,.05],[.55,-.1,0.])
    reached=result['final']@relative
    np.testing.assert_allclose(reached,result['object_final'],atol=1e-12)
    np.testing.assert_allclose(reached[:3,2],[0,0,1],atol=1e-12)
    np.testing.assert_allclose(reached[:3,3],[.55,-.1,.025 + TOUCHDOWN_MARGIN_M],atol=1e-12)
    np.testing.assert_allclose(result['pre'][:3,3]-result['final'][:3,3],[0,0,.055])
    assert result['object_settled'][2,3]==pytest.approx(.025)
    assert release_check(result['final'],relative,[.03,.04,.05],[.55,-.1,0.],result['face_axis'],result['face_sign'], contact=True)['minimum_gap_m']==pytest.approx(TOUCHDOWN_MARGIN_M)


def test_negative_model_y_face_is_supported_and_elevated_surface_is_respected():
    reference=np.eye(4);reference[:3,:3]=Rotation.from_euler('x',-np.pi/2+.05).as_matrix()
    result=placement_targets(np.eye(4),reference,[.03,.04,.05],[.6,.1,.083],yaw=np.pi/2)
    assert result['face_axis']==1 and result['face_sign']==-1
    np.testing.assert_allclose(result['object_final'][:3,1],[0,0,-1],atol=1e-12)
    assert result['object_final'][2,3]==pytest.approx(.103 + TOUCHDOWN_MARGIN_M)


@pytest.mark.parametrize('point',[[np.nan,0,0],[.4,0,-.001],[1.,0,0],[.4,.5,0],[.4,0]])
def test_invalid_or_off_table_points_are_rejected(point):
    with pytest.raises(ValueError):validate_point(point)


def test_release_rejects_low_corner_and_tilt_before_opening():
    r=placement_targets(np.eye(4),np.eye(4),[.03]*3,[.55,0,0])
    bad=r['final'].copy();bad[2,3]+=.004
    with pytest.raises(ValueError,match='clearance'):release_check(bad,np.eye(4),[.03]*3,[.55,0,0],2,1,contact=True)
    bad=r['final'].copy();bad[:3,:3]=Rotation.from_euler('x',.2).as_matrix()
    with pytest.raises(ValueError,match='level'):release_check(bad,np.eye(4),[.03]*3,[.55,0,0],2,1,contact=True)


def test_box_footprint_must_fit_table_and_attachment_must_be_rigid():
    with pytest.raises(ValueError,match='footprint'):placement_targets(np.eye(4),np.eye(4),[.03]*3,[.001,0,0])
    bad=np.eye(4);bad[0,0]=2
    with pytest.raises(ValueError):placement_targets(bad,np.eye(4),[.03]*3,[.5,0,0])

def test_utm_uses_registered_height_and_requires_the_whole_footprint_on_platen():
    center=[-.285,.01,.089]
    dims=[.05,.05,.05]
    result=placement_targets(np.eye(4),np.eye(4),dims,center,support_radius=.074)
    assert result['object_settled'][2,3]==pytest.approx(.114)
    assert result['object_final'][2,3]==pytest.approx(.114+TOUCHDOWN_MARGIN_M)
    with pytest.raises(ValueError,match='footprint'):
        placement_targets(np.eye(4),np.eye(4),[.13,.1,.05],center,support_radius=.074)
