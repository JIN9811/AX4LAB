import copy
import numpy as np
import pytest
from rebot_vr_mock.held_route_rebase import rebase_remaining


def test_measured_attachment_rebases_later_transfer_without_changing_arm_targets():
    q={'left_joint1':0.,'right_joint1':0.,'right_gripper_joint1':.01,'right_gripper_joint2':.015}
    eye=np.eye(4).tolist()
    stages=[dict(kind='motion',name='donor_open',side='right',start=dict(q),holder='left',relative=eye,world=eye,contact_sides=['left','right'],joint_names=['right_gripper_joint1','right_gripper_joint2'],positions=[[.012,.017],[.02,.03]],times=[0.,1.]),
            dict(kind='motion',name='receiver_close',side='right',start={},holder='left',relative=eye,world=eye,contact_sides=['left','right'],joint_names=['right_gripper_joint1','right_gripper_joint2'],positions=[[.02,.03],[.01,.015]],times=[0.,1.]),
            dict(kind='ownership',name='transfer',q={},holder='right',relative=eye,world=eye,contact_sides=['left','right'])]
    def frames(model,q):
        left=np.eye(4);left[0,3]=.5;right=np.eye(4);right[1,3]=.2
        return {'left_tcp':left,'right_tcp':right}
    actual=np.eye(4);actual[2,3]=.002
    out=rebase_remaining(stages,q,'left',actual,None,[.5,0,0],5,[.0256]*3,frames=frames)
    assert out[0]['positions'][0]==[.01,.015]
    assert out[0]['positions'][-1]==[.02,.03]
    assert out[2]['q']['right_joint1']==0.
    np.testing.assert_allclose(out[2]['relative'],np.linalg.inv(frames(None,q)['right_tcp'])@frames(None,q)['left_tcp']@actual)
    assert stages[0]['positions'][0]==[.012,.017]  # no mutation of original proof


def test_bad_measured_release_face_is_rejected_before_opening():
    t=np.eye(4);t[0,0]=t[2,2]=-1
    q={'left_joint1':0.}
    s=dict(kind='motion',name='place_open',side='left',start=q,holder='left',relative=np.eye(4).tolist(),world=np.eye(4).tolist(),contact_sides=['left'],joint_names=['left_gripper_joint1','left_gripper_joint2'],positions=[[.01,.015],[.02,.03]],times=[0.,1.])
    q.update(left_gripper_joint1=.01,left_gripper_joint2=.015)
    def frames(model,q):
        tcp=np.eye(4);tcp[:3,3]=[.5,0,.0168]
        return {'left_tcp':tcp}
    with pytest.raises(ValueError,match='not level'):
        rebase_remaining([s],q,'left',t,None,[.5,0,0],5,[.0256]*3,frames=frames)


def test_reused_pose_intents_are_bound_to_same_specimen_face_point_and_holder():
    import rebot_vr_mock.held_route_rebase as m
    import numpy as np
    assert hasattr(m,'reuse_pose_intents')
    seed={'holder':'right','face':6,'point':[.4,-.2,.01]}
    cached={**seed,'reference':np.eye(4).tolist(),'stages':[{'name':'receiver_pre'}]}
    assert m.reuse_pose_intents(seed,cached,np.eye(4))['remaining_stages']==cached['stages']
    for key,value in [('holder','left'),('face',1),('point',[.4,0,.01])]:
        changed={**seed,key:value}
        assert 'remaining_stages' not in m.reuse_pose_intents(changed,cached,np.eye(4))
    different=np.eye(4);different[0,3]=.01
    assert 'remaining_stages' not in m.reuse_pose_intents(seed,cached,different)
