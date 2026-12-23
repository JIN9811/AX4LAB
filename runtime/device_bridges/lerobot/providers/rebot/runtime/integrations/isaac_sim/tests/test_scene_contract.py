import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scene_contract import group_colliders


def test_transfer_supports_remain_separate_without_dropping_geometry():
    data = {'printer_right': [{'name': 'plate', 'link': 'bed_z'}, {'name': 'wall', 'link': 'base'}],
            'scale': [{'name': 'body'}, {'name': 'pan'}],
            'utm': [{'name': 'Fixed'}, {'name': 'Crosshead'}, {'name': 'BellowsLowerLeft'}]}
    groups = group_colliders(data)
    assert set(groups) == {'ax4lab_printer_right_bed_z', 'ax4lab_printer_right_fixed',
                           'cas_scale_body', 'cas_scale_pan', 'qm100t_fixed',
                           'qm100t_crosshead', 'qm100t_BellowsLowerLeft'}
    assert sorted(map(id, sum(groups.values(), []))) == sorted(map(id, sum(data.values(), [])))


def test_printer_relative_pose_uses_bed_frame_without_moving_collision_mesh():
    import numpy as np
    from scene_contract import localize_colliders
    world=[[0.,-1.,0.,.8],[1.,0.,0.,-.3],[0.,0.,1.,.2],[0.,0.,0.,1.]]
    snapshot={'entities':[{'id':'printer_right','asset':'printer','world_transform':world,'bed_offset_m':.05}]}
    vertices=[[1.,-.3,.25],[.8,-.2,.25],[.8,-.3,.26]]
    data={'printer_right':[{'name':'plate','link':'bed_z','vertices':vertices,'triangles':[[0,1,2]]}]}
    frame,parts=localize_colliders(data,snapshot)['ax4lab_printer_right_bed_z']
    assert np.allclose(frame[:3,3],[.8,-.3,.25])
    assert np.allclose(frame[:3,:3],np.array(world)[:3,:3])
    assert np.allclose(np.array(parts[0]['vertices'])@frame[:3,:3].T+frame[:3,3],vertices)
    assert np.allclose(frame@np.array([0.,-.425,.33,1.]),[1.225,-.3,.58,1.])
    assert data['printer_right'][0]['vertices']==vertices


def test_physics_and_planning_reuse_real_collision_archive_at_pinned_bed_pose(tmp_path):
    import json
    import numpy as np
    from scene_contract import runtime_equipment_colliders,localize_colliders
    vertices=np.array([[0.,0.,0.],[.1,0.,0.],[0.,.1,0.]])
    faces=np.array([[0,1,2]])
    np.savez(tmp_path/'bed.npz',vertices=vertices,faces=faces)
    (tmp_path/'index.json').write_text(json.dumps({'printer':[{'key':'bed','group':'bed_z'}]}))
    pose=np.array([[0.,-1.,0.,.8],[1.,0.,0.,-.3],[0.,0.,1.,.2],[0.,0.,0.,1.]])
    snapshot={'entities':[{'id':'printer_right','asset':'printer','world_transform':pose.tolist(),'bed_offset_m':.05}]}
    untouched=[{'name':'pan','vertices':vertices.tolist(),'triangles':faces.tolist()}]
    data=runtime_equipment_colliders({'scale':untouched,'printer_right':[]},snapshot,tmp_path)
    assert data['scale'] is untouched
    frame,parts=localize_colliders(data,snapshot)['ax4lab_printer_right_bed_z']
    assert np.allclose(parts[0]['vertices'],vertices)
    assert parts[0]['triangles']==faces.tolist()
    assert np.allclose(frame[:3,3],[.8,-.3,.25])
    assert np.allclose(data['printer_right'][0]['vertices'],vertices@pose[:3,:3].T+[.8,-.3,.25])
