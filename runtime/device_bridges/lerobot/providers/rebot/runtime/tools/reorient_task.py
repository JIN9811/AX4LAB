"""Virtual pick/handover/place orchestration on the existing MoveIt model."""
import copy,itertools,math
import numpy as np
from reorient_planner import VirtualPlanner
from rebot_vr_mock.bimanual_reorient import grasp_frames,face_rotation,finger_positions
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.handover_grasp import HandoverGeometry,rank_candidates

class ReorientTask(VirtualPlanner):
    @property
    def handover_geometry(self):
        if not hasattr(self,'_handover_geometry'):
            self._handover_geometry=HandoverGeometry(self.model,self.root/'src/rebot_vr_mock')
        return self._handover_geometry
    def check_handover_grasp(self,q,donor,relative,receiver):
        frames=fk(self.model,q);world=frames[donor+'_tcp']@relative
        return self.handover_geometry.evaluate(donor,np.linalg.inv(relative),
            np.linalg.inv(world)@frames[receiver+'_tcp'],
            [q[donor+'_gripper_joint'+str(i)] for i in (1,2)],
            [q[receiver+'_gripper_joint'+str(i)] for i in (1,2)],self.edge)
    def transfer(self,receiver):
        # Check the achieved FK/attachment, not just the requested grasp frame.
        try:quality=self.check_handover_grasp(self.q,self.holder,self.relative,receiver)
        except ValueError as exc:raise RuntimeError('Handover grasp: '+str(exc)) from exc
        super().transfer(receiver)
        self.stages[-1]['grasp_quality']=quality
        self.event('handover_quality',receiver=receiver,**quality)
    def plan_held(self,face,point):
        """Continue the supplied live attachment; never reset or synthesize a pick."""
        from rebot_vr_mock.point_place import validate_point
        from rebot_vr_mock.placement_selection import face_number
        point=validate_point(point);face=face_number(face);initial=self.snapshot()
        metrics=self.try_place(face,point)
        if metrics is not None:return metrics
        self.restore(initial);metrics=self.try_transfer_place(face,point)
        if metrics is not None:return metrics
        for mid in (1,2,3,4,5,6):
            self.restore(initial)
            for endpoint in self.handover_candidates(mid,limit=4):
                self.restore(initial)
                try:self.handover(endpoint)
                except RuntimeError as exc:
                    self.event('held_transfer_rejected',face=mid,reason=str(exc));continue
                metrics=self.try_transfer_place(face,point)
                if metrics is not None:return metrics
        self.restore(initial)
        raise RuntimeError('No complete direct/one-transfer/two-transfer placement route')

    def reset_virtual(self):
        self.q=dict(self.home);self.holder=None;self.relative=None;self.world=np.eye(4)
        self.world[:3,3]=[.4,-.12,self.edge/2+.0002];self.contact_sides=[];self.stages=[];self.sync_scene()
    def handover_candidates(self,face,limit=16):
        donor=self.holder;receiver='left' if donor=='right' else 'right';base=self.snapshot()
        try:
            q=dict(self.q)
            for n,v in zip([receiver+'_gripper_joint1',receiver+'_gripper_joint2'],finger_positions(self.edge+.025)):q[n]=v
            self.q=q;self.contact_sides=[donor,receiver];self.sync_scene()
            donor_g=np.linalg.inv(self.relative);rotations=[]
            for f,yaw in itertools.product(range(1,7),(0,math.pi/2,-math.pi/2,math.pi)):
                r=face_rotation(f,yaw);towards=(r@donor_g[:3,0])[1]*(1 if donor=='right' else -1)
                rotations.append((float(towards),r))
            rotations.sort(key=lambda x:-x[0])
            frames=[g for g in grasp_frames(self.edge,insertions=(self.edge*.25,self.edge*.15,self.edge*.10))
                    if g['approach_axis']==(face-1)//2 and g['approach_sign']==(-1 if face%2 else 1)]
            qualified=[]
            for g in frames:
                try:
                    quality=self.handover_geometry.evaluate(donor,donor_g,g['object_tcp'],
                        [q[donor+'_gripper_joint'+str(i)] for i in (1,2)],finger_positions(self.edge),self.edge)
                except ValueError:continue
                qualified.append((g,quality))
            qualified.sort(key=lambda item:(-round(item[1]['bite_fraction'],6),-item[1]['finger_clearance_lower_bound_m']))
            frames=[g for g,_ in qualified]
            if not frames:
                self.event('handover_geometry_rejected',face=face,reason='No sufficiently deep, separated receiver grasp')
                return []
            found=[]
            for _,rotation in rotations:
                for xyz in ([.4,0,.27],[.34,0,.30],[.46,0,.27],[.4,0,.36],[.3,0,.23],[.52,0,.27]):
                    w=np.eye(4);w[:3,:3]=rotation;w[:3,3]=xyz
                    qd=self.solve(donor,w@donor_g,q)
                    if qd is None:continue
                    for g in frames:
                        target=w@np.array(g['object_tcp']);qr=self.solve(receiver,target,qd)
                        if qr is None:continue
                        pre=target.copy();pre[:3,3]-=pre[:3,0]*.07
                        if self.solve(receiver,pre,qr) is None:continue
                        closed=qr.copy()
                        for n,v in zip([receiver+'_gripper_joint1',receiver+'_gripper_joint2'],finger_positions(self.edge)):closed[n]=v
                        if not self.validity(closed):continue
                        try:quality=self.check_handover_grasp(closed,donor,self.relative,receiver)
                        except ValueError:continue
                        found.append(dict(world=w.tolist(),grasp=g,grasp_quality=quality))
                        if len(found)>=limit:return rank_candidates(found)
            return rank_candidates(found)
        finally:self.restore(base)
    def try_place(self,face,point):
        start=self.snapshot()
        for yaw in (0,-math.pi/2,math.pi/2,math.pi):
            self.restore(start)
            try:return self.place(face,np.array(point),yaw)
            except RuntimeError as exc:self.event('place_candidate_rejected',face=face,yaw=yaw,reason=str(exc))
        self.restore(start);return None
    def try_transfer_place(self,face,point):
        start=self.snapshot()
        candidates=self.handover_candidates(face)
        for index,endpoint in enumerate(candidates):
            self.restore(start)
            try:self.handover(endpoint)
            except RuntimeError as exc:
                self.event('handover_candidate_rejected',face=face,index=index,reason=str(exc));continue
            metrics=self.try_place(face,point)
            if metrics is not None:return metrics
        self.restore(start);return None
    def plan_face(self,face,point,force_handover=False):
        from rebot_vr_mock.point_place import validate_point
        point=validate_point(point);self.reset_virtual();initial=self.snapshot()
        last='No complete collision-checked route'
        for index,g in enumerate(grasp_frames(self.edge)):
            if g['approach_axis']!=2 or g['approach_sign']!=-1:continue
            self.restore(initial)
            try:self.pickup(g)
            except RuntimeError as exc:
                self.event('pick_candidate_rejected',index=index,reason=str(exc));continue
            picked=self.snapshot();metrics=None
            if not force_handover:metrics=self.try_place(face,point)
            if metrics is None:
                self.restore(picked);metrics=self.try_transfer_place(face,point)
            # Same top face can require two transfers if a handover is explicitly
            # requested: turn over to the receiver, then receive back differently.
            if metrics is None and force_handover:
                self.restore(picked)
                for mid in (6,1,3):
                    self.restore(picked)
                    first=self.handover_candidates(mid,limit=4)
                    for endpoint in first:
                        self.restore(picked)
                        try:self.handover(endpoint)
                        except RuntimeError:continue
                        metrics=self.try_transfer_place(face,point)
                        if metrics is not None:break
                    if metrics is not None:break
            if metrics is not None:
                data=self.save(self.output/f'face-{face}.json',face,True)
                data.update(point_m=point.tolist(),metrics=metrics,force_handover=force_handover,
                            handovers=sum(s['name']=='transfer' for s in self.stages))
                import json
                (self.output/f'face-{face}.json').write_text(json.dumps(data,indent=2))
                self.event('face_complete',face=face,handovers=data['handovers'],stages=len(self.stages),**metrics)
                return data
            self.event('pick_route_rejected',index=index,face=face,reason=last)
        self.restore(initial)
        data=self.save(self.output/f'face-{face}.json',face,False,last)
        return data
