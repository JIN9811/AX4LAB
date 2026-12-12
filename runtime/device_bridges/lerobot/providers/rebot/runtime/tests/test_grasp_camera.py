from pathlib import Path
import xml.etree.ElementTree as E
import numpy as np
import pytest
from rebot_vr_mock.model import build_model

VENDOR = Path(__file__).parents[1]/'src/rebot_vr_mock/vendor'

def test_both_camera_optical_chains_and_meshes_exist():
    root=E.fromstring(build_model(VENDOR)[0])
    for side in ('left','right'):
        assert root.find(f"link[@name='{side}_camera_color_optical_frame']") is not None
        j=root.find(f"joint[@name='{side}_gripper_to_mount']")
        assert j.find('parent').get('link')==side+'_gripper_end'
        assert j.find('origin').get('xyz')=='-0.1201 0.0003 0.0507'
        assert root.find(f"link[@name='{side}_camera_mount_link']/collision") is not None
    for mesh in root.findall('.//mesh'):
        assert (VENDOR.parent / mesh.get('filename').split('package://rebot_vr_mock/')[1]).is_file()

def test_grasp_approach_and_optical_axes():
    from rebot_vr_mock.grasp_geometry import grasp_targets, fk, CAMERA_SERIALS
    root=E.fromstring(build_model(VENDOR)[0])
    assert CAMERA_SERIALS['left']=='262622274935'
    poses=fk(root, {})
    assert np.allclose(poses['left_camera_color_optical_frame'][:3,:3].T @ poses['left_camera_color_optical_frame'][:3,:3],np.eye(3))
    g=np.r_[.9,.04,.02,.03,np.eye(3).ravel(),[.1,.2,.3],-1]
    tcp,pre=grasp_targets(g,np.eye(4),.08)
    # Official gripper_end/TCP approach is +X, fingers separate along Y.
    assert np.allclose(tcp[:3,0],[1,0,0])
    assert np.allclose(tcp[:3,1],[0,1,0])
    assert np.allclose(tcp[:3,3],[.13,.2,.3])
    assert np.allclose(pre[:3,3],[.05,.2,.3])
    assert np.isclose(np.linalg.det(tcp[:3,:3]),1)
    with pytest.raises(ValueError): grasp_targets(np.full(17,np.nan),np.eye(4),.08)
