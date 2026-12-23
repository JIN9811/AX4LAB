#!/usr/bin/env python3
"""Isolated MoveIt + CAD RGB-D integration. Domain 175; never physical actions."""
import argparse,json,os,sys,time
from pathlib import Path
import numpy as np
import rclpy
from sensor_msgs.msg import JointState
from moveit_msgs.srv import GetPlanningScene
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from object_scan_worker import Scanner
from rebot_vr_mock.object_localization import run_localization
from rebot_vr_mock.grasp_geometry import fk

class VirtualScanner(Scanner):
    def __init__(self,root,output,truth):
        super().__init__(root,output,output/'cancel')
        # Synthetic rays contain exact CAD geometry, not the physical reference's
        # nominal-extrinsic/depth errors. Never use this model on the real graph.
        self.registration_model=root/'assets/cas_mwii_plus_300/preview_mesh.npz'
        self.truth=truth;self.reached=[];self.map_folder=output/'map'
        self.q={j.attrib['name']:0. for j in self.model.findall('joint') if j.attrib['type'] in ('revolute','continuous','prismatic')}
        self.joint_pub=self.node.create_publisher(JointState,'/joint_states',10)
        self.node.create_timer(.05,self.publish_state)
        self.status=self.root/'.runtime/object-tasks/virtual-feedback.json'
        self.publish_state()
    def block(self,reason,detail):
        (self.output/'virtual-blocked.json').write_text(json.dumps({'reason':reason,'detail':detail}))
    def publish_state(self):
        m=JointState();m.header.stamp=self.node.get_clock().now().to_msg();m.name=list(self.q);m.position=list(self.q.values());self.joint_pub.publish(m)
        # Consumed only by the isolated scale scene, never by physical owner.
        self.status.write_text(json.dumps({'timestamp':time.time(),'fault':None,'feedback_errors':{},'tracking':{}}))
    def available_sides(self):return {'left','right'}
    def state(self,idle=True):return dict(self.q)
    def planning_state(self):return dict(self.q)
    def check(self):
        if self.cancelled():raise RuntimeError('Cancelled')
        self.publish_state()
    def execute(self,plan):
        # Real OMPL path replanned from the previously reached virtual joints.
        from moveit_msgs.srv import GetMotionPlan
        candidate=plan['candidate']
        response=self.wait(self.plan_client.call_async(GetMotionPlan.Request(motion_plan_request=self.request(candidate))),8).motion_plan_response
        if response.error_code.val!=1:raise RuntimeError('Virtual execution replan failed')
        tr=response.trajectory.joint_trajectory
        for point in tr.points:
            self.check();self.q.update(zip(tr.joint_names,point.positions));self.publish_state()
            rclpy.spin_once(self.node,timeout_sec=.001)
        actual=fk(self.model,self.q)[candidate['side']+'_tcp'];target=np.array(candidate['target'])
        position_error=float(np.linalg.norm(actual[:3,3]-target[:3,3]))
        if position_error>.006:raise RuntimeError('Virtual FK did not reach planned camera pose')
        self.reached.append({'side':candidate['side'],'view':candidate['view'],'joints':self.q.copy(),'path_points':len(tr.points),'position_error_m':position_error})
        self.event('virtual_trajectory_reached',**self.reached[-1])
    def observe(self,candidate):
        directory=self.output/f'capture-{len(list(self.output.glob("capture-*"))):02d}-{candidate["side"]}'
        directory.mkdir()
        camera=fk(self.model,self.q)[candidate['side']+'_camera_color_optical_frame']
        manifest=directory/'render.json'
        manifest.write_text(json.dumps({'world_camera':camera.tolist(),'world_object':self.truth.tolist(),'side':candidate['side'],'joints':self.q}))
        self.child([str(self.python),str(self.root/'tools/object_scan_render.py'),'--manifest',str(manifest),'--output',str(directory)],30)
        self.add_captures([directory/str(i) for i in range(3)])
        detections=[json.loads((directory/str(i)/'scale-detection.json').read_text()) for i in range(3)]
        result=dict(evidence=str(directory),side=candidate['side'],view=candidate['view'],detections=[d for d in detections if d.get('detected')])
        self.seed_available = self.seed_available or bool(result['detections'])
        return result if self.seed_available else None
    def commit(self,observations):
        result=super().commit(observations)
        # Also inspect actual MoveIt scene, not just scene publisher status.
        client=self.node.create_client(GetPlanningScene,'/get_planning_scene')
        req=GetPlanningScene.Request();req.components.components=16
        response=self.wait(client.call_async(req),5)
        bodies={o.id:o for o in response.scene.world.collision_objects}
        if not {'cas_scale_body','cas_scale_pan'}<=set(bodies):raise RuntimeError('Registered objects absent from MoveIt scene')
        pose=bodies['cas_scale_body'].pose
        detected=np.array(result['world_object'])
        if np.linalg.norm([pose.position.x-detected[0,3],pose.position.y-detected[1,3],pose.position.z-.0385])>.0001:raise RuntimeError('MoveIt collision pose mismatch')
        result.update(simulation=True,physical_updated=False,motion_planning='actual_MoveIt_OMPL',motion_execution='kinematic_replay_of_planned_joint_trajectory',perception='CAD_raycast_detector_seed_cloud_registration',distinct_camera_views=len(observations),reached=self.reached,truth=self.truth.tolist(),pose_error_m=float(np.linalg.norm(detected[:3,3]-self.truth[:3,3])))
        return result

def set_prior(scanner,y):
    from geometry_msgs.msg import PoseWithCovarianceStamped
    pub=scanner.node.create_publisher(PoseWithCovarianceStamped,'/scale/localized_pose',10)
    deadline=time.monotonic()+5
    while not pub.get_subscription_count() and time.monotonic()<deadline:rclpy.spin_once(scanner.node,timeout_sec=.05)
    m=PoseWithCovarianceStamped();m.header.frame_id='world';m.header.stamp=scanner.node.get_clock().now().to_msg()
    m.pose.pose.position.x=.7;m.pose.pose.position.y=y;m.pose.pose.orientation.w=1.
    m.pose.covariance=[float(v) for v in (np.eye(6)*1e-6).ravel()];pub.publish(m)
    deadline=time.monotonic()+8
    while time.monotonic()<deadline:
        rclpy.spin_once(scanner.node,timeout_sec=.05)
        if scanner.scene_status and np.allclose(np.array(scanner.scene_status['world_scale'])[:2,3],[.7,y]):return
    raise RuntimeError('Virtual prior scene not acknowledged')

def main():
    if os.environ.get('ROS_DOMAIN_ID')!='175':raise RuntimeError('Virtual domain 175 required')
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--views',type=int,default=2);p.add_argument('--region',choices=['left','right'],default='right');a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    truth=np.eye(4);truth[:3,3]=[.685,.26 if a.region=='left' else -.26,0]  # Deliberately moved from the .700,-.270 prior.
    rclpy.init();s=VirtualScanner(ROOT,a.output,truth)
    try:
        set_prior(s,.27 if a.region=='left' else -.27)
        result=run_localization(s,{'task':'update_object_pose','object_id':'scale_01','mode':'execute','views':a.views})
        (a.output/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
    except Exception as e:
        (a.output/'result.json').write_text(json.dumps({'status':'failed','error':str(e),'physical_updated':False},indent=2));raise
    finally:
        s.node.destroy_node()
        if rclpy.ok():rclpy.shutdown()
if __name__=='__main__':main()
