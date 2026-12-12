import numpy as np
import pytest
from table_alignment import table_center_depth


def test_table_center_uses_surface_depth_without_moving_to_patch_centroid():
    y,x=np.mgrid[10:24,10:24];uv=np.c_[x.ravel(),y.ravel()]/32
    depth=1.205;points=np.c_[(x.ravel()-16)*depth/100,(y.ravel()-16)*depth/100,np.full(x.size,depth)]
    data=dict(xyz_m=points,uv=uv,rgb=np.full((32,32,3),[200,145,70],dtype=np.uint8))
    meta=dict(depth_to_color=dict(rotation=np.eye(3).ravel(),translation=[0,0,0]),
              intrinsics=dict(fx=100,fy=100,ppx=16,ppy=16,coeffs=[0]*5))
    tf=np.eye(4);tf[:3,:3]=np.diag([1,-1,-1]);tf[:3,3]=[.45,0,1.2]
    center,report=table_center_depth(data,meta,tf)
    np.testing.assert_allclose(center,[0,0,depth],atol=1e-12)
    assert report['source']=='table_center_native_depth'
    # An object 50 mm above the table must not become the camera's height datum.
    data['xyz_m'][:,2]=1.15
    center,report=table_center_depth(data,meta,tf)
    np.testing.assert_allclose(center,[0,0,1.2],atol=1e-12)
    assert report['source']=='observed_table_plane'
