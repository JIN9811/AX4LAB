import json,threading
from types import SimpleNamespace as NS
import numpy as np
from visualization_msgs.msg import InteractiveMarkerControl,Marker
from place_target import PlaceTarget,placement_marker


def test_marker_is_unlabelled_sphere_with_three_world_translation_axes():
    marker=placement_marker([.4,-.1,0.])
    assert marker.header.frame_id=='world' and marker.description==''
    assert marker.controls[0].markers[0].type==Marker.SPHERE
    axes=[c for c in marker.controls if c.interaction_mode==InteractiveMarkerControl.MOVE_AXIS]
    assert [c.name for c in axes]==['move_x','move_y','move_z']
    assert not any(c.interaction_mode==InteractiveMarkerControl.ROTATE_AXIS for c in marker.controls)


def test_set_z_zero_preserves_xy_and_only_updates_marker_and_saved_point(tmp_path):
    poses=[]
    n=NS(lock=threading.RLock(),busy=False,place_point=np.array([.6,-.2,.083]),
         a=NS(output=tmp_path),server=NS(setPose=lambda name,p:poses.append(p),applyChanges=lambda:None))
    n.set_place_point=lambda p:PlaceTarget.set_place_point(n,p)
    PlaceTarget.set_place_z0(n,None)
    np.testing.assert_array_equal(n.place_point,[.6,-.2,0.])
    assert poses[-1].position.z==0
    assert json.loads((tmp_path/'placement-point.json').read_text())['xyz_m']==[.6,-.2,0.]


def test_busy_marker_edit_is_rejected_without_replacing_target(tmp_path):
    n=NS(lock=threading.RLock(),busy=True,place_point=np.array([.6,0,.1]))
    assert PlaceTarget.set_place_point(n,[.5,0,0]) is False
    np.testing.assert_array_equal(n.place_point,[.6,0,.1])


def test_face_selection_saves_without_motion_and_survives_point_drag(tmp_path):
    n=NS(lock=threading.RLock(),busy=False,place_point=np.array([.45,0,0]),place_face=None,
         a=NS(output=tmp_path),server=NS(setPose=lambda *a:None,applyChanges=lambda:None),refresh_place_face=lambda:None)
    assert PlaceTarget.set_place_face(n,4)
    assert PlaceTarget.set_place_point(n,[.5,.1,0])
    saved=json.loads((tmp_path/'placement-point.json').read_text())
    assert saved['up_face']==4 and saved['xyz_m']==[.5,.1,0.]
    n.busy=True
    assert not PlaceTarget.set_place_face(n,2)
    assert n.place_face==4


def test_original_place_menu_keeps_its_commands_and_numbered_place_is_additional(monkeypatch):
    import place_target
    entries=[];commands=[]
    class Menu:
        def insert(self,title,callback):entries.append((title,callback));return len(entries)
        def apply(self,*args):pass
    monkeypatch.setattr(place_target,'MenuHandler',Menu)
    n=NS(side='right',place_face=3,set_place_z0=lambda f:None,enter_place_face=lambda f:None,
         place_menu_command=commands.append,server=NS(applyChanges=lambda:None))
    PlaceTarget.refresh_place_face(n)
    assert [e[0] for e in entries[:3]]==['Set Z = 0','Plan placement (NO MOTION)','Place held specimen (RIGHT ARM)']
    for _,callback in entries:callback(None)
    assert commands==['place_held_plan','place_held','place_held_face_plan','plan_all_held_faces','place_held_face']
