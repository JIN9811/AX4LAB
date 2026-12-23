"""World XYZ placement marker on the existing search marker server."""
import json
import numpy as np
from visualization_msgs.msg import InteractiveMarker,InteractiveMarkerControl,Marker
from interactive_markers.menu_handler import MenuHandler
from rebot_vr_mock.point_place import validate_point
from scan_motion import pose
from face_input import FaceDialog
from rebot_vr_mock.placement_selection import load_target,save_target,face_number

MARKER='placement_point'


def placement_marker(point):
    xyz=validate_point(point);t=np.eye(4);t[:3,3]=xyz
    marker=InteractiveMarker();marker.name=MARKER;marker.header.frame_id='world'
    marker.description='';marker.pose=pose(t);marker.scale=.15
    control=InteractiveMarkerControl();control.name='point';control.always_visible=True
    control.interaction_mode=InteractiveMarkerControl.MOVE_3D
    ball=Marker(type=Marker.SPHERE);ball.pose.orientation.w=1.
    ball.scale.x=ball.scale.y=ball.scale.z=.03
    ball.color.r=1.;ball.color.g=.55;ball.color.b=.1;ball.color.a=1.
    control.markers=[ball];marker.controls=[control]
    for name,quat in [('move_x',(1,0,0,1)),('move_y',(0,0,1,1)),('move_z',(0,1,0,1))]:
        axis=InteractiveMarkerControl();axis.name=name;axis.interaction_mode=axis.MOVE_AXIS
        axis.orientation_mode=axis.FIXED
        axis.orientation.x,axis.orientation.y,axis.orientation.z,axis.orientation.w=np.array(quat,dtype=float)/np.sqrt(2.)
        marker.controls.append(axis)
    return marker


class PlaceTarget:
    def init_place_target(self):
        self.place_point,self.place_face=np.array([.45,0.,0.]),None
        try:self.place_point,self.place_face=load_target(self.a.output/'placement-point.json')
        except (ValueError,KeyError,TypeError) as exc:self.get_logger().warning('Invalid saved placement point: '+str(exc))
        self.face_dialog=FaceDialog(self.a.output/'face-dialog')
        self.server.insert(placement_marker(self.place_point),feedback_callback=self.edit_place_point)
        self.refresh_place_face();self.create_timer(.1,self.poll_place_face)

    def refresh_place_face(self):
        label=str(self.place_face) if self.place_face is not None else 'not set'
        self.place_menu=MenuHandler()
        self.place_menu.insert('Set Z = 0',callback=self.set_place_z0)
        self.place_menu.insert('Plan placement (NO MOTION)',callback=lambda f:self.place_menu_command('place_held_plan'))
        self.place_menu.insert(f'Place held specimen ({self.side.upper()} ARM)',callback=lambda f:self.place_menu_command('place_held'))
        self.place_menu.insert('Plan placement on UTM lower platen (NO MOTION)',callback=lambda f:self.place_menu_command('place_utm_plan'))
        self.place_menu.insert(f'Place on UTM lower platen ({self.side.upper()} ARM)',callback=lambda f:self.place_menu_command('place_utm'))
        self.place_menu.insert('Set UP face number (current: '+label+')...',callback=self.enter_place_face)
        self.place_menu.insert(f'Plan placement with UP face {label} (NO MOTION)',callback=lambda f:self.place_menu_command('place_held_face_plan'))
        self.place_menu.insert('Plan all 6 UP faces (NO MOTION)',callback=lambda f:self.place_menu_command('plan_all_held_faces'))
        self.place_menu.insert(f'Place held specimen with UP face {label} ({self.side.upper()} ARM)',callback=lambda f:self.place_menu_command('place_held_face'))
        self.place_menu.apply(self.server,MARKER);self.server.applyChanges()

    def set_place_face(self,face):
        with self.lock:
            if self.busy:return False
            face=face_number(face)
            save_target(self.a.output/'placement-point.json',self.place_point,face)
            self.place_face=face;self.refresh_place_face();return True

    def enter_place_face(self,feedback):
        with self.lock:
            if self.busy:return
            self.face_dialog.start(self.place_face)

    def poll_place_face(self):
        with self.lock:
            done,face,error=self.face_dialog.poll()
            if not done:return
            if error:self.detail=error;self.get_logger().warning(error)
            elif face is not None and not self.set_place_face(face):
                self.detail='Face was not changed because a task is running'

    def set_place_point(self,point):
        with self.lock:
            if self.busy:return False
            self.place_point=validate_point(point)
            save_target(self.a.output/'placement-point.json',self.place_point,getattr(self,'place_face',None))
            t=np.eye(4);t[:3,3]=self.place_point
            self.server.setPose(MARKER,pose(t));self.server.applyChanges()
            return True

    def set_place_z0(self,feedback):
        with self.lock:
            point=self.place_point.copy();point[2]=0.
            return self.set_place_point(point)

    def edit_place_point(self,feedback):
        if feedback.event_type!=feedback.POSE_UPDATE:return
        with self.lock:
            try:
                p=feedback.pose.position
                accepted=self.set_place_point([p.x,p.y,p.z])
            except ValueError as exc:
                accepted=False;self.detail=str(exc)
            if not accepted:
                t=np.eye(4);t[:3,3]=self.place_point
                self.server.setPose(MARKER,pose(t));self.server.applyChanges()

    def place_menu_command(self,operation):
        accepted,detail=self.command(operation)
        logger=self.get_logger()
        if accepted:logger.info(detail)
        else:logger.warning(detail)
        return accepted,detail
