#!/usr/bin/env python3
"""Dedicated virtual RViz session for six-face Spinodoid reorientation."""
import argparse,json,os,time
from pathlib import Path
import numpy as np
import rclpy
from std_msgs.msg import String
from std_srvs.srv import Trigger
from visualization_msgs.msg import Marker,MarkerArray,InteractiveMarkerFeedback
from interactive_markers.interactive_marker_server import InteractiveMarkerServer
from interactive_markers.menu_handler import MenuHandler
from reorient_task import ReorientTask
from rebot_vr_mock.bimanual_reorient import virtual_domain,FACE_NAMES,validate_replay
from rebot_vr_mock.point_place import validate_point
from place_target import placement_marker
from face_input import FaceDialog
from rebot_vr_mock.placement_selection import load_target,save_target,face_number
from scan_motion import pose
from moveit_msgs.msg import PlanningScene,AttachedCollisionObject
from moveit_msgs.srv import ApplyPlanningScene

ROOT=Path(__file__).resolve().parents[1]

class Session(ReorientTask):
    def __init__(self,root,output,speed=3.):
        if not np.isfinite(speed) or not .1<=speed<=20:raise ValueError('Replay speed must be 0.1..20')
        super().__init__(root,output)
        self.speed=speed;self.point=np.array([.45,0.,0.]);self.busy=False;self.pending=None;self.cancelled=False;self.detail='Virtual only; ready';self.active_face=None
        saved=self.output/'point.json'
        self.point,self.selected_face=load_target(saved,default_face=5)
        self.face_dialog=FaceDialog(self.output/'face-dialog')
        self.markers=self.create_publisher(MarkerArray,'/reorient/markers',10)
        self.status_pub=self.create_publisher(String,'/reorient/status',10)
        self.server=InteractiveMarkerServer(self,'reorient_target')
        marker=placement_marker(self.point);self.server.insert(marker,feedback_callback=self.edit)
        self.refresh_face_menu();self.create_timer(.1,self.poll_face)
        for op in ['plan_all','plan_force_all','replay_all','place_selected']+['face_'+str(n) for n in range(1,7)]:
            self.create_service(Trigger,'/reorient/'+op,lambda req,res,op=op:self.trigger(op,res))
        self.create_service(Trigger,'/reorient/stop',lambda req,res:self.stop_response(res))
        self.create_timer(.05,self.visuals);self.create_timer(.3,self.status)
        self.reset_virtual();self.status()
    def refresh_face_menu(self):
        self.menu=MenuHandler();self.menu.insert('Set Z = 0',callback=self.zero_z)
        self.menu.insert(f'Set UP face number (current: {self.selected_face})...',callback=self.enter_face)
        self.menu.insert(f'Pick and place here (UP face {self.selected_face}, virtual)',callback=lambda f:self.enqueue('place_selected'))
        self.menu.insert('Plan all 6 faces (virtual)',callback=lambda f:self.enqueue('plan_all'))
        self.menu.insert('Plan all 6 with handover (virtual)',callback=lambda f:self.enqueue('plan_force_all'))
        self.menu.insert('Replay all 6 (virtual)',callback=lambda f:self.enqueue('replay_all'))
        self.menu.insert('Stop virtual replay',callback=lambda f:self.stop())
        self.menu.apply(self.server,'placement_point');self.server.applyChanges()
    def set_face(self,face):
        if self.busy or self.pending:return False
        face=face_number(face);save_target(self.output/'point.json',self.point,face)
        self.selected_face=face;self.refresh_face_menu();return True
    def enter_face(self,feedback):
        if not self.busy and not self.pending:self.face_dialog.start(self.selected_face)
    def poll_face(self):
        done,face,error=self.face_dialog.poll()
        if not done:return
        if error:self.detail=error
        elif face is not None and not self.set_face(face):self.detail='Face unchanged: a virtual task is running'
    def destroy_node(self):
        if hasattr(self,'face_dialog'):self.face_dialog.close()
        return super().destroy_node()
    def trigger(self,op,res):res.success,res.message=self.enqueue(op);return res
    def enqueue(self,op):
        if self.busy or self.pending:return False,'Virtual session is busy'
        if op=='place_selected':op='face_'+str(self.selected_face)
        self.pending=op;self.cancelled=False;return True,'Queued '+op+'; virtual only'
    def stop(self):self.cancelled=True;self.pending=None
    def stop_response(self,res):self.stop();res.success=True;res.message='Virtual stop requested';return res
    def zero_z(self,feedback):
        p=self.point.copy();p[2]=0;self.update_point(p)
    def update_point(self,p):
        if self.busy or self.pending:return False
        self.point=validate_point(p);save_target(self.output/'point.json',self.point,getattr(self,'selected_face',5))
        t=np.eye(4);t[:3,3]=self.point;self.server.setPose('placement_point',pose(t));self.server.applyChanges();return True
    def edit(self,f):
        if f.event_type!=InteractiveMarkerFeedback.POSE_UPDATE:return
        p=f.pose.position
        try:accepted=self.update_point([p.x,p.y,p.z])
        except ValueError as exc:self.detail=str(exc);accepted=False
        if not accepted:
            t=np.eye(4);t[:3,3]=self.point;self.server.setPose('placement_point',pose(t));self.server.applyChanges()
    def wait(self,f,seconds=15):
        end=time.monotonic()+seconds
        while not f.done() and time.monotonic()<end:
            if getattr(self,'cancelled',False):raise RuntimeError('Virtual job cancelled')
            rclpy.spin_once(self,timeout_sec=.01)
        if not f.done():raise RuntimeError('Virtual planning service timeout')
        return f.result()
    def status(self):
        data=dict(simulation=True,physical_execution=False,domain=176,busy=self.busy,pending=self.pending,detail=self.detail,face=self.active_face,holder=self.holder,point_m=self.point.tolist(),up_face=self.selected_face,timestamp=time.time())
        self.status_pub.publish(String(data=json.dumps(data)))
        tmp=self.output/'status.tmp';tmp.write_text(json.dumps(data,indent=2));tmp.replace(self.output/'status.json')
    def visuals(self):
        if not hasattr(self,'markers'):return
        world=self.object_world();mesh_pose=world.copy();mesh_pose[:3,3]-=world[:3,:3]@np.full(3,self.edge/2)
        m=Marker();m.header.frame_id='world';m.header.stamp=self.get_clock().now().to_msg();m.ns='specimen';m.id=0;m.type=Marker.MESH_RESOURCE;m.action=Marker.ADD
        m.mesh_resource=(self.root/self.cfg['model']).resolve().as_uri();m.mesh_use_embedded_materials=False;m.pose=pose(mesh_pose)
        m.scale.x=m.scale.y=m.scale.z=self.cfg['scale_to_m'];m.color.r=.17;m.color.g=.72;m.color.b=.79;m.color.a=1.
        self.markers.publish(MarkerArray(markers=[m]))
    def replay(self,data):
        validate_replay(data,self.cfg,self.point)
        self.reset_virtual();self.q=dict(data['stages'][0]['start']);self.world=np.array(data['stages'][0]['world']);self.sync_scene()
        for s in data['stages']:
            if self.cancelled:raise RuntimeError('Virtual replay cancelled')
            self.detail='Replaying '+s['name'];self.status()
            old=self.holder;self.holder=s['holder'];self.relative=None if s.get('relative') is None else np.array(s['relative'])
            self.world=np.array(s['world']);self.contact_sides=list(s['contact_sides'])
            if old and old!=self.holder:
                d=AttachedCollisionObject(link_name=old+'_tcp');d.object=self.object(np.eye(4),old+'_tcp',True)
                scene=PlanningScene(is_diff=True);scene.robot_state=self.state();scene.robot_state.is_diff=True;scene.robot_state.attached_collision_objects.insert(0,d)
                if not self.call(self.apply,ApplyPlanningScene.Request(scene=scene)).success:raise RuntimeError('Virtual replay ownership rejected')
            self.sync_scene()
            if s['kind']=='ownership':
                self.q=dict(s['q']);self.publish_state();self.visuals();continue
            names=s['joint_names'];positions=np.array(s['positions']);times=np.array(s['times']);start=time.monotonic()
            while True:
                elapsed=min(times[-1],(time.monotonic()-start)*self.speed)
                self.q.update({name:float(np.interp(elapsed,times,positions[:,i])) for i,name in enumerate(names)})
                self.publish_state();self.visuals()
                if elapsed>=times[-1]:break
                if self.cancelled:raise RuntimeError('Virtual replay cancelled')
                rclpy.spin_once(self,timeout_sec=.015)
        self.world=np.array(data['final_object']);self.sync_scene();self.visuals();self.event('replay_complete',face=data['face'],handovers=data['handovers'])
    def work(self):
        if self.pending is None:return
        op=self.pending;self.pending=None;self.busy=True;self.cancelled=False;self.status()
        try:
            faces=list(range(1,7)) if op.endswith('all') else [int(op.split('_')[1])]
            failures={}
            for face in faces:
                if self.cancelled:raise RuntimeError('Virtual job cancelled')
                self.active_face=face;self.detail='Planning face '+str(face) if op.startswith('plan') else 'Loading replay '+str(face);self.status()
                try:
                    path=self.output/f'face-{face}.json';data=None
                    if not op.startswith('plan') and path.exists():
                        try:
                            data=json.loads(path.read_text());validate_replay(data,self.cfg,self.point)
                            if data['face']!=face:raise ValueError('Cached face does not match requested face')
                        except (ValueError,KeyError,TypeError):data=None
                    if data is None:data=self.plan_face(face,self.point,force_handover=op=='plan_force_all')
                    if not data['success']:raise RuntimeError('No full route for face '+str(face)+': '+str(data.get('error')))
                    if not op.startswith('plan'):self.replay(data)
                except Exception as exc:
                    if self.cancelled or not op.startswith('plan'):raise
                    failures[str(face)]=str(exc)
                    self.event('face_failed',face=face,reason=str(exc))
            if op.startswith('plan'):
                (self.output/'plan-summary.json').write_text(json.dumps(dict(operation=op,attempted_faces=faces,failed_faces=failures),indent=2))
            self.detail=('Failed faces '+', '.join(failures)+'; all six attempted (virtual only)' if failures else 'Completed '+op+' (virtual only)')
        except Exception as exc:self.detail=str(exc);self.event('virtual_job_failed',operation=op,reason=str(exc))
        finally:self.busy=False;self.pending=None;self.status()

def main():
    virtual_domain(os.environ.get('ROS_DOMAIN_ID'))
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);p.add_argument('--speed',type=float,default=3.);a=p.parse_args()
    rclpy.init();s=Session(ROOT,a.output,a.speed)
    try:
        while rclpy.ok():rclpy.spin_once(s,timeout_sec=.05);s.work()
    finally:s.destroy_node();rclpy.shutdown()
if __name__=='__main__':main()
