"""Idle status must not rebuild or retransmit an unchanged scan visualization."""
from copy import deepcopy
from types import SimpleNamespace as NS
import numpy as np
import pytest
import grasp_search
from grasp_search import Search
from specimen_reset import SpecimenReset
from rebot_vr_mock.grasp_search import Region
from visualization_msgs.msg import Marker


def node(tmp_path):
    visuals=[];statuses=[]
    n=SpecimenReset()
    n.__dict__.update(tracking_epoch='1234',a=NS(output=tmp_path,grasp_backend='yolo_foundationpose'),side='right',
         phase='FOUND',detail='ready',busy=False,recovery_required=False,
         mtc_transfer={'phase':'IDLE','busy':False},
         region=Region(),reports=[],candidates=[],preview_paths=[],
         place_point=np.array([.4,0.,0.]),place_face=6,
         scene_points=[[.1,.2,.3],[.4,.5,.6]],
         scene_colors=[[1.,0.,0.],[.3,.4,.5]],scene_target=[True,False],
         attached_visual=None,pub=NS(publish=lambda v:visuals.append(deepcopy(v))),
         state_pub=NS(publish=lambda v:statuses.append(v)))
    return n,visuals,statuses


def test_idle_and_status_changes_do_not_rebuild_geometry(tmp_path,monkeypatch):
    n,visuals,statuses=node(tmp_path)
    Search._publish(n)
    def unexpected_point(**kwargs):raise AssertionError('Idle geometry rebuilt')
    monkeypatch.setattr(grasp_search,'Point',unexpected_point)
    n.phase='HOME_DONE';n.detail='home';n.busy=True
    n.home_completion={'sides':['left'],'completed_at':1.}
    Search._publish(n);Search._publish(n)
    assert len(statuses)==3 and len(visuals)==1
    assert (tmp_path/'status.json').exists()


def test_only_specimen_points_are_sent_without_changing_source_cloud(tmp_path):
    n,visuals,_=node(tmp_path)
    original=deepcopy((n.scene_points,n.scene_colors,n.scene_target))
    Search._publish(n)
    clouds=[m for m in visuals[-1].markers if m.type==Marker.POINTS and m.action==Marker.ADD]
    assert [m.ns for m in clouds]==['specimen_cloud']
    assert [(p.x,p.y,p.z) for p in clouds[0].points]==[(.1,.2,.3)]
    assert (n.scene_points,n.scene_colors,n.scene_target)==original


def test_background_changes_do_not_rebuild_or_serialize_display(tmp_path):
    n,visuals,_=node(tmp_path);Search._publish(n)
    # A hidden background coordinate must never enter the visualization JSON key.
    n.scene_points[1][0]=object()
    n.scene_colors[1][0]=object()
    Search._publish(n)
    assert len(visuals)==1


def test_unsegmented_capture_has_no_background_cloud(tmp_path):
    n,visuals,_=node(tmp_path);n.scene_target=[False,False]
    Search._publish(n)
    assert not any(m.type==Marker.POINTS and m.action==Marker.ADD for m in visuals[-1].markers)


@pytest.mark.parametrize('change',[
    lambda n:n.scene_points[0].__setitem__(0,.11),
    lambda n:n.scene_colors[0].__setitem__(0,.8),
    lambda n:n.scene_target.__setitem__(0,False),
    lambda n:setattr(n,'attached_visual',('left_tcp',[[0.,0.,.02]],[[1.,0.,0.]])),
    lambda n:n.preview_paths.append([[0.,0.,0.],[.1,0.,0.]]),
    lambda n:n.reports.append({'index':0,'reachable':True,'camera':np.eye(4).tolist()}),
    lambda n:n.candidates.append((np.array([.9,.02,0.,.03]),np.eye(4),np.eye(4),{})),
])
def test_geometry_changes_are_published_once_including_in_place_edits(tmp_path,change):
    n,visuals,_=node(tmp_path);Search._publish(n)
    change(n);Search._publish(n);Search._publish(n)
    assert len(visuals)==2


def test_attachment_frame_change_keeps_tf_following(tmp_path):
    n,visuals,_=node(tmp_path)
    n.attached_visual=('left_tcp',[[0.,0.,.02]],[[1.,0.,0.]])
    Search._publish(n)
    n.attached_visual=('right_tcp',[[0.,0.,.02]],[[1.,0.,0.]])
    Search._publish(n);Search._publish(n)
    clouds=[m for m in visuals[-1].markers if m.ns=='specimen_cloud']
    assert len(visuals)==2 and clouds[0].frame_locked
    assert clouds[0].header.frame_id=='right_tcp'


def test_candidate_selection_updates_visual(tmp_path):
    n,visuals,_=node(tmp_path)
    n.a.grasp_backend='graspnet'
    n.candidate_backend='yolo_obb'
    n.candidates=[(np.array([.9,.02,0.,.03]),np.eye(4),np.eye(4),{}),
                  (np.array([.8,.03,0.,.04]),np.eye(4),np.eye(4),{})]
    Search._publish(n);n.display_candidate=1;Search._publish(n);Search._publish(n)
    assert len(visuals)==2
    assert [m.id for m in visuals[-1].markers if m.ns=='grasps']==[1]


def test_clearing_cloud_removes_old_markers_once(tmp_path):
    n,visuals,_=node(tmp_path);Search._publish(n)
    n.scene_points=[];n.scene_colors=[];n.scene_target=[]
    Search._publish(n);Search._publish(n)
    assert len(visuals)==2
    assert len(visuals[-1].markers)==1
    assert visuals[-1].markers[0].action==Marker.DELETEALL


def test_failed_publish_does_not_cache_unsent_visual(tmp_path):
    n,visuals,_=node(tmp_path);publish=n.pub.publish
    def failed(message):raise RuntimeError('transport failed')
    n.pub.publish=failed
    with pytest.raises(RuntimeError,match='transport failed'):Search._publish(n)
    n.pub.publish=publish;Search._publish(n);Search._publish(n)
    assert len(visuals)==1


def test_tracking_replaces_old_specimen_without_erasing_live_writer(tmp_path):
    n,visuals,_=node(tmp_path)
    Search._publish(n)
    (tmp_path/'tracking.enabled').touch()
    Search._publish(n)
    assert any(m.ns=='specimen_cloud' and m.action==Marker.DELETE for m in visuals[-1].markers)
    assert all(m.action!=Marker.DELETEALL for m in visuals[-1].markers)
    assert all(m.ns!='d555_live_specimen' for m in visuals[-1].markers)


def test_grasp_lines_end_at_tcp_fingertips_not_an_extra_grasp_depth(tmp_path):
    n,visuals,_=node(tmp_path)
    target=np.eye(4);target[:3,3]=[.4,.2,.3]
    n.candidates=[(np.array([.9,.05,0.,.04]),target,target.copy(),{})]
    Search._publish(n)
    marker=next(m for m in visuals[-1].markers if m.ns=='grasps')
    assert max(p.x for p in marker.points)==pytest.approx(.4)


def test_planned_visual_keeps_adjusted_pose_and_all_search_candidates(tmp_path):
    from grasp_candidate_display import select_planned_grasp
    n,visuals,_=node(tmp_path)
    raw=np.eye(4);raw[:3,3]=[.3,.1,.2]
    n.candidates=[(np.array([.9,.02,0.,.04]),raw,raw.copy(),{}) for _ in range(4)]
    original=deepcopy(n.candidates)
    target=np.eye(4);target[:3,:3]=[[0.,-1.,0.],[1.,0.,0.],[0.,0.,1.]]
    target[:3,3]=[.5,.2,.4]
    select_planned_grasp(n,2,target,width=.05)
    Search._publish(n);Search._publish(n)
    markers=[m for m in visuals[-1].markers if m.ns=='grasps']
    assert len(markers)==1 and markers[0].id==2
    points=np.array([[p.x,p.y,p.z] for p in markers[0].points])
    np.testing.assert_allclose(points[[0,2]].mean(axis=0),target[:3,3])
    assert np.linalg.norm(points[0]-points[2])==pytest.approx(.05)
    assert len(visuals)==1 and len(n.candidates)==4
    for before,after in zip(original,n.candidates):
        for a,b in zip(before[:3],after[:3]):np.testing.assert_array_equal(a,b)
    # A later capture must never inherit the previous solve's corrected pose.
    n.candidates=list(original)
    Search._publish(n)
    points=[p for m in visuals[-1].markers if m.ns=='grasps' for p in m.points]
    assert max(p.x for p in points)==pytest.approx(.3)


def test_face_generated_grasp_is_shown_without_a_raw_candidate(tmp_path):
    from grasp_candidate_display import select_planned_grasp
    n,visuals,_=node(tmp_path)
    target=np.eye(4);target[:3,3]=[.4,.2,.3]
    select_planned_grasp(n,12,target,width=.05)
    Search._publish(n)
    assert [m.id for m in visuals[-1].markers if m.ns=='grasps']==[12]
