"""Collision-checked virtual bimanual plans; never creates an execution client."""
from rebot_vr_mock.gripper_assets import payload_attachments,replace_payload,contact_names
import copy,json,os,time,hashlib
from pathlib import Path
import xml.etree.ElementTree as ET
import numpy as np
import rclpy
from rclpy.node import Node
from scipy.spatial.transform import Rotation
from sensor_msgs.msg import JointState
from moveit_msgs.msg import (RobotState,PlanningScene,CollisionObject,AttachedCollisionObject,
                            JointConstraint,Constraints,DisplayTrajectory)
from moveit_msgs.srv import (GetPositionIK,GetStateValidity,GetMotionPlan,GetCartesianPath,
                            GetPlanningScene,ApplyPlanningScene)
from shape_msgs.msg import SolidPrimitive
from rebot_vr_mock.model import build_model,demo_positions
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.bimanual_reorient import (virtual_domain,finger_positions,receiver_open_positions,grasp_frames,
    placed_object,face_rotation,transfer_relative,TransferState,validate_path)
from scan_motion import pose,request

OBJECT='spinodoid_preview'
SIDES=('left','right')

def state_joints(state):return dict(zip(state.joint_state.name,state.joint_state.position))
def set_joints(state,q):
    state.joint_state.name=list(q);state.joint_state.position=list(q.values());state.joint_state.velocity=[];state.joint_state.effort=[];return state

class VirtualPlanner(Node):
    def __init__(self,root,output,*,domain='176',description=None):
        if domain not in ('176','177') or os.environ.get('ROS_DOMAIN_ID')!=domain:
            raise RuntimeError('Isolated planner requires its dedicated ROS domain')
        super().__init__('spinodoid_virtual_planner')
        self.root=Path(root);self.output=Path(output);self.output.mkdir(parents=True,exist_ok=True)
        cfg=json.loads((self.root/'config/spinodoid.json').read_text())
        if hashlib.sha256((self.root/cfg['model']).read_bytes()).hexdigest()!=cfg['sha256']:raise ValueError('Specimen mesh hash mismatch')
        self.edge=float(cfg['edge_m']);self.cfg=cfg
        mr=Path(os.environ.get('REBOT_MODEL_ROOT',str(root)))
        # Domain 177 plans from measured held-arm state, not the virtual preview.
        self.standalone = domain == '176' and not description
        urdf=description['robot_description'] if description else build_model(
            mr/'src/rebot_vr_mock/vendor', managed_grippers=True, standalone=self.standalone)[0]
        self.model=ET.fromstring(urdf)
        self.tooling=[];self.tooling_selection=None;self.managed_tooling='asset_carriage' in urdf
        if 'asset_carriage' in urdf:
            from rebot_vr_mock.gripper_asset_node import make_scene
            from rebot_vr_mock.gripper_assets import AssetConfig
            self.tooling=make_scene(AssetConfig().read()['arms']).robot_state.attached_collision_objects
        self.q={j.get('name'):0. for j in self.model.findall('joint') if j.get('type') in ('revolute','continuous','prismatic')}
        self.home=dict(self.q);self.stages=[];self.holder=None;self.relative=None;self.world=np.eye(4)
        self.world[:3,3]=[.40,-.12,self.edge/2+.0002]
        self.contact_sides=[]
        self.joint_pub=self.create_publisher(JointState,'/joint_states',10)
        self.path_pub=self.create_publisher(DisplayTrajectory,'/display_planned_path',10)
        self.create_timer(.04,self.publish_state)
        self.ik=self.create_client(GetPositionIK,'/compute_ik');self.valid=self.create_client(GetStateValidity,'/check_state_validity')
        self.plan=self.create_client(GetMotionPlan,'/plan_kinematic_path');self.cart=self.create_client(GetCartesianPath,'/compute_cartesian_path')
        self.get_scene=self.create_client(GetPlanningScene,'/get_planning_scene');self.apply=self.create_client(ApplyPlanningScene,'/apply_planning_scene')
        for c in [self.ik,self.valid,self.plan,self.cart,self.get_scene,self.apply]:
            end=time.monotonic()+25
            while not c.service_is_ready() and time.monotonic()<end:rclpy.spin_once(self,timeout_sec=.1)
            if not c.service_is_ready():raise RuntimeError('Virtual service unavailable: '+c.srv_name)
        self.publish_state();self.sync_scene()
    def event(self,event,**data):
        row=dict(event=event,time=time.time(),**data)
        with (self.output/'events.jsonl').open('a') as f:f.write(json.dumps(row)+'\n')
        print(json.dumps(row),flush=True)
    def wait(self,f,seconds=15):
        end=time.monotonic()+seconds
        while not f.done() and time.monotonic()<end:rclpy.spin_once(self,timeout_sec=.02)
        if not f.done():raise RuntimeError('Virtual planning service timeout')
        return f.result()
    def call(self,c,req,seconds=15):return self.wait(c.call_async(req),seconds)
    def publish_state(self):
        m=JointState();m.header.stamp=self.get_clock().now().to_msg();m.name=list(self.q);m.position=list(self.q.values());self.joint_pub.publish(m)
    def state(self,q=None):
        if getattr(self,'managed_tooling',False) and not getattr(self,'tooling_locked',False):
            from rebot_vr_mock.gripper_assets import AssetConfig
            from rebot_vr_mock.gripper_asset_node import make_scene
            selection=AssetConfig().read()['arms']
            if selection!=self.tooling_selection:
                self.tooling=make_scene(selection).robot_state.attached_collision_objects
                self.tooling_selection=selection
        s=set_joints(RobotState(is_diff=False),self.q if q is None else q)
        s.attached_collision_objects=copy.deepcopy(getattr(self,'tooling',[]))
        if self.holder:
            o=self.object(self.relative,self.holder+'_tcp')
            replace_payload(s,[AttachedCollisionObject(link_name=self.holder+'_tcp',object=o,
                touch_links=contact_names(self.contact_sides,fingers_only=True))])
        return s
    def object(self,t,frame='world',remove=False):
        o=CollisionObject(id=OBJECT);o.header.frame_id=frame;o.pose=pose(t);o.operation=o.REMOVE if remove else o.ADD
        if not remove:o.primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[self.edge]*3)];o.primitive_poses=[pose(np.eye(4))]
        return o
    def object_world(self,q=None):
        return fk(self.model,self.q if q is None else q)[self.holder+'_tcp']@self.relative if self.holder else self.world.copy()
    def sync_scene(self):
        # Full replacement of just this object's ownership, atomically in one diff.
        s=PlanningScene(is_diff=True);s.robot_state=self.state();s.robot_state.is_diff=True
        if self.holder:
            s.world.collision_objects=[]
        else:
            for side in SIDES:
                a=AttachedCollisionObject(link_name=side+'_tcp');a.object=self.object(np.eye(4),side+'_tcp',True)
                s.robot_state.attached_collision_objects.append(a)
            s.world.collision_objects=[self.object(self.world)]
        # Scope world-object contact to only the named fingers, all other pairs
        # stay at the SRDF baseline. Attached bodies use equivalent touch links.
        query=GetPlanningScene.Request();query.components.components=128
        acm=self.call(self.get_scene,query).scene.allowed_collision_matrix
        from moveit_msgs.msg import AllowedCollisionEntry
        names=[OBJECT]+contact_names(SIDES,fingers_only=True)
        for name in names:
            if name not in acm.entry_names:
                acm.entry_names.append(name)
                for row in acm.entry_values:row.enabled.append(False)
                acm.entry_values.append(AllowedCollisionEntry(enabled=[False]*len(acm.entry_names)))
        i=acm.entry_names.index(OBJECT)
        for j,name in enumerate(acm.entry_names):
            allowed=name in contact_names(self.contact_sides,fingers_only=True)
            acm.entry_values[i].enabled[j]=allowed;acm.entry_values[j].enabled[i]=allowed
        s.allowed_collision_matrix=acm
        if not self.call(self.apply,ApplyPlanningScene.Request(scene=s)).success:raise RuntimeError('Virtual scene rejected')
        self.publish_state()
    def snapshot(self):return copy.deepcopy((self.q,self.holder,self.relative,self.world,self.contact_sides,self.stages))
    def restore(self,snapshot):
        self.q,self.holder,self.relative,self.world,self.contact_sides,self.stages=copy.deepcopy(snapshot);self.sync_scene()
    def validity(self,q=None,details=False):
        r=self.call(self.valid,GetStateValidity.Request(robot_state=self.state(q),group_name='both_arms'))
        return (r.valid,[(c.contact_body_1,c.contact_body_2,c.depth) for c in r.contacts]) if details else r.valid
    def solve(self,side,t,seed=None,collision=True):
        req=GetPositionIK.Request();v=req.ik_request;v.group_name=side+'_arm';v.ik_link_name=side+'_tcp'
        v.robot_state=self.state(seed);v.pose_stamped.header.frame_id='world';v.pose_stamped.pose=pose(t)
        v.avoid_collisions=collision;v.timeout.nanosec=150000000
        r=self.call(self.ik,req)
        if r.error_code.val!=1:return None
        q=dict(self.q if seed is None else seed);solution=state_joints(r.solution)
        q.update({n:solution[n] for n in q if n.startswith(side+'_joint')})
        actual=fk(self.model,q)[side+'_tcp']
        if np.linalg.norm(actual[:3,3]-t[:3,3])>.0015 or Rotation.from_matrix(actual[:3,:3]@t[:3,:3].T).magnitude()>.015:return None
        return q
    def motion(self,side,target,name,joint_goal=None):
        goal=joint_goal or self.solve(side,target)
        if goal is None:raise RuntimeError(name+': no collision-free IK')
        names=[n for n in goal if n.startswith(side+'_joint')]
        if names and max(abs(goal[n]-self.q[n]) for n in names)<1e-4:
            if not self.validity():raise RuntimeError(name+': invalid stationary state')
            self.event('stationary_goal',name=name);return
        req=request(target,side);req.start_state=self.state();req.allowed_planning_time=2.;req.num_planning_attempts=1
        c=Constraints(name=name)
        c.joint_constraints=[JointConstraint(joint_name=n,position=float(goal[n]),tolerance_above=1e-5,tolerance_below=1e-5,weight=1.) for n in goal if n.startswith(side+'_joint')]
        req.goal_constraints=[c]
        r=self.call(self.plan,GetMotionPlan.Request(motion_plan_request=req),8).motion_plan_response
        if r.error_code.val!=1:raise RuntimeError(name+': OMPL '+str(r.error_code.val))
        self.accept(r.trajectory,name,target,side)
    def cartesian(self,side,target,name):
        req=GetCartesianPath.Request();req.header.frame_id='world';req.start_state=self.state();req.group_name=side+'_arm';req.link_name=side+'_tcp'
        req.waypoints=[pose(target)];req.max_step=.002;req.jump_threshold=1.5;req.avoid_collisions=True
        req.max_velocity_scaling_factor=.15;req.max_acceleration_scaling_factor=.15
        r=self.call(self.cart,req)
        if r.error_code.val!=1 or r.fraction<.999:raise RuntimeError(name+': Cartesian fraction '+str(r.fraction))
        self.accept(r.solution,name,target,side)
    def accept(self,trajectory,name,target=None,side=None):
        tr=trajectory.joint_trajectory;times=[p.time_from_start.sec+p.time_from_start.nanosec/1e9 for p in tr.points];positions=[list(p.positions) for p in tr.points]
        validate_path(self.q,list(tr.joint_names),positions,times)
        q=dict(self.q);q.update(zip(tr.joint_names,positions[-1]))
        if not self.validity(q):raise RuntimeError(name+': invalid endpoint')
        metrics={}
        if target is not None:
            actual=fk(self.model,q)[side+'_tcp'];pe=float(np.linalg.norm(actual[:3,3]-target[:3,3]));re=float(Rotation.from_matrix(actual[:3,:3]@target[:3,:3].T).magnitude())
            if pe>.002 or re>.02:raise RuntimeError(name+': FK target mismatch')
            metrics=dict(position_error_m=pe,rotation_error_rad=re)
        stage=dict(name=name,kind='motion',side=side,start=dict(self.q),joint_names=list(tr.joint_names),positions=positions,times=times,holder=self.holder,
            relative=None if self.relative is None else self.relative.tolist(),world=self.world.tolist(),contact_sides=list(self.contact_sides),**metrics)
        self.stages.append(stage);self.q=q;self.publish_state();self.event('stage',name=name,points=len(positions),**metrics)
    def fingers(self,side,width,name):
        values=(receiver_open_positions(side, standalone=getattr(self, 'standalone', False))
                if name=='receiver_open' else finger_positions(width))
        names=[side+'_gripper_joint1',side+'_gripper_joint2'];start=dict(self.q)
        positions=[];steps=16
        for ratio in np.linspace(0,1,steps):
            q=dict(self.q);q.update({n:float(start[n]*(1-ratio)+value*ratio) for n,value in zip(names,values)})
            if not self.validity(q):raise RuntimeError(name+': finger motion collision')
            positions.append([q[n] for n in names])
        self.stages.append(dict(name=name,kind='motion',side=side,start=start,joint_names=names,positions=positions,times=np.linspace(0,.7,steps).tolist(),holder=self.holder,
             relative=None if self.relative is None else self.relative.tolist(),world=self.world.tolist(),contact_sides=list(self.contact_sides)))
        self.q=q;self.publish_state()
    def attach(self,side):
        self.relative=np.linalg.inv(fk(self.model,self.q)[side+'_tcp'])@self.world;self.holder=side;self.contact_sides=[side];self.sync_scene()
        self.ownership_event('attach')
    def ownership_event(self,name):
        self.stages.append(dict(name=name,kind='ownership',q=dict(self.q),holder=self.holder,relative=None if self.relative is None else self.relative.tolist(),world=self.world.tolist(),contact_sides=list(self.contact_sides)))
    def transfer(self,receiver):
        if not self.stages or self.stages[-1]['name']!='receiver_close' or self.stages[-1].get('side')!=receiver:
            raise RuntimeError('Virtual receiver-close stage required before transfer')
        expected=finger_positions(self.edge)
        if any(abs(self.q[receiver+'_gripper_joint'+str(i)]-v)>1e-7 for i,v in enumerate(expected,1)):
            raise RuntimeError('Receiver virtual fingers have not reached grasp width')
        donor=self.holder;state=TransferState(donor);oldworld=self.object_world()
        state.transfer(receiver,True)  # Only after virtual receiver-close stage.
        self.relative=transfer_relative(fk(self.model,self.q)[donor+'_tcp'],self.relative,fk(self.model,self.q)[receiver+'_tcp'])
        self.holder=state.holder
        if not np.allclose(self.object_world(),oldworld,atol=1e-9):raise RuntimeError('Handover changed world pose')
        # Remove donor attachment and attach receiver in ONE planning scene diff.
        d=AttachedCollisionObject(link_name=donor+'_tcp');d.object=self.object(np.eye(4),donor+'_tcp',True)
        scene=PlanningScene(is_diff=True);scene.robot_state=self.state();scene.robot_state.is_diff=True
        scene.robot_state.attached_collision_objects.insert(0,d)
        if not self.call(self.apply,ApplyPlanningScene.Request(scene=scene)).success:raise RuntimeError('Transfer scene rejected')
        self.sync_scene();self.ownership_event('transfer');self.event('transfer',donor=donor,receiver=receiver,world=oldworld.tolist())
    def save(self,path,face,success,error=None):
        result=dict(schema='spinodoid.virtual.v1',simulation=True,physical_execution=False,perception='known CAD pose; no camera measurement',domain=176,face=face,
            model=self.cfg,success=success,error=error,stages=self.stages,final_q=self.q,final_object=self.object_world().tolist())
        Path(path).write_text(json.dumps(result,indent=2));return result
    def pickup(self,grasp,side='right'):
        self.fingers(side,self.edge+.025,'open_donor')
        target=self.world@np.array(grasp['object_tcp']);pre=target.copy();pre[:3,3]-=target[:3,0]*.07
        self.motion(side,pre,'pick_pre')
        self.contact_sides=[side];self.sync_scene()
        self.cartesian(side,target,'pick_approach')
        self.fingers(side,self.edge,'donor_close')
        self.attach(side)
        lift=fk(self.model,self.q)[side+'_tcp'].copy();lift[2,3]+=.10
        self.cartesian(side,lift,'pick_lift')
    def retreat(self,side,distance=.09):
        t=fk(self.model,self.q)[side+'_tcp'].copy();t[:3,3]-=t[:3,0]*distance
        self.cartesian(side,t,side+'_withdraw')
    def go_home(self,side):
        t=fk(self.model,self.home)[side+'_tcp']
        goal=dict(self.q);goal.update({n:v for n,v in self.home.items() if n.startswith(side+'_joint')})
        self.motion(side,t,side+'_home',joint_goal=goal)
    def place(self,face,point,yaw=0.):
        side=self.holder;settled=placed_object(face,point,self.edge,yaw);release=settled.copy();release[2,3]+=.004
        target=release@np.linalg.inv(self.relative);pre=target.copy();pre[2,3]+=.055
        self.motion(side,pre,'place_pre')
        self.cartesian(side,target,'place_descend')
        world=self.object_world();normal=world[:3,(face-1)//2]*(1 if face%2 else -1)
        bottom=world[2,3]-self.edge/2*sum(abs(world[2,:3]))
        if np.linalg.norm(world[:2,3]-point[:2])>.003 or abs(bottom-point[2]-.004)>.002 or normal[2]<np.cos(.02):raise RuntimeError('Place endpoint/face incorrect')
        self.fingers(side,self.edge+.025,'place_open')
        self.world=world;self.world[2,3]=point[2]+self.edge/2*sum(abs(world[2,:3]));self.holder=None;self.relative=None;self.contact_sides=[];self.sync_scene();self.ownership_event('release')
        self.cartesian(side,pre,'place_retreat');self.go_home(side)
        return dict(face_up_dot=float(normal[2]),release_bottom_m=float(bottom),target=list(point))
    def handover(self,endpoint):
        donor=self.holder;receiver='left' if donor=='right' else 'right'
        self.fingers(receiver,self.edge+.025,'receiver_open')
        desired_world=np.array(endpoint['world']);donor_target=desired_world@np.linalg.inv(self.relative)
        self.motion(donor,donor_target,'handover_carry')
        receiver_target=self.object_world()@np.array(endpoint['grasp']['object_tcp'])
        pre=receiver_target.copy();pre[:3,3]-=pre[:3,0]*.07
        self.motion(receiver,pre,'receiver_pre')
        self.contact_sides=[donor,receiver];self.sync_scene()
        self.cartesian(receiver,receiver_target,'receiver_approach')
        self.fingers(receiver,self.edge,'receiver_close')
        self.transfer(receiver)
        self.fingers(donor,self.edge+.025,'donor_open')
        self.contact_sides=[receiver];self.sync_scene()
        if not self.validity():raise RuntimeError('Donor fingers still touch after opening')
        try:self.retreat(donor)
        except RuntimeError as exc:
            if 'Cartesian fraction' not in str(exc):raise
            self.event('withdraw_joint_route',reason=str(exc))
        # With donor contact exemptions already removed, joint-space withdrawal
        # may curve around an IK boundary that blocks a straight TCP retreat.
        self.go_home(donor)
