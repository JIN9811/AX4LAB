import numpy as np
from printer_entrance_registration import register_entrance


def split_edge(*,both=False, shift=.017, misfit=0.):
    z,x=np.meshgrid(np.arange(82)*.001+.200,np.linspace(.163,.184,22),indexing='ij')
    unstable=np.where(z<.240,shift,0.)
    r=np.stack([x+unstable+misfit,np.full_like(x,-.223),z],axis=2)
    l=np.stack([-x-(unstable if both else 0),np.full_like(x,-.223),z],axis=2)
    points=np.concatenate((l,r),axis=1)
    return register_entrance(points, np.ones(points.shape[:2],dtype=bool),np.eye(4),np.eye(4),.14)


def test_one_unsteady_edge_keeps_measured_depth_without_fitting_x():
    delta,report=split_edge()
    assert report['accepted'] and report['edge_spread_m'] > .005
    assert report['method']=='printer_bilateral_front_v1'
    assert report['observed_dof']==['y','yaw'] and report['unobserved_dof']==['x']
    np.testing.assert_allclose(delta[:3,3],[0,.02,0],atol=1e-9)
    np.testing.assert_allclose(delta[:3,:3],np.eye(3),atol=1e-9)


def test_inconsistent_opening_or_no_stable_edge_does_not_move_the_frame():
    for changes in [dict(both=True,shift=.013),dict(shift=.042),dict(misfit=.039)]:
        delta,report=split_edge(**changes)
        assert not report['accepted']
        np.testing.assert_array_equal(delta,np.eye(4))
