"""TCP from fresh measured joints and pinned URDF; no delayed TF round trip."""
from pathlib import Path
import xml.etree.ElementTree as E
import numpy as np
from scipy.spatial.transform import Rotation
from .control import Pose
from .model import MOUNTS, MOUNT_PITCH

class MeasuredKinematics:
    def __init__(self,urdf):
        root=E.parse(urdf).getroot();by_child={j.find('child').get('link'):j for j in root.findall('joint')}
        chain=[];child='gripper_end'
        while child!='base_link':
            j=by_child[child];origin=j.find('origin')
            transform=np.eye(4)
            if origin is not None:
                transform[:3,3]=np.fromstring(origin.get('xyz','0 0 0'),sep=' ')
                transform[:3,:3]=Rotation.from_euler('xyz',np.fromstring(origin.get('rpy','0 0 0'),sep=' ')).as_matrix()
            axis=j.find('axis')
            chain.append((j.get('name'),j.get('type'),transform,None if axis is None else np.fromstring(axis.get('xyz'),sep=' ')))
            child=j.find('parent').get('link')
        self.chain=list(reversed(chain))
    def tcp(self,joints):
        if len(joints)<6 or not np.isfinite(joints[:6]).all():raise ValueError('Incomplete measured pose')
        transform=np.eye(4)
        for name,kind,origin,axis in self.chain:
            transform=transform@origin
            if kind=='revolute':
                rotation=np.eye(4);rotation[:3,:3]=Rotation.from_rotvec(axis*joints[int(name[5:])-1]).as_matrix()
                transform=transform@rotation
        return Pose(tuple(transform[:3,3]),tuple(Rotation.from_matrix(transform[:3,:3]).as_quat()))
    def base_from_world(self,side):
        xyz,yaw=MOUNTS[side];rotation=Rotation.from_euler('xyz',[0.,MOUNT_PITCH,yaw]).inv()
        return Pose(tuple(rotation.apply(-np.array(xyz))),tuple(rotation.as_quat()))
