"""Reobserve a held specimen at handover/placement using the existing cameras."""
from rebot_vr_mock.gripper_assets import payload_attachments,replace_payload,contact_names
import copy,uuid
import numpy as np
from moveit_msgs.msg import PlanningScene
from moveit_msgs.srv import ApplyPlanningScene
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.held_visual import measured_center_update
from scan_motion import pose
from specimen_observation import capture_frame, run_detector, fit_cad


class HeldVisualFeedback:
    def observe_center(self,side):
        n=self.n;n.pick_check();n.state(True)
        folder=n.run_dir/('held-view-'+uuid.uuid4().hex[:8])
        meta=capture_frame(n,side,folder)
        prior=fk(n.model,meta['joints'])[self.holder+'_tcp']@self.relative
        detector=run_detector(n,folder,prior,unique=False)
        result=fit_cad(n,folder,detector)
        world,delta=measured_center_update(prior,result)
        _,current=n.state(True)
        if max(abs(current[k]-v) for k,v in meta['joints'].items() if '_joint' in k and '_gripper_' not in k)>.01:
            raise RuntimeError('Robot moved during held-object inference; observation expired')
        n.log('HELD_VISUAL_CENTER',side=side,holder=self.holder,delta_m=delta.tolist(),source=str(folder/'foundationpose'/'result.json'))
        return world,delta,meta

    def apply_observed_center(self,stage,world,meta):
        n=self.n
        if self.dual_contact:raise RuntimeError('Cannot change held geometry while both grippers are closed')
        relative=np.linalg.inv(fk(n.model,meta['joints'])[self.holder+'_tcp'])@world
        obj=copy.deepcopy(self.attachment);obj.object.pose=pose(np.eye(4));obj.object.primitive_poses=[pose(relative)]
        future=n.route_scene();future.robot_state=copy.deepcopy(self.scene_state());replace_payload(future.robot_state,[obj])
        remaining=self.route['stages'][self.route['stages'].index(stage):]
        self.audit_remaining(future,self.holder,remaining,stage['contact_sides'])
        diff=PlanningScene(is_diff=True);diff.robot_state.is_diff=True;diff.robot_state.attached_collision_objects=[obj]
        if not n.pick_service(n.pick_apply,ApplyPlanningScene.Request(scene=diff)).success:
            raise RuntimeError('Observed attachment update rejected')
        self.relative=relative;self.attachment=obj
        n.held_cad={'attachment':copy.deepcopy(obj),'reference':np.array(self.context['reference'])};n.save_held_cad()
        n.update_attached_visual(obj.object,obj.link_name)
        n.log('HELD_VISUAL_UPDATED',holder=self.holder,relative=relative.tolist())

    def move(self,stage):
        if stage['name'] in ('receiver_approach','place_descend'):
            side=stage['side'] if stage['name']=='receiver_approach' else self.holder
            world,delta,meta=self.observe_center(side)
            if np.linalg.norm(delta)>.003:self.apply_observed_center(stage,world,meta)
        result=super().move(stage)
        if stage['name']=='place_retreat':self.verify_released(stage['side'])
        return result

    def verify_visual(self,stage):
        index=self.route['stages'].index(stage)
        approach=self.route['stages'][index-1]
        if approach['name']!='receiver_approach':raise RuntimeError('Missing receiver approach before closure')
        for attempt in range(3):
            world,delta,meta=self.observe_center(stage['side'])
            error=float(np.linalg.norm(delta))
            self.n.log('HELD_VISUAL_VERIFY',side=stage['side'],attempt=attempt,error_m=error)
            if error<=.003:return
            if attempt==2:break
            self.apply_observed_center(approach,world,meta)
            super().move(approach)
        raise RuntimeError('Visual alignment did not converge; donor remains closed')
