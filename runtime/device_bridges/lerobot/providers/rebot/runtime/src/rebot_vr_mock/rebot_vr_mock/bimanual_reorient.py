"""Six CAD face poses and two-gripper ownership geometry (no actuator IO)."""
from dataclasses import dataclass
import itertools
import numpy as np
from scipy.spatial.transform import Rotation

FACE_NAMES={1:'+X',2:'-X',3:'+Y',4:'-Y',5:'+Z',6:'-Z'}
DOMAIN='176'

def virtual_domain(value):
    if str(value)!=DOMAIN:raise RuntimeError('Bimanual preview requires isolated ROS_DOMAIN_ID=176')

def rigid(value):
    t=np.asarray(value,float)
    if (t.shape!=(4,4) or not np.isfinite(t).all() or not np.allclose(t[3],[0,0,0,1]) or
        not np.allclose(t[:3,:3].T@t[:3,:3],np.eye(3),atol=1e-6) or not np.isclose(np.linalg.det(t[:3,:3]),1)):
        raise ValueError('Rigid transform required')
    return t

def face_rotation(face,yaw=0.):
    if face not in FACE_NAMES or not np.isfinite(yaw):raise ValueError('Face must be 1..6')
    axis=(face-1)//2;sign=1 if face%2 else -1
    normal=np.eye(3)[axis]*sign
    if normal[2]<-.999:r=Rotation.from_rotvec([np.pi,0,0]).as_matrix()
    elif normal[2]>.999:r=np.eye(3)
    else:r=Rotation.from_rotvec(np.cross(normal,[0.,0.,1.])*np.pi/2).as_matrix()
    return Rotation.from_euler('z',yaw).as_matrix()@r

def placed_object(face,point,edge,yaw=0.):
    p=np.asarray(point,float)
    if p.shape!=(3,) or not np.isfinite(p).all() or not .001<edge<.15 or p[2]<0:raise ValueError('Invalid placement')
    t=np.eye(4);t[:3,:3]=face_rotation(face,yaw);t[:3,3]=p+[0,0,edge/2]
    return t

def finger_positions(width):
    if not np.isfinite(width) or not .001<=width<=.08:raise ValueError('Jaw width outside 1..80mm')
    # Equal carriage travel; closed hard-tip gap from the pinned mesh.
    return ((width-.00014646)/2,)*2

def receiver_open_positions(side='left', *, standalone=False):
    if standalone:
        from .gripper_width import standalone_gripper
        mapping, opened, _ = standalone_gripper(side)
        return (mapping.motor_to_finger(opened),)*2
    # Use the existing manual full-open command for approach, not a cube-width
    # target that would narrow an already-open receiver before it moves in.
    from .planning_gripper import planning_gripper_target
    from .gripper_coordinates import motor_to_finger
    angle=planning_gripper_target(True,True,True,False,False,side=side)
    return (motor_to_finger(side,angle),)*2

def grasp_frames(edge,insertions=(.006,0.)):
    left,right=finger_positions(edge);bias=(right-left)/2
    result=[]
    for a,j in itertools.permutations(range(3),2):
        for sa,sj in itertools.product((1,-1),repeat=2):
            x=np.eye(3)[a]*sa;y=np.eye(3)[j]*sj
            for insertion in insertions:
                if not np.isfinite(insertion) or abs(insertion)>=edge/2:raise ValueError('Invalid fingertip insertion')
                g=np.eye(4);g[:3,:3]=np.column_stack([x,y,np.cross(x,y)]);g[:3,3]=x*insertion-y*bias
                result.append(dict(object_tcp=g.tolist(),approach_axis=a,approach_sign=sa,jaw_axis=j,jaw_sign=sj,insertion_m=insertion))
    return result

def transfer_relative(donor_tcp,donor_relative,receiver_tcp):
    return np.linalg.inv(rigid(receiver_tcp))@rigid(donor_tcp)@rigid(donor_relative)

@dataclass
class TransferState:
    holder:str
    def __post_init__(self):
        if self.holder not in ('left','right'):raise ValueError('Unknown holder')
    def transfer(self,receiver,grasp_confirmed):
        if receiver not in ('left','right') or receiver==self.holder or grasp_confirmed is not True:
            raise ValueError('Distinct receiver grasp must be confirmed before transfer')
        self.holder=receiver

def validate_path(current,names,positions,times,tolerance=1e-4):
    p=np.asarray(positions,float);t=np.asarray(times,float)
    if (not names or len(set(names))!=len(names) or p.shape!=(len(t),len(names)) or len(t)<2 or
        not np.isfinite(p).all() or not np.isfinite(t).all() or t[0]<0 or np.any(np.diff(t)<=0)):
        raise ValueError('Invalid joint trajectory')
    if any(n not in current for n in names) or np.max(abs(p[0]-[current[n] for n in names]))>tolerance:
        raise ValueError('Trajectory does not start at current state')

def validate_replay(data,model_config,point):
    if (data.get('success') is not True or data.get('simulation') is not True or
        data.get('physical_execution') is not False or data.get('domain')!=176 or
        data.get('model')!=model_config or data.get('face') not in FACE_NAMES or
        not np.allclose(data.get('point_m',[]),point,atol=1e-9,rtol=0)):
        raise ValueError('Replay does not match this virtual model/target')
    stages=data.get('stages',[])
    if not stages or stages[0].get('kind')!='motion':raise ValueError('Replay has no initial motion state')
    q=dict(stages[0]['start']);holder=None;previous=None
    for s in stages:
        expected=s['start'] if s['kind']=='motion' else s['q']
        if set(q)!=set(expected) or any(not np.isfinite(v) or abs(q[n]-v)>1e-4 for n,v in expected.items()):
            raise ValueError('Replay stage continuity failed')
        if s['kind']=='motion':
            if s.get('holder')!=holder:raise ValueError('Unannounced object ownership change')
            validate_path(q,s['joint_names'],s['positions'],s['times']);q.update(zip(s['joint_names'],s['positions'][-1]))
        elif s['kind']=='ownership':
            new=s['holder']
            if s['name']=='attach':
                if holder is not None or not previous or previous['name']!='donor_close' or new!=previous.get('side'):raise ValueError('Attach without closed donor')
            elif s['name']=='transfer':
                if not previous or previous['name']!='receiver_close' or new!=previous.get('side') or new==holder:raise ValueError('Transfer without receiver closure')
            elif s['name']=='release':
                if not previous or previous['name']!='place_open' or new is not None:raise ValueError('Release without open gripper')
            else:raise ValueError('Unknown ownership event')
            holder=new
            if holder is not None:rigid(s['relative'])
        else:raise ValueError('Unknown replay stage')
        previous=s
    return q
