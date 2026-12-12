import copy,json,threading
from types import SimpleNamespace as NS
import numpy as np
import pytest
from moveit_msgs.msg import PlanningScene
from grasp_pick import PickMixin
from grasp_search import Search
from rebot_vr_mock.foundation_grasp import model_geometry


def model():
    t=np.eye(4);t[:3,3]=[.6,.02,.016]
    return model_geometry(t,[[-.015]*3,[.015]*3])


def probe(tmp_path,backend='yolo_foundationpose',attached=False):
    # Deliberately wrong partial cloud, which must not define a CAD box.
    xyz=np.tile([.6,.02,.029],(48,1));colors=np.zeros((48,3));mask=np.ones(48,bool);sent=[]
    old=PlanningScene()
    if attached:
        from moveit_msgs.msg import AttachedCollisionObject
        old.robot_state.attached_collision_objects=[AttachedCollisionObject(link_name='right_tcp')]
    n=NS(a=NS(grasp_backend=backend,output=tmp_path),side='right',specimen_model=model(),fused=(xyz,colors,mask),
         scene_points=xyz,scene_colors=colors,scene_target=mask,log=lambda *a,**k:None,pick_scene='get',pick_apply='apply')
    n.pick_service=lambda c,r:NS(scene=old) if c=='get' else (sent.append(r.scene) or NS(success=True))
    return n,sent


def test_cad_box_and_placement_use_full_model_instead_of_partial_cloud(tmp_path):
    n,sent=probe(tmp_path)
    PickMixin.pick_world_object(n)
    box=sent[0].world.collision_objects[0]
    np.testing.assert_allclose(box.primitives[0].dimensions,[.032]*3)
    assert box.primitive_poses[0].position.z==pytest.approx(.016)
    points=PickMixin.pick_object_points(n)
    assert len(points)==8 and np.min(points[:,2])==pytest.approx(.001)


def test_table_support_survives_ros_box_quaternion_conversion(tmp_path):
    from scipy.spatial.transform import Rotation
    from rebot_vr_mock.foundation_grasp import table_supported_pose
    # Actual 2026-11-06 accepted pose: raw corners touch the table, but ROS
    # orthogonalizes this float32-derived rotation and put the box 1.8 nm below.
    t=np.array([
        [-.9980685116501947,.019948564518182738,-.05883133249684019,.36252041915092403],
        [.058593020916062416,-.012328427894271328,-.9982058504242987,-.004500628635881802],
        [-.020638039564514807,-.9997248716969528,.011135768371223922,.026121290528293574],
        [0.,0.,0.,1.]])
    bounds=np.array([[0.]*3,[.0256]*3])
    corrected,_=table_supported_pose(t,bounds,tolerance_m=.003)
    n,sent=probe(tmp_path);n.specimen_model=model_geometry(corrected,bounds,table_z=0.)
    PickMixin.pick_world_object(n)
    scene=sent[0];box=scene.world.collision_objects[0]
    p=box.primitive_poses[0];q=p.orientation
    rotation=Rotation.from_quat([q.x,q.y,q.z,q.w]).as_matrix()
    bottom=p.position.z-abs(rotation[2])@(np.array(box.primitives[0].dimensions)/2)
    assert bottom>0., f'Serialized collision box penetrates table by {-bottom} m'
    np.testing.assert_allclose(box.primitives[0].dimensions,[.0256]*3)
    np.testing.assert_array_equal(corrected[:2],t[:2])
    np.testing.assert_array_equal(corrected[:3,:3],t[:3,:3])
    assert 0<corrected[2,3]-t[2,3]<2e-6
    assert 'table_top' not in scene.allowed_collision_matrix.entry_names


def test_missing_pose_never_falls_back_to_observed_box(tmp_path):
    n,sent=probe(tmp_path);n.specimen_model=None
    with pytest.raises(RuntimeError,match='FoundationPose'):PickMixin.pick_world_object(n)
    assert not sent


def test_attached_object_rejected_before_saved_geometry_is_changed(tmp_path):
    n,sent=probe(tmp_path,attached=True);n.pick_object='retained';n.specimen_world='retained'
    with pytest.raises(RuntimeError,match='attached'):PickMixin.pick_world_object(n)
    assert not sent and n.pick_object=='retained' and n.specimen_world=='retained'
    assert not (tmp_path/'visualization-cloud.npz').exists()


@pytest.mark.parametrize('returned_home',[False,True])
def test_backend_keeps_pose_with_selected_view_and_fresh_joints(tmp_path,monkeypatch,returned_home):
    import grasp_search
    monkeypatch.setattr(grasp_search,'MenuHandler',lambda:NS(insert=lambda *a,**k:None,apply=lambda *a:None))
    xyz=np.zeros((48,3));rgb=np.zeros((48,3),np.uint8);mask=np.ones(48,bool)
    g=np.zeros(17);g[0]=.9;g[1]=.03;g[4:13]=np.eye(3).ravel()
    t=np.eye(4);t[:3,3]=[.6,.02,.016]
    candidate=dict(grasp=g.tolist(),target=t.tolist(),pre=t.tolist())
    meta=dict(joints={'right_joint1':.1},world_camera=np.eye(4).tolist())
    first=dict(xyz=xyz,color=rgb,target=mask,world_camera=np.eye(4),meta=meta,source='first',yolo_candidates=[candidate],specimen_model=model())
    last={**first,'meta':{**meta,'joints':{'right_joint1':.4}},'yolo_candidates':[],'specimen_model':None}
    calls=[]
    def forbidden(*a):raise AssertionError('Must not run GraspNet')
    n=NS(a=NS(grasp_backend='yolo_foundationpose'),fused=(xyz,rgb,mask),run_dir=tmp_path,capture_frames=[first,last],
         server=NS(insert=lambda *a:None,applyChanges=lambda:None),subprocess=forbidden,
         pick_world_object=lambda:calls.append(copy.deepcopy(n.specimen_model)))
    if returned_home:n.inference_reference={'right_joint1':0.}
    Search.infer_fused(n)
    assert len(n.candidates)==1 and n.candidates[0][3]=={'right_joint1':0. if returned_home else .4}
    assert n.specimen_model==first['specimen_model'] and calls==[first['specimen_model']]


def test_empty_new_detection_clears_previous_model(tmp_path):
    xyz=np.zeros((48,3));mask=np.zeros(48,bool);rgb=np.zeros((48,3),np.uint8)
    n=NS(a=NS(grasp_backend='yolo_foundationpose'),specimen_model=model(),fused=(xyz,rgb,mask),run_dir=tmp_path,
        capture_frames=[dict(xyz=xyz,color=rgb,target=mask,world_camera=np.eye(4),meta=dict(joints={},world_camera=np.eye(4).tolist()),source='new')])
    Search.infer_fused(n)
    assert n.specimen_model is None and not n.candidates


def test_replay_uses_new_run_output_not_existing_capture_output(tmp_path,monkeypatch):
    import grasp_search
    import rebot_vr_mock.foundation_grasp as fg
    monkeypatch.setattr(grasp_search,'register_capture',lambda xyz,color,mask,meta,region:meta)
    monkeypatch.setattr(fg,'load_result',lambda *a:{'geometry':model(),'object_world':model()['object_world'], 'target_depth_coverage_within_5mm':.9,'overlapping_depth_residual_mm':[1,2,3]})
    folder=tmp_path/'saved';folder.mkdir();(folder/'foundationpose').mkdir()
    np.savez(folder/'rgbd.npz',xyz=np.ones((7,7,3),np.float32),color=np.zeros((7,7,3),np.uint8),mask=np.ones((7,7),bool))
    (folder/'metadata.json').write_text(json.dumps(dict(world_camera=np.eye(4).tolist(),joints={},table_registration={})))
    paths=[]
    def run(argv,timeout):
        output=__import__('pathlib').Path(argv[argv.index('--output')+1])
        if 'foundationpose_infer.py' in argv[1]:
            assert not output.exists();output.mkdir(parents=True);paths.append(output)
        else:output.mkdir(exist_ok=True)
        np.save(output/'target-mask.npy',np.ones((7,7),bool))
        (output/'detection.json').write_text(json.dumps(dict(detected=True)))
        (output/'candidates.json').write_text('[]')
    for i in range(2):
        run_dir=tmp_path/f'run-{i}';run_dir.mkdir()
        a=NS(output=tmp_path,grasp_backend='yolo_foundationpose',yolo_runtime=tmp_path,yolo_upstream=tmp_path,yolo_config=tmp_path/'yolo.json',foundation_runtime=tmp_path,foundation_config=tmp_path/'fp.json')
        n=NS(a=a,region=NS(dump=lambda:{}),run_dir=run_dir,log=lambda *a,**k:None,subprocess=run,capture_frames=[],publish_lock=threading.Lock())
        Search.add_capture(n,folder,0)
    assert len(set(paths))==2 and all(p.parent!=folder for p in paths)
