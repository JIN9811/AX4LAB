"""Carriages must remain inside the pinned end-stop envelope at full open."""
import xml.etree.ElementTree as E
import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from rebot_vr_mock.gripper_width import open_position
from rebot_vr_mock.model import build_model
from rebot_vr_mock.workcell import data_root
from rebot_vr_mock.hardware_observation import positions_to_joints

def vertices(mesh):
 p=data_root()/mesh.split('package://rebot_vr_mock/')[1];d=p.read_bytes();count=int.from_bytes(d[80:84],'little')
 return np.ndarray((count,3,3),dtype='<f4',buffer=d,offset=96,strides=(50,12,4)).reshape(-1,3)

@pytest.mark.parametrize('arm',['left','right'])
def test_both_carriages_stay_inside_end_stops_at_full_encoder_open(arm):
 root=E.fromstring(build_model(data_root()/'vendor')[0])
 end=root.find(f"link[@name='{arm}_gripper_end']/visual/geometry/mesh")
 envelope=vertices(end.get('filename'))[:,1]
 names,q=positions_to_joints(arm,[0.]*6+[open_position(arm)]);positions=dict(zip(names,q))
 for i,jaw in [(1,'left'),(2,'right')]:
  joint=root.find(f"joint[@name='{arm}_gripper_joint{i}']");o=joint.find('origin')
  rotation=Rotation.from_euler('xyz',list(map(float,o.get('rpy').split()))).as_matrix()
  offset=np.array(list(map(float,o.get('xyz').split())))
  link=root.find(f"link[@name='{arm}_gripper_{jaw}']")
  mesh=next(m for m in link.findall('visual/geometry/mesh') if 'cnc_' in m.get('filename'))
  points=(vertices(mesh.get('filename'))+[0,0,positions[joint.get('name')]])@rotation.T+offset
  assert points[:,1].min()>=envelope.min()
  assert points[:,1].max()<=envelope.max()
  assert float(joint.find('limit').get('upper'))==pytest.approx(.05)
