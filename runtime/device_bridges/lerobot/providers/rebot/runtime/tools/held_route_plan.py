#!/usr/bin/env python3
"""Plan a live held specimen snapshot in domain 177; no physical interfaces."""
from rebot_vr_mock.gripper_assets import payload_attachments,replace_payload,contact_names
import argparse,base64,copy,hashlib,json,os
from pathlib import Path
import numpy as np
import rclpy
from rclpy.serialization import deserialize_message
from moveit_msgs.msg import PlanningScene
from moveit_msgs.srv import ApplyPlanningScene,GetPlanningScene,GetStateValidity
from reorient_task import ReorientTask
from reorient_planner import OBJECT,state_joints,set_joints
from grasp_place import matrix
from held_place import attachment_geometry
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.held_route import check_contacts,check_recovery
from rebot_vr_mock.handover_grasp import MIN_BITE_FRACTION,MIN_CLEARANCE_M,FRONT_LENGTH_M

ROOT=Path(__file__).resolve().parents[1]

class HeldRoutePlanner(ReorientTask):
    def __init__(self,root,output,seed):
        if os.environ.get('ROS_DOMAIN_ID')!='177':raise RuntimeError('Held planning requires isolated domain 177')
        self.tooling_locked=True  # This planner must reproduce the captured physical scene.
        super().__init__(root,output,domain='177',description=seed['description'])
        scene=deserialize_message(base64.b64decode(seed['scene_cdr']),PlanningScene)
        if seed['holder']:
            attached,relative,dims=attachment_geometry(scene.robot_state,seed['holder']);obj=attached.object
        else:
            if payload_attachments(scene.robot_state):raise RuntimeError('Released audit still has attachment')
            obj=next(o for o in scene.world.collision_objects if o.id=='grasp_search_specimen')
            relative=None;dims=np.array(obj.primitives[0].dimensions)
        if not np.allclose(dims,[self.edge]*3,atol=1e-8,rtol=0):raise RuntimeError('Held CAD dimensions differ from configured specimen')
        self.tooling=[copy.deepcopy(a) for a in scene.robot_state.attached_collision_objects if a not in payload_attachments(scene.robot_state)]
        self.q=state_joints(scene.robot_state);self.holder=seed['holder'];self.relative=relative
        self.world=fk(self.model,self.q)[self.holder+'_tcp']@relative if self.holder else matrix(obj.pose)@matrix(obj.primitive_poses[0]);self.contact_sides=list(seed.get('contact_sides',[self.holder]));self.stages=[]
        old=obj.id
        obj.id=OBJECT
        for obj in scene.world.collision_objects:
            if obj.id==old:raise RuntimeError('Specimen exists as world and attached object')
        for obj in scene.object_colors:
            if obj.id==old:obj.id=OBJECT
        scene.allowed_collision_matrix.entry_names=[OBJECT if x==old else x for x in scene.allowed_collision_matrix.entry_names]
        scene.is_diff=False;scene.robot_state.is_diff=False
        if not self.call(self.apply,ApplyPlanningScene.Request(scene=scene)).success:raise RuntimeError('Snapshot scene rejected')
        self.sync_scene()
        if not self.validity():raise RuntimeError('Initial held snapshot is colliding')
        self.initial=self.snapshot();self.seed=seed
        recovery=seed.get('recovery',{})
        self.recovery_limits=dict(zip(recovery.get('planning_recovery_joint_names',[]),zip(recovery.get('planning_recovery_lower',[]),recovery.get('planning_recovery_upper',[]))))
    def place(self,*args,**kwargs):
        metrics=super().place(*args,**kwargs)
        self.last_audit_samples=self.audit_route()
        return metrics
    def contact_depths(self,q):
        r=self.call(self.valid,GetStateValidity.Request(robot_state=self.state(q)))
        result={}
        for c in r.contacts:
            key=tuple(sorted([c.contact_body_1,c.contact_body_2]));result[key]=max(result.get(key,0.),c.depth)
        if not r.valid and not result:raise RuntimeError('Collision details unavailable')
        return result
    def audit_route(self):
        saved=self.snapshot();count=0
        query=GetPlanningScene.Request();query.components.components=128
        original=self.call(self.get_scene,query).scene.allowed_collision_matrix
        acm=copy.deepcopy(original)
        for side in ('left','right'):
            i=acm.entry_names.index(side+'_link2');j=acm.entry_names.index(side+'_link5')
            acm.entry_values[i].enabled[j]=False;acm.entry_values[j].enabled[i]=False
        if not self.call(self.apply,ApplyPlanningScene.Request(scene=PlanningScene(is_diff=True,allowed_collision_matrix=acm))).success:raise RuntimeError('Cannot restore full contact checks')
        try:
            for stage in self.stages:
                self.holder=stage['holder'];self.relative=None if stage['relative'] is None else np.array(stage['relative'])
                self.world=np.array(stage['world']);self.contact_sides=list(stage['contact_sides'])
                self.q=dict(stage['start'] if stage['kind']=='motion' else stage['q']);self.sync_scene()
                if stage['name']=='donor_open':
                    # Also runs on the measured remaining-route audit before
                    # the physical donor is opened after an actual transfer.
                    receiver=self.holder;donor=stage['side'];frames=fk(self.model,self.q)
                    world=frames[receiver+'_tcp']@self.relative
                    donor_relative=np.linalg.inv(frames[donor+'_tcp'])@world
                    try:quality=self.check_handover_grasp(self.q,donor,donor_relative,receiver)
                    except ValueError as exc:raise RuntimeError('Handover grasp audit: '+str(exc)) from exc
                    stage['grasp_quality']=quality
                initial=self.contact_depths(self.q);check_contacts(initial,initial)
                if stage['kind']=='ownership':
                    count+=1;continue
                positions=np.array(stage['positions']);names=stage['joint_names']
                scale=np.array([.001 if '_gripper_' in n else .002 for n in names]);previous=dict(self.q)
                for a,b in zip(positions,positions[1:]):
                    steps=max(1,int(np.ceil(np.max(abs(b-a)/scale))))
                    for ratio in np.linspace(0,1,steps+1):
                        q=dict(self.q);q.update(zip(names,a+(b-a)*ratio))
                        check_contacts(initial,self.contact_depths(q));check_recovery(previous,q,self.recovery_limits);previous=q
                        count+=1
            return count
        finally:
            self.call(self.apply,ApplyPlanningScene.Request(scene=PlanningScene(is_diff=True,allowed_collision_matrix=original)))
            self.restore(saved)
    def replan_arm(self,stage,q,holder,relative,world):
        from rebot_vr_mock.held_route_rebase import pose_target
        self.q=dict(q);self.holder=holder;self.relative=relative;self.world=world
        self.contact_sides=list(stage['contact_sides']);self.sync_scene()
        side=stage['side'];intent=stage['pose_intent']
        if intent['kind']=='home':
            goal=dict(q);goal.update(intent['joints'])
            self.motion(side,fk(self.model,goal)[side+'_tcp'],stage['name'],joint_goal=goal)
        else:
            target=pose_target(intent,holder,relative,fk(self.model,q))
            self.motion(side,target,stage['name'])
        # Replanning may find an already reached stationary home.
        if self.stages and self.stages[-1]['name']==stage['name']:
            result=self.stages.pop();return result['positions'],result['times']
        return [[q[k] for k in stage['joint_names']]]*2,[0.,.1]

    def plan_snapshot(self,face,point):
        self.restore(self.initial)
        try:
            if self.seed.get('remaining_stages'):
                from rebot_vr_mock.held_route_rebase import rebase_remaining
                self.stages=rebase_remaining(self.seed['remaining_stages'],self.q,self.holder,self.relative,self.model,point,face,[self.edge]*3,world=self.world,arm_plan=self.replan_arm if self.seed.get('pose_replan') else None)
                samples=self.audit_route();metrics={'measured_attachment_revalidated':True}
            else:
                metrics=self.plan_held(face,point);samples=self.last_audit_samples
            result=dict(schema='rebot.held-route.v1',success=True,physical_execution=False,
                start_state=self.initial[0],initial_holder=self.initial[1],initial_relative=None if self.initial[2] is None else self.initial[2].tolist(),
                seed_sha256=self.seed['sha256'],face=face,point_m=list(point),stages=copy.deepcopy(self.stages),
                metrics=metrics,collision_samples=samples,handovers=sum(s['name']=='transfer' for s in self.stages))
            result['grasp_policy']=dict(min_bite_fraction=MIN_BITE_FRACTION,min_finger_clearance_m=MIN_CLEARANCE_M,finger_front_length_m=FRONT_LENGTH_M)
        except (RuntimeError,ValueError) as exc:
            result=dict(schema='rebot.held-route.v1',success=False,physical_execution=False,face=face,error=str(exc),seed_sha256=self.seed['sha256'])
        (self.output/f'face-{face}.json').write_text(json.dumps(result,indent=2))
        return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--seed',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--face',default='all',choices=['all']+list('123456'));a=p.parse_args()
    payload=a.seed.read_bytes();seed=json.loads(payload);seed['sha256']=hashlib.sha256(payload).hexdigest()
    rclpy.init();n=HeldRoutePlanner(ROOT,a.output,seed)
    try:
        faces=range(1,7) if a.face=='all' else [int(a.face)];results=[]
        for face in faces:
            result=n.plan_snapshot(face,seed['point']);results.append({k:v for k,v in result.items() if k!='stages'})
            print(json.dumps({'face':face,'success':result['success'],'error':result.get('error'),'handovers':result.get('handovers')}),flush=True)
        (a.output/'summary.json').write_text(json.dumps(results,indent=2))
        return 0 if all(r['success'] for r in results) else 1
    finally:n.destroy_node();rclpy.shutdown()
if __name__=='__main__':raise SystemExit(main())
