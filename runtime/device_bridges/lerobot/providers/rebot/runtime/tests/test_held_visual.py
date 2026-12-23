import importlib.util
import numpy as np
import pytest
from scipy.spatial.transform import Rotation

def module():
    assert importlib.util.find_spec('rebot_vr_mock.held_visual') is not None, 'Missing measured held-object centre update'
    from rebot_vr_mock import held_visual
    return held_visual

def result():
    t=np.eye(4);t[:3,3]=[.49,-.01,.24]
    return dict(held=True,object_world=t.tolist(),mesh_bounds_m=[[0,0,0],[.02,.02,.02]],target_depth_coverage_within_5mm=.96,overlapping_depth_residual_mm=[1.2,3.,4.])

def test_observed_mesh_origin_converts_to_center_without_changing_numbered_axes():
    p=np.eye(4);p[:3,:3]=Rotation.from_euler('x',.3).as_matrix();p[:3,3]=[.51,.01,.27]
    got,delta=module().measured_center_update(p,result())
    assert np.allclose(got[:3,3],[.5,0,.25])
    assert np.allclose(got[:3,:3],p[:3,:3])
    assert np.allclose(delta,[-.01,-.01,-.02])
    assert np.allclose(p[:3,3],[.51,.01,.27])

@pytest.mark.parametrize('field,value', [('held',False),('target_depth_coverage_within_5mm',.2),('overlapping_depth_residual_mm',[12.,15.,18.])])
def test_bad_visual_fit_cannot_move_attachment(field,value):
    r=result();r[field]=value;p=np.eye(4);p[:3,3]=[.5,0,.25]
    with pytest.raises(ValueError):module().measured_center_update(p,r)

def test_far_or_nonfinite_detection_is_not_a_local_correction():
    p=np.eye(4);p[:3,3]=[1.,0,.25]
    with pytest.raises(ValueError):module().measured_center_update(p,result())
    r=result();r['object_world'][0][3]=float('nan')
    with pytest.raises(ValueError):module().measured_center_update(p,r)

def test_held_pose_is_not_projected_down_to_table():
    p=np.eye(4);p[2,3]=.25
    got,support=module().observation_pose(p,np.array([[0,0,0],[.02,.02,.02]]),held=True,tolerance_m=.003)
    assert np.allclose(got,p) and support['applied'] is False
