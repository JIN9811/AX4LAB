import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from rebot_vr_mock.bimanual_reorient import face_rotation, placed_object, grasp_frames, transfer_relative, virtual_domain, TransferState, finger_positions

@pytest.mark.parametrize('face',range(1,7))
def test_every_selected_up_face_is_up_and_support_is_exact(face):
    r=face_rotation(face,.7);axis=(face-1)//2;sign=1 if face%2 else -1
    np.testing.assert_allclose(r[:,axis]*sign,[0,0,1],atol=1e-12)
    np.testing.assert_allclose(r.T@r,np.eye(3),atol=1e-12);assert np.linalg.det(r)==pytest.approx(1)
    t=placed_object(face,[.45,0,.083],.0256,.7)
    corners=np.array([[x,y,z] for x in [-.0128,.0128] for y in [-.0128,.0128] for z in [-.0128,.0128]])@t[:3,:3].T+t[:3,3]
    assert corners[:,2].min()==pytest.approx(.083)


def test_transfer_preserves_world_pose_for_offset_rotated_grasps():
    donor=np.eye(4);donor[:3,:3]=Rotation.from_euler('xyz',[.3,.5,-.2]).as_matrix();donor[:3,3]=[.4,-.03,.25]
    relative=np.eye(4);relative[:3,3]=[.004,-.002,.001]
    receiver=np.eye(4);receiver[:3,:3]=Rotation.from_euler('zyx',[-.7,.2,.1]).as_matrix();receiver[:3,3]=[.4,.04,.24]
    after=transfer_relative(donor,relative,receiver)
    np.testing.assert_allclose(receiver@after,donor@relative,atol=1e-12)


def test_grasp_frames_have_proper_rotations_and_physical_finger_ratio():
    frames=grasp_frames(.0256)
    assert len(frames)>=24
    for g in frames:
        r=np.array(g['object_tcp'])[:3,:3];np.testing.assert_allclose(r.T@r,np.eye(3),atol=1e-12)
        assert np.linalg.det(r)==pytest.approx(1)
    a,b=finger_positions(.0256)
    assert a/b==pytest.approx(.05/.05)
    assert a+b+.00014646==pytest.approx(.0256)


def test_transfer_never_releases_donor_without_receiver_grasp():
    s=TransferState('right')
    with pytest.raises(ValueError):s.transfer('left',False)
    assert s.holder=='right'
    s.transfer('left',True);assert s.holder=='left'
    with pytest.raises(ValueError):s.transfer('left',True)

@pytest.mark.parametrize('domain',['73','175','0','',None])
def test_virtual_domain_rejects_other_graphs(domain):
    with pytest.raises(RuntimeError):virtual_domain(domain)

def test_virtual_domain_accepts_only_dedicated_graph():
    virtual_domain('176')

@pytest.mark.parametrize('face',[0,7,1.5,'top'])
def test_invalid_face_rejected(face):
    with pytest.raises(ValueError):face_rotation(face)

def test_discontinuous_or_nonfinite_path_cannot_be_replayed():
    from rebot_vr_mock.bimanual_reorient import validate_path
    q={'right_joint1':.3,'left_joint1':-.2}
    validate_path(q,['right_joint1'],[[.3],[.4]],[0.,1.])
    for points,times in [([[0.],[.4]],[0.,1.]),([[.3],[float('nan')]],[0.,1.]),([[.3],[.4]],[0.,0.])]:
        with pytest.raises(ValueError):validate_path(q,['right_joint1'],points,times)

def test_saved_replay_rejects_wrong_model_point_and_broken_stage_continuity():
    import copy
    from rebot_vr_mock.bimanual_reorient import validate_replay
    d={'success':True,'simulation':True,'physical_execution':False,'domain':176,'face':5,'model':{'sha256':'abc'},'point_m':[.45,0,0],
       'stages':[{'kind':'motion','name':'m','start':{'j':0.},'holder':None,'joint_names':['j'],'positions':[[0.],[.1]],'times':[0.,1.]},
                 {'kind':'motion','name':'n','start':{'j':.1},'holder':None,'joint_names':['j'],'positions':[[.1],[.2]],'times':[0.,1.]}]}
    validate_replay(d,{'sha256':'abc'},[.45,0,0])
    with pytest.raises(ValueError):validate_replay(d,{'sha256':'other'},[.45,0,0])
    with pytest.raises(ValueError):validate_replay(d,{'sha256':'abc'},[.46,0,0])
    bad=copy.deepcopy(d);bad['stages'][1]['start']['j']=.15
    with pytest.raises(ValueError):validate_replay(bad,{'sha256':'abc'},[.45,0,0])
    bad=copy.deepcopy(d);bad['physical_execution']=True
    with pytest.raises(ValueError):validate_replay(bad,{'sha256':'abc'},[.45,0,0])


@pytest.mark.parametrize('field,value',[('edge_m',.0512),('scale_to_m',.0512),('bounds_source',[[0,0,0],[2,2,2]])])
def test_metric_model_change_invalidates_replay(field,value):
    import copy
    from rebot_vr_mock.bimanual_reorient import validate_replay
    cfg={'sha256':'same-stl','edge_m':.0256,'scale_to_m':.0256,'bounds_source':[[0,0,0],[1,1,1]]}
    d={'success':True,'simulation':True,'physical_execution':False,'domain':176,'face':5,'model':copy.deepcopy(cfg),'point_m':[.45,0,0],
       'stages':[{'kind':'motion','name':'m','start':{'j':0.},'holder':None,'joint_names':['j'],'positions':[[0.],[.1]],'times':[0.,1.]}]}
    validate_replay(d,cfg,[.45,0,0])
    d['model'][field]=value
    with pytest.raises(ValueError):validate_replay(d,cfg,[.45,0,0])
