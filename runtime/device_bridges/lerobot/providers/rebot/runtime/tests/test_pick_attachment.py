"""An observed object must not move when switching to retained planning joints."""
import copy
from types import SimpleNamespace as NS
import numpy as np
import pytest
from moveit_msgs.msg import CollisionObject, RobotState
from shape_msgs.msg import SolidPrimitive
from grasp_pick import PickMixin
from grasp_place import PlaceMixin, matrix
from scan_motion import pose


@pytest.mark.parametrize('side',['left','right'])
@pytest.mark.parametrize('cad',[False,True])
def test_attach_preserves_observed_world_box_at_retained_start(monkeypatch,side,cad):
    import rebot_vr_mock.grasp_geometry as geometry
    state=RobotState();state.joint_state.name=[side+'_joint1']
    state.joint_state.position=[.1]  # measured FK is 9 mm below command FK
    observed=np.eye(4);observed[:3,3]=[.59,.02,.018]
    obj=CollisionObject(id='grasp_search_specimen');obj.header.frame_id='world'
    obj.primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[.032,.033,.026])]
    obj.primitive_poses=[pose(observed)]
    original=copy.deepcopy(obj);sent=[]
    def forward(model,joints):
        tcp=np.eye(4);tcp[:3,3]=[.59,.02,joints[side+'_joint1']]
        return {side+'_tcp':tcp}
    monkeypatch.setattr(geometry,'fk',forward)
    def retained(s):
        s.joint_state.position=[.109]
        return s
    def service(client,request):
        if hasattr(request,'components'):return NS(scene=NS(robot_state=copy.deepcopy(state)))
        sent.append(request.scene);return NS(success=True)
    overlay=[]
    n=NS(side=side,model=None,pick_object=obj,pick_scene=None,pick_apply=None,
         specimen_generation=0, update_attached_visual=lambda obj, link: overlay.append((obj,link)),
         draw_specimen_marker=lambda obj, link: None, publish=lambda: None,
         pick_live_start=retained,pick_service=service,pick_cad_object=copy.deepcopy(obj) if cad else None)
    n.place_attachment=lambda tcp:PlaceMixin.place_attachment(n,tcp)
    PickMixin.pick_attach_object(n)
    assert len(sent)==1
    attachment=sent[0].robot_state.attached_collision_objects[0]
    assert n.specimen_generation == 1 and n.scene_has_payload
    assert overlay == [(attachment.object, side+'_tcp')]
    tcp=forward(None,{side+'_joint1':.109})[side+'_tcp']
    world=tcp@matrix(attachment.object.pose)@matrix(attachment.object.primitive_poses[0])
    np.testing.assert_allclose(world,observed,atol=1e-12)
    assert attachment.object.primitives==original.primitives
    assert obj==original
    assert attachment.link_name==side+'_tcp'
    assert sent[0].is_diff and sent[0].robot_state.is_diff
    assert not sent[0].robot_state.joint_state.name  # no motor/scene joint override
    assert not sent[0].allowed_collision_matrix.entry_names
    if cad:
        assert n.held_cad['attachment']==attachment and n.held_cad['attachment'] is not attachment
        np.testing.assert_allclose(n.held_cad['reference'],observed)
    else:assert n.held_cad is None


def test_missing_retained_start_does_not_attach():
    calls=[]
    def unavailable(state):raise RuntimeError('No fresh retained motor target')
    n=NS(pick_scene=None,pick_service=lambda *a:(calls.append(a) or NS(scene=NS(robot_state=RobotState()))),
         pick_live_start=unavailable)
    with pytest.raises(RuntimeError,match='retained'):
        PickMixin.pick_attach_object(n)
    assert len(calls)==1
