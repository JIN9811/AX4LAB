"""Re-evaluate a proven joint path with the measured receiver attachment."""
import copy
import numpy as np
from .grasp_geometry import fk
from .bimanual_reorient import rigid
from .point_place import release_check
from scipy.spatial.transform import Rotation


def reuse_pose_intents(seed,cached,reference):
    """Reuse selected task poses, always replan joints from the current seed."""
    result=copy.deepcopy(seed)
    if (cached.get('holder')!=seed['holder'] or cached.get('face')!=seed['face']
            or not np.allclose(cached.get('point',[]),seed['point'],atol=1e-8,rtol=0)
            or not np.allclose(cached.get('reference',[]),reference,atol=1e-8,rtol=0)):
        return result
    result.update(remaining_stages=copy.deepcopy(cached['stages']),pose_replan=True,contact_sides=[seed['holder']])
    return result


def pose_intent(stage,model,frames=fk):
    """Keep task geometry independent of one offline IK/joint-path solution."""
    if stage.get('pose_intent') is not None:return copy.deepcopy(stage['pose_intent'])
    side=stage['side'];q=dict(stage['start']);q.update(zip(stage['joint_names'],stage['positions'][-1]))
    tcp=frames(model,q)[side+'_tcp'];holder=stage['holder']
    if stage['name'].endswith('_home'):
        return {'kind':'home','joints':dict(zip(stage['joint_names'],stage['positions'][-1]))}
    if stage['name'] in ('receiver_pre','receiver_approach'):
        world=frames(model,q)[holder+'_tcp']@np.array(stage['relative'])
        return {'kind':'receiver','object_tcp':(np.linalg.inv(world)@tcp).tolist()}
    if side==holder:
        return {'kind':'object','world':(tcp@np.array(stage['relative'])).tolist()}
    return {'kind':'world','tcp':tcp.tolist()}


def pose_target(intent,holder,relative,frames):
    if intent['kind']=='receiver':
        return frames[holder+'_tcp']@relative@np.array(intent['object_tcp'])
    if intent['kind']=='object':return np.array(intent['world'])@np.linalg.inv(relative)
    if intent['kind']=='world':return np.array(intent['tcp'])
    raise ValueError('Home uses official joint goal')


def compensated_pose(goal,retained,measured):
    """Replan the residual through MoveIt without resetting the support target."""
    delta=retained[:3,3]-measured[:3,3]
    rotation=measured[:3,:3].T@retained[:3,:3]
    if np.linalg.norm(goal[:3,3]-measured[:3,3])>.015 or Rotation.from_matrix(rotation).magnitude()>np.deg2rad(5):
        raise ValueError('Measured pose correction exceeds 15 mm / 5 deg')
    # Bound the applied bias even if a previous retained command is slightly
    # farther from the actual pose than the current goal is. Re-measure next.
    distance=np.linalg.norm(delta)
    if distance>.015:delta*=.015/distance
    out=goal.copy();out[:3,3]+=delta;out[:3,:3]=goal[:3,:3]@rotation
    return out


def rebase_remaining(stages,q,holder,relative,model,point,face,dimensions,frames=fk,world=None,arm_plan=None):
    q=dict(q);relative=rigid(relative).copy() if holder else None
    world=frames(model,q)[holder+'_tcp']@relative if holder else rigid(world).copy();out=[]
    for original in stages:
        s=copy.deepcopy(original)
        if s['kind']=='motion':
            s['start']=dict(q);s['holder']=holder;s['relative']=None if relative is None else relative.tolist()
            s['world']=(frames(model,q)[holder+'_tcp']@relative if holder else world).tolist()
            names=s['joint_names'];positions=np.array(s['positions'],float)
            if '_gripper_' in names[0]:
                # Actual contact width replaces the ideal cube contact width.
                # Only the opening's start changes; motor target and arm path do not.
                delta=np.array([q[n] for n in names])-positions[0]
                times=np.array(s['times']);alpha=(times-times[0])/(times[-1]-times[0])
                positions+=(1-alpha[:,None])*delta
            elif arm_plan is not None:
                s['pose_intent']=pose_intent(original,model,frames=frames)
                positions,times=arm_plan(s,q,holder,relative,world)
                positions=np.array(positions,float);s['times']=list(times)
            elif max(abs(q[n]-positions[0,i]) for i,n in enumerate(names))>1e-4:
                raise ValueError('Arm path changed during measured attachment audit')
            if s['name']=='place_open':
                release_check(frames(model,q)[holder+'_tcp'],relative,dimensions,point,(face-1)//2,1 if face%2 else -1)
            s['positions']=positions.tolist();q.update(zip(names,positions[-1]));world=frames(model,q)[holder+'_tcp']@relative if holder else world
        else:
            s['q']=dict(q)
            if s['name']=='transfer':
                receiver=s['holder'];world=frames(model,q)[holder+'_tcp']@relative
                relative=np.linalg.inv(frames(model,q)[receiver+'_tcp'])@world;holder=receiver
            elif s['name']=='release':
                world=frames(model,q)[holder+'_tcp']@relative
                world[2,3]=point[2]+float(abs(world[2,:3])@np.array(dimensions))/2+1e-6
                relative=None;holder=None
            else:raise ValueError('Unknown ownership in remaining route')
            s['holder']=holder;s['relative']=None if relative is None else relative.tolist();s['world']=world.tolist()
        out.append(s)
    return out
