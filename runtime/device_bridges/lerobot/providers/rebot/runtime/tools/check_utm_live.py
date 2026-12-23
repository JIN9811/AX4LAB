#!/usr/bin/env python3
"""Isolated ROS gap/menu acceptance. Fake serial and scene only; no motors."""
import copy
import json
import os
from pathlib import Path
import tempfile
import time


def main():
    if os.environ.get('ROS_DOMAIN_ID')!='179':raise RuntimeError('Requires isolated ROS domain 179')
    import rclpy
    from rclpy.node import Node
    from rclpy.executors import SingleThreadedExecutor
    from moveit_msgs.srv import ApplyPlanningScene,GetPlanningScene
    from moveit_msgs.msg import PlanningScene,CollisionObject
    from visualization_msgs.msg import InteractiveMarkerFeedback
    from visualization_msgs.srv import GetInteractiveMarkers
    from rebot_vr_mock.utm_node import UTMSceneNode
    from rebot_vr_mock.utm_live import REFERENCE_ABS_MM, REFERENCE_GAP_MM
    raw=REFERENCE_ABS_MM-100.
    start_gap=REFERENCE_GAP_MM+100.

    class Serial:
        def __init__(self):self.raw=raw;self.connected=True;self.calls=[]
        def read(self,profile_id='',*,reconnect=False):
            self.calls.append(reconnect)
            if not self.connected:return {'state':'disconnected'}
            return dict(profile_id='test',state='connected',stale=False,age_s=0.,
                measurement=dict(valid=True,checksum_valid=True,received_at=time.time(),
                                 units={'disp2':'mm'},values={'disp2':self.raw}))

    class Dialog:
        def __init__(self):self.current=None;self.value=None
        def start(self,current):self.current=current;return True
        def poll(self):
            value=self.value;self.value=None
            return value is not None,value,None
        def close(self):pass

    with tempfile.TemporaryDirectory() as tmp:
        state=Path(tmp)/'state.json'
        rclpy.init(args=['--ros-args','-p','serial_enabled:=false','-p','state_file:='+str(state)])
        harness=Node('utm_live_acceptance',use_global_arguments=False)
        scene={'value':PlanningScene()};objects={}
        def applied(request,response):
            for obj in request.scene.world.collision_objects:
                if obj.operation==CollisionObject.MOVE:
                    objects[obj.id].pose=copy.deepcopy(obj.pose)
                else:objects[obj.id]=copy.deepcopy(obj)
            scene['value'].world.collision_objects=list(objects.values())
            if request.scene.allowed_collision_matrix.entry_names:
                scene['value'].allowed_collision_matrix=request.scene.allowed_collision_matrix
            response.success=True;return response
        harness.create_service(ApplyPlanningScene,'/apply_planning_scene',applied)
        def query(request,response):
            if 'value' in scene:response.scene=scene['value']
            return response
        harness.create_service(GetPlanningScene,'/get_planning_scene',query)
        node=UTMSceneNode();serial=Serial();dialog=Dialog()
        node.serial=serial;node.serial_enabled=True;node.dialog=dialog
        executor=SingleThreadedExecutor();executor.add_node(node);executor.add_node(harness)
        def wait(check,timeout=10):
            until=time.monotonic()+timeout
            while time.monotonic()<until:
                executor.spin_once(timeout_sec=.03)
                if check():return
            raise AssertionError({'gap':node.gap,'visual':node.visual_gap,'error':node.live.error})
        def settle(seconds=.8):
            until=time.monotonic()+seconds
            while time.monotonic()<until:executor.spin_once(timeout_sec=.03)
        try:
            wait(lambda:node.visual_gap is not None and abs(node.visual_gap-start_gap)<1e-6)
            mesh=next(o for o in scene['value'].world.collision_objects if o.id=='qm100t_crosshead')
            expected=node.model.collision_mesh('Crosshead',start_gap)[0]
            assert abs(min(v.z for v in mesh.meshes[0].vertices)+mesh.pose.position.z-expected[:,2].min())<1e-6
            client=harness.create_client(GetInteractiveMarkers,'/utm/interactive/get_interactive_markers')
            wait(lambda:client.service_is_ready())
            future=client.call_async(GetInteractiveMarkers.Request());wait(future.done)
            markers=future.result().markers;assert len(markers)==1
            marker=markers[0]
            assert len(marker.controls[0].markers)==6
            menu={e.title:e.id for e in marker.menu_entries}
            assert set(menu)=={'Reconnect','Input range (mm)'}
            feedback=harness.create_publisher(InteractiveMarkerFeedback,'/utm/interactive/feedback',10)
            wait(lambda:feedback.get_subscription_count()>0)
            # InteractiveMarkerServer reserves a newly-created marker for 1 s.
            settle(1.1)
            def click(title):
                msg=InteractiveMarkerFeedback();msg.header.frame_id='world';msg.marker_name='qm100t'
                msg.client_id='utm_acceptance';msg.control_name='utm_menu';msg.event_type=msg.MENU_SELECT
                msg.menu_entry_id=menu[title];feedback.publish(msg)
            click('Input range (mm)');wait(lambda:dialog.current is not None)
            dialog.value=100.;wait(lambda:node.visual_gap==100.)
            serial.raw+=10.;wait(lambda:node.visual_gap==90.)
            serial.connected=False;wait(lambda:not node.live.connected)
            settle();assert node.visual_gap==90.
            # Offline manual entry stays in place even if serial resumes.
            dialog.value=80.;wait(lambda:node.visual_gap==80.)
            serial.connected=True;settle();assert node.visual_gap==80.
            click('Reconnect');wait(lambda:True in serial.calls and node.visual_gap==90.)
            saved=json.loads(state.read_text());assert saved['gap_mm']==90.
            assert saved['references']['test']==[raw,100.]
            print(json.dumps({'ok':True,'live_start_gap_mm':start_gap,'input_gap_mm':100,
                'tracked_gap_mm':90,'disconnect_retained':True,'offline_manual_retained':True,
                'reconnect_menu':True,'input_menu':True,'collision_matches_visual':True,
                'state_saved':True,'motor_commands':0}))
        finally:
            node.destroy_node();harness.destroy_node();executor.shutdown();rclpy.shutdown()


if __name__=='__main__':main()
