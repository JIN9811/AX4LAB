import numpy as np
import pytest
from rebot_vr_mock.scale_detection import detect_scale

def test_ray_render_two_distinct_views_find_same_pose(tmp_path):
    from rebot_vr_mock.object_render import render_capture
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]
    pose=np.eye(4);pose[:3,3]=[.67,-.27,0]
    captures=[]
    for x in (.62,.72):
        cam=np.eye(4);cam[:3,:3]=np.diag([1,-1,-1]);cam[:3,3]=[x,-.27,.42]
        rgb,xyz,k=render_capture(root/'assets/cas_mwii_plus_300/preview_mesh.npz',pose,cam)
        result=detect_scale(rgb,xyz,cam)
        assert result['detected'],result
        assert np.linalg.norm(np.array(result['world_scale'])[:3,3]-pose[:3,3])<.005
        captures.append(xyz)
    assert not np.allclose(*captures,equal_nan=True)

def test_scan_lease_blocks_other_clients_and_stays_blocked_when_stale():
    from rebot_vr_mock.object_lease import ScanLease
    lease=ScanLease()
    assert lease.allows('',0)
    assert not lease.request('claim','job',0,busy=True)['accepted']
    assert lease.request('claim','job',0,busy=False)['accepted']
    assert not lease.allows('',1)
    assert lease.allows('object-scan:job',1)
    assert not lease.allows('object-scan:job',7)
    assert not lease.request('claim','other',7,busy=False)['accepted']
    assert not lease.request('release','job',7,busy=True)['accepted']
    assert lease.request('release','job',7,busy=False)['accepted']
    assert lease.allows('',8)
