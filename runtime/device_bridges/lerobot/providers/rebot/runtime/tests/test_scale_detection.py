import math
import numpy as np
import pytest
from rebot_vr_mock.scale_detection import detect_scale,consistent_detections
from rebot_vr_mock.scale_scene import validated_pose

def result(x=.67,y=-.32,yaw=0):return dict(detected=True,world_scale=validated_pose(x,y,yaw).tolist())
def test_no_blue_fascia_or_depth_never_matches():
    rgb=np.full((80,100,3),200,np.uint8);xyz=np.zeros((80,100,3))
    assert not detect_scale(rgb,xyz,np.eye(4))['detected']
def test_invalid_camera_transform_rejected():
    t=np.eye(4);t[0,0]=2
    with pytest.raises(ValueError):detect_scale(np.zeros((10,10,3),np.uint8),np.zeros((10,10,3)),t)
def test_consensus_rejects_miss_or_inconsistent_capture():
    with pytest.raises(ValueError):consistent_detections([result(),result(),dict(detected=False)])
    with pytest.raises(ValueError):consistent_detections([result(),result(),result(x=.62)])
    with pytest.raises(ValueError):consistent_detections([result(),result(),result(yaw=.3)])
def test_consensus_wraps_yaw_and_retains_three_observations():
    r=consistent_detections([result(yaw=math.pi-.01),result(yaw=-math.pi+.01),result(yaw=math.pi)])
    assert r['observations']==3 and r['yaw_spread_rad']<.02


def test_asymmetric_display_hole_does_not_shift_fascia_geometric_center():
    # The LCD removes blue pixels on one side; its outer fascia stays unchanged.
    x,y=np.meshgrid(np.linspace(.45,.80,351),np.linspace(-.45,-.15,301))
    rgb=np.full((*x.shape,3),180,np.uint8)
    z=np.zeros(x.shape)
    panel=(abs(x-.546)<.020)&(abs(y+.3)<.070)
    rgb[panel]=[0,80,220];z[panel]=.060
    hole=(abs(x-.546)<.015)&(y>-.325)&(y<-.24)
    rgb[hole]=[25,25,25]
    radius=np.hypot(x-.650,y+.3)
    pan=radius<.065;rgb[pan]=[230,230,230];z[pan]=.083
    rim=(radius>.063)&pan;rgb[rim]=[40,40,40]
    xyz=np.stack([x,y,z+.2],axis=-1)
    world_camera=np.eye(4);world_camera[2,3]=-.2
    detected=detect_scale(rgb,xyz,world_camera)
    assert detected['detected']
    pose=np.array(detected['world_scale'])
    assert abs(math.atan2(pose[1,0],pose[0,0]))<math.radians(2)
    assert abs(pose[1,3]+.3)<.003
