import json,threading
from pathlib import Path
from types import SimpleNamespace as NS
import numpy as np
import pytest
from grasp_search import Search


def test_region_menu_routes_each_surface_and_arm_operation(monkeypatch):
    import grasp_search
    entries = []
    class Menu:
        def insert(self, label, **kw):
            entries.append((label,kw))
            return len(entries)
    monkeypatch.setattr(grasp_search,'MenuHandler',Menu)
    calls=[]
    n=NS(command=lambda op,side=None:calls.append((op,side)),
         search_surface_menu=lambda feedback,name:calls.append(('surface',name)))
    Search.build_search_menu(n)
    parents={label:i for i,(label,opts) in enumerate(entries,1) if 'parent' not in opts}
    clear = 'Clear task specimen (no robot motion)'
    assert list(parents)==['Search surface','Left arm','Right arm','Stop search',clear]
    entries[parents[clear]-1][1]['callback'](None)
    assert calls == [('reset_specimen', None)]
    for parent in ('Search surface','Left arm','Right arm'):
        children=[(label,opts['callback']) for label,opts in entries if opts.get('parent')==parents[parent]]
        if parent=='Search surface':
            assert [label for label,_ in children]==list(grasp_search.SURFACE_LABELS.values())
            expected=[('surface',name) for name in grasp_search.SURFACE_LABELS]
        else:
            expected=[(op,parent.split()[0].lower()) for op in
                      ('scan','pick','mtc_observe_plan','graspnet_mtc_plan','graspnet_mtc_pick')]
        calls.clear()
        for _,callback in children:
            callback(None)
        assert calls==expected


def test_busy_worker_cannot_switch_arm():
    n=NS(lock=threading.RLock(),busy=True)
    assert Search.command(n,'pick',side='left')==(False,'Search worker busy; Stop first')


@pytest.mark.parametrize('operation',['scan','pick'])
@pytest.mark.parametrize('backend',['yolo_obb','graspnet'])
def test_three_view_menu_never_silently_uses_one_view_backend(operation,backend):
    n=NS(lock=threading.RLock(),busy=False,recovery_required=False,a=NS(grasp_backend=backend),
         get_logger=lambda:NS(warning=lambda msg:None))
    ok,message=Search.command(n,operation,side='left')
    assert not ok and 'yolo_foundationpose' in message


@pytest.mark.parametrize('side',['left','right'])
def test_arm_switch_routes_camera_finger_and_place_label(side):
    from rebot_vr_mock.model import build_model
    from rebot_vr_mock.grasp_geometry import fk
    import xml.etree.ElementTree as ET
    root=Path(__file__).resolve().parents[1]
    model=ET.fromstring(build_model(root/'src/rebot_vr_mock/vendor')[0]);events=[]
    n=NS(side='right' if side=='left' else 'left',model=model,
         pick_fingers={'left':'left service','right':'right service'},
         pick_gripper_models={'left':'left model','right':'right model'},
         gate=NS(clear=lambda:None),clear_candidates=lambda:None,
         refresh_place_face=lambda:events.append('place refreshed'),assert_scan_empty=lambda:None)
    Search.select_arm(n,side)
    assert n.side==side and n.other!=side
    assert n.pick_finger==side+' service' and n.pick_gripper_model==side+' model'
    frames=fk(model,{})
    np.testing.assert_allclose(n.tcp_camera,np.linalg.inv(frames[side+'_tcp'])@frames[side+'_camera_color_optical_frame'])
    assert events==['place refreshed']


def test_three_view_scan_captures_before_batch_inference(tmp_path):
    from grasp_tri_view import TriViewCapture
    events=[]
    class BatchReached(Exception):pass
    def capture(index,**kw):
        events.append(('capture',index));return tmp_path/str(index)
    def add(folder,index,**kw):
        assert kw['estimate_pose'] is False
        frames.append({'detection':{'detected':True,'world_center':[.35,0,.02]},'source':str(folder)})
    def run_batch(*a):events.append(('batch',));raise BatchReached()
    frames=[]
    n=NS(side='right',capture_frames=frames,capture=capture,add_capture=add,multiview_result=None,
         pick_check=lambda:None,pick_right={},tcp_camera=np.eye(4),settle=lambda *a:None,
         log=lambda *a,**kw:None,publish=lambda:None,
         preview_one=lambda t:NS(error_code=NS(val=1),trajectory=NS(joint_trajectory=NS(points=[1]))),
         execute=lambda *a:events.append(('move',)),run_multiview_inference=run_batch)
    with pytest.raises(BatchReached):TriViewCapture.capture_three_views(n)
    assert events==[('capture',0),('move',),('capture',1),('move',),('capture',2),('batch',)]


def test_scan_only_candidates_use_home_pose_for_later_preview():
    from grasp_pick import PickMixin
    q={'right_joint1':0.}
    n=NS(_single_pick=lambda **kw:None,return_scan_home=lambda:None,inference_reference=q,
         candidates=[(1,2,3,{'right_joint1':1.})])
    PickMixin.single_pick(n,scan_only=True)
    assert n.candidates==[(1,2,3,q)] and n.phase=='SCAN_DONE'


def test_new_arm_pick_revokes_previous_arm_specimen_touch(tmp_path):
    from test_foundation_integration import probe
    from grasp_pick import PickMixin
    n,sent=probe(tmp_path);PickMixin.pick_world_object(n)
    old=sent[-1];n.side='left'
    n.pick_service=lambda c,r:NS(scene=old) if c=='get' else (sent.append(r.scene) or NS(success=True))
    PickMixin.pick_world_object(n)
    acm=sent[-1].allowed_collision_matrix;i=acm.entry_names.index('grasp_search_specimen')
    for side in ('left','right'):
        for suffix in ('_gripper_end','_gripper_left','_gripper_right'):
            j=acm.entry_names.index(side+suffix)
            assert acm.entry_values[i].enabled[j] == (side=='left')


def test_depth_erosion_early_return_cannot_reuse_previous_view_hypotheses():
    from foundationpose_multiview import view_hypotheses
    estimator=NS(poses='previous view poses',register=lambda **kw:np.eye(4))
    assert view_hypotheses(estimator,dict(K=None,rgb=None,depth=None,mask=None),5)==[]


def test_joint_view_scoring_keeps_lower_ranked_single_view_hypotheses():
    from foundationpose_multiview import view_hypotheses
    class Tensor:
        def __init__(self,value):self.value=value
        def __getitem__(self,key):return Tensor(self.value[key])
        def detach(self):return self
        def cpu(self):return self
        def numpy(self):return self.value
    poses=np.repeat(np.eye(4)[None],6,axis=0)
    poses[:,0,3]=np.arange(6)
    estimator=NS(poses=None,get_tf_to_centered_mesh=lambda:Tensor(np.eye(4)))
    estimator.register=lambda **kw:setattr(estimator,'poses',Tensor(poses))
    result=view_hypotheses(estimator,dict(K=None,rgb=None,depth=None,mask=None),5)
    np.testing.assert_array_equal(result,poses)
