import json
from types import SimpleNamespace as NS
import numpy as np
import pytest
from reorient_virtual import Session


def test_moving_placement_invalidates_cached_replay_by_point(tmp_path):
    from rebot_vr_mock.bimanual_reorient import validate_replay
    poses=[]
    s=NS(busy=False,pending=None,point=np.array([.45,0,0]),output=tmp_path,
         server=NS(setPose=lambda name,p:poses.append(p),applyChanges=lambda:None))
    assert Session.update_point(s,[.50,.1,.083])
    assert json.loads((tmp_path/'point.json').read_text())['xyz_m']==[.5,.1,.083]
    assert poses[-1].position.x==.5
    assert poses[-1].position.z==.083
    s.busy=True
    assert Session.update_point(s,[.6,0,0]) is False
    np.testing.assert_array_equal(s.point,[.5,.1,.083])


def test_wrong_replay_is_rejected_before_reset_or_publishing():
    s=NS(cfg={'sha256':'expected'},point=[.45,0,0])
    with pytest.raises(ValueError):Session.replay(s,{'success':False})


def test_second_virtual_command_cannot_replace_pending_job():
    s=NS(busy=False,pending=None,cancelled=False)
    assert Session.enqueue(s,'plan_all')[0]
    assert not Session.enqueue(s,'replay_all')[0]
    assert s.pending=='plan_all'


def test_all_faces_are_attempted_when_one_face_has_no_route(tmp_path):
    calls=[]
    def plan(face,point,force_handover=False):
        calls.append(face)
        return {'success':face!=1,'error':'unreachable' if face==1 else None}
    s=NS(pending='plan_all',busy=False,cancelled=False,point=np.array([.45,0,0]),
         output=tmp_path,status=lambda:None,event=lambda *a,**k:None,plan_face=plan)
    Session.work(s)
    assert calls==list(range(1,7))
    assert '1' in s.detail and 'failed' in s.detail.lower()
    assert not s.busy


def test_cancelled_all_faces_stops_without_attempting_next_face(tmp_path):
    calls=[]
    def plan(face,point,force_handover=False):
        calls.append(face);s.cancelled=True
        raise RuntimeError('Virtual job cancelled')
    s=NS(pending='plan_all',busy=False,cancelled=False,point=np.array([.45,0,0]),
         output=tmp_path,status=lambda:None,event=lambda *a,**k:None,plan_face=plan)
    Session.work(s)
    assert calls==[1]
    assert not s.busy


def test_each_intermediate_search_uses_original_donor(tmp_path,monkeypatch):
    import reorient_task
    from reorient_task import ReorientTask
    import copy
    seen=[]
    s=NS(output=tmp_path,edge=.0256,holder=None,stages=[],event=lambda *a,**k:None)
    s.reset_virtual=lambda:setattr(s,'holder',None)
    s.snapshot=lambda:copy.deepcopy((s.holder,s.stages))
    def restore(value):s.holder,s.stages=copy.deepcopy(value)
    s.restore=restore;s.pickup=lambda g:setattr(s,'holder','right')
    s.try_transfer_place=lambda *a:None
    def candidates(face,limit=16):seen.append((face,s.holder));return [None]
    s.handover_candidates=candidates
    s.handover=lambda endpoint:setattr(s,'holder','left')
    s.save=lambda *a,**k:{'success':False}
    monkeypatch.setattr(reorient_task,'grasp_frames',lambda edge:[{'approach_axis':2,'approach_sign':-1}])
    assert not ReorientTask.plan_face(s,5,[.45,0,0],force_handover=True)['success']
    assert seen==[(6,'right'),(1,'right'),(3,'right')]


def test_start_waits_for_current_session_not_recent_previous_status(tmp_path,monkeypatch):
    import reorient
    calls=[]
    def status():
        calls.append(1)
        return {'running':True,'session':{'status_age_s':.5,'timestamp':99.5 if len(calls)==1 else 100.1}}
    monkeypatch.setattr(reorient,'ROOT',tmp_path)
    monkeypatch.setattr(reorient,'inspect',lambda:None)
    monkeypatch.setattr(reorient.subprocess,'run',lambda *a,**k:None)
    monkeypatch.setattr(reorient,'status',status)
    monkeypatch.setattr(reorient.time,'time',lambda:100.)
    monkeypatch.setattr(reorient.time,'sleep',lambda s:None)
    reorient.start(headless=True)
    assert len(calls)==2


def test_selected_face_is_stored_on_point_and_only_explicit_action_queues_motion(tmp_path):
    s=NS(busy=False,pending=None,point=np.array([.45,0,0]),selected_face=5,output=tmp_path,
         refresh_face_menu=lambda:None,server=NS(setPose=lambda *a:None,applyChanges=lambda:None))
    assert Session.set_face(s,2)
    assert s.pending is None
    Session.update_point(s,[.5,.1,0])
    saved=json.loads((tmp_path/'point.json').read_text())
    assert saved['up_face']==2 and saved['xyz_m']==[.5,.1,0]
    Session.enqueue(s,'place_selected')
    assert s.pending=='face_2'


def test_selected_face_does_not_replay_a_differently_numbered_cache(tmp_path):
    d={'success':True,'simulation':True,'physical_execution':False,'domain':176,'face':1,'model':{'sha256':'abc'},'point_m':[.45,0,0],
       'stages':[{'kind':'motion','name':'m','start':{'j':0.},'holder':None,'joint_names':['j'],'positions':[[0.],[.1]],'times':[0.,1.]}]}
    (tmp_path/'face-2.json').write_text(json.dumps(d));played=[]
    s=NS(pending='face_2',busy=False,cancelled=False,point=np.array([.45,0,0]),cfg={'sha256':'abc'},output=tmp_path,
         status=lambda:None,event=lambda *a,**k:None,plan_face=lambda face,*a,**k:{'success':True,'face':face},replay=lambda data:played.append(data['face']))
    Session.work(s)
    assert played==[2]
