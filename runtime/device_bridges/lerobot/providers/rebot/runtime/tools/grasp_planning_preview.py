#!/usr/bin/env python3
"""Snapshot preview and MoveIt PLAN ONLY requests. No execution interfaces."""
import argparse
import json
import time
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, DurabilityPolicy
from sensor_msgs.msg import JointState
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header
from geometry_msgs.msg import Point, Pose, PoseStamped, Vector3
from visualization_msgs.msg import Marker, MarkerArray, InteractiveMarker, InteractiveMarkerControl
from interactive_markers.interactive_marker_server import InteractiveMarkerServer
from interactive_markers.menu_handler import MenuHandler
from moveit_msgs.srv import GetMotionPlan
from moveit_msgs.msg import Constraints, PositionConstraint, OrientationConstraint, DisplayTrajectory
from shape_msgs.msg import SolidPrimitive
from rebot_vr_mock.grasp_geometry import grasp_targets
from rebot_vr_mock.hardware_observation import positions_to_joints

def pose(t):
    p=Pose();p.position=Point(x=float(t[0,3]),y=float(t[1,3]),z=float(t[2,3]))
    q=Rotation.from_matrix(t[:3,:3]).as_quat()
    p.orientation.x,p.orientation.y,p.orientation.z,p.orientation.w=map(float,q)
    return p

class Preview(Node):
    def __init__(self,args):
        super().__init__('grasp_planning_preview');self.args=args;self.busy=False
        self.data={};self.last_joints={}
        self.declare_parameter('candidate',0)
        qos=QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.states=self.create_publisher(JointState,'joint_states',10)
        self.cloud=self.create_publisher(point_cloud2.PointCloud2,'graspnet/points',qos)
        self.markers=self.create_publisher(MarkerArray,'graspnet/candidates',qos)
        self.paths=self.create_publisher(DisplayTrajectory,'display_planned_path',qos)
        self.client=self.create_client(GetMotionPlan,'plan_kinematic_path')
        self.server=InteractiveMarkerServer(self,'graspnet_select')
        self.menus=[]
        for side in ('left','right'):
            folder=args.snapshots/side
            if not (folder/'grasps.npy').is_file():continue
            meta=json.loads((folder/'metadata.json').read_text());rgbd=np.load(folder/'rgbd.npz')
            xyz=rgbd['xyz'][rgbd['mask']][::4];w=np.array(meta['world_camera'])
            xyz=xyz@w[:3,:3].T+w[:3,3]
            grasps=np.load(folder/'grasps.npy')[:10]
            self.data[side]=(meta,xyz,grasps,w)
            for i,g in enumerate(grasps):
                target,pre=grasp_targets(g,w,.08)
                im=InteractiveMarker();im.header.frame_id='world';im.name=f'{side}_{i}'
                im.description=f'{side} #{i} score {g[0]:.2f} — CAD estimate'
                im.pose=pose(target);im.scale=.04
                c=InteractiveMarkerControl();c.interaction_mode=InteractiveMarkerControl.MENU;c.always_visible=True
                ball=Marker();ball.type=Marker.SPHERE;ball.pose.orientation.w=1.
                ball.scale.x=ball.scale.y=ball.scale.z=.009
                ball.color.r,ball.color.g,ball.color.b,ball.color.a=(.2,.8,1.,.9) if side=='left' else (1.,.5,.2,.9)
                c.markers.append(ball);im.controls.append(c);self.server.insert(im)
                menu=MenuHandler()
                menu.insert('Plan pre-grasp (8cm back)',callback=lambda f,s=side,n=i:self.plan(s,n,True))
                menu.insert('Plan grasp pose only',callback=lambda f,s=side,n=i:self.plan(s,n,False))
                menu.apply(self.server,im.name);self.menus.append(menu)
        self.server.applyChanges()
        from std_srvs.srv import Trigger
        self.plan_services=[]
        for side in ('left','right'):
            def callback(req,res,s=side):
                res.success=self.plan(s,int(self.get_parameter('candidate').value),True)
                res.message='Plan request sent; see result log and RViz' if res.success else 'Plan unavailable'
                return res
            self.plan_services.append(self.create_service(Trigger,f'graspnet/{side}/plan',callback))
        self.create_timer(.1,self.publish_state);self.create_timer(1.,self.publish_scene)
        self.publish_scene()

    def publish_state(self):
        try:
            s=json.loads(self.args.status_file.read_text())
            if not 0<=time.time()-s['timestamp']<1 or s.get('feedback_errors'):return
            msg=JointState();msg.header.stamp=self.get_clock().now().to_msg()
            for side,q in s['raw'].items():
                names,values=positions_to_joints(side,q);msg.name.extend(names);msg.position.extend(values)
            self.last_joints=dict(zip(msg.name,msg.position));self.states.publish(msg)
        except (OSError,KeyError,ValueError):return

    def publish_scene(self):
        h=Header(frame_id='world',stamp=self.get_clock().now().to_msg());clouds=[];markers=MarkerArray()
        for side,(meta,xyz,grasps,w) in self.data.items():
            clouds.append(xyz)
            for i,g in enumerate(grasps):
                m=Marker(header=h,ns=side,id=i,type=Marker.LINE_LIST,action=Marker.ADD)
                m.pose.orientation.w=1.;m.scale.x=.0015
                m.color.r,m.color.g,m.color.b,m.color.a=(.2,.8,1.,1.) if side=='left' else (1.,.5,.2,1.)
                width,depth=float(g[1]),float(g[3]);t,_=grasp_targets(g,w,.08)
                local=np.array([[depth,width/2,0],[-.04,width/2,0],[depth,-width/2,0],[-.04,-width/2,0],[-.04,width/2,0],[-.04,-width/2,0]])
                m.points=[Point(x=float(p[0]),y=float(p[1]),z=float(p[2])) for p in local@t[:3,:3].T+t[:3,3]]
                markers.markers.append(m)
        if clouds:self.cloud.publish(point_cloud2.create_cloud_xyz32(h,np.concatenate(clouds).astype(np.float32)))
        self.markers.publish(markers)

    def plan(self,side,index,pregrasp):
        if self.busy or side not in self.data or not self.client.service_is_ready():return False
        meta,_,grasps,w=self.data[side]
        if not 0<=index<len(grasps) or not self.last_joints:return False
        # A camera snapshot is tied to the measured pose at capture, never latest TF.
        if any(abs(self.last_joints.get(k,1e9)-v)>.02 for k,v in meta['joints'].items() if '_joint' in k):
            self.get_logger().error('Robot moved since snapshot; recapture before planning');return False
        target,pre=grasp_targets(grasps[index],w,.08);goal=pose(pre if pregrasp else target)
        req=GetMotionPlan.Request();r=req.motion_plan_request
        r.group_name=side+'_arm';r.pipeline_id='ompl';r.planner_id='RRTConnect'
        r.allowed_planning_time=5.;r.num_planning_attempts=3
        r.max_velocity_scaling_factor=.2;r.max_acceleration_scaling_factor=.2
        r.start_state.is_diff=True
        r.workspace_parameters.header.frame_id='world'
        r.workspace_parameters.min_corner=Vector3(x=-1.,y=-1.,z=-.1)
        r.workspace_parameters.max_corner=Vector3(x=2.,y=1.,z=2.)
        constraints=Constraints(name=f'{side}_grasp_{index}')
        pc=PositionConstraint();pc.header.frame_id='world';pc.link_name=side+'_tcp';pc.weight=1.
        pc.constraint_region.primitives=[SolidPrimitive(type=SolidPrimitive.SPHERE,dimensions=[.005])]
        pc.constraint_region.primitive_poses=[goal]
        oc=OrientationConstraint();oc.header.frame_id='world';oc.link_name=side+'_tcp';oc.weight=1.
        oc.orientation=goal.orientation;oc.absolute_x_axis_tolerance=oc.absolute_y_axis_tolerance=oc.absolute_z_axis_tolerance=.05
        constraints.position_constraints=[pc];constraints.orientation_constraints=[oc];r.goal_constraints=[constraints]
        self.busy=True
        future=self.client.call_async(req)
        def done(f):
            self.busy=False
            try:
                result=f.result().motion_plan_response
                report={'side':side,'candidate':index,'pregrasp':pregrasp,'moveit_code':result.error_code.val,'points':len(result.trajectory.joint_trajectory.points),'executed':False}
                (self.args.snapshots/f'last-plan-{side}.json').write_text(json.dumps(report,indent=2))
                self.get_logger().info(json.dumps(report))
                if result.error_code.val==1:
                    display=DisplayTrajectory(model_id='dual_rebot_rs',trajectory_start=result.trajectory_start,trajectory=[result.trajectory]);self.paths.publish(display)
            except Exception as exc:self.get_logger().error(str(exc))
        future.add_done_callback(done);return True

def main():
    p=argparse.ArgumentParser();p.add_argument('--snapshots',type=Path,required=True);p.add_argument('--status-file',type=Path,required=True)
    args,ros=p.parse_known_args();rclpy.init(args=ros);node=Preview(args)
    try:rclpy.spin(node)
    finally:node.destroy_node();rclpy.shutdown()
if __name__=='__main__':main()
