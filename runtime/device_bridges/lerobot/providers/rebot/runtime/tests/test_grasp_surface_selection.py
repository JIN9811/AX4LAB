"""Surface controls and planning freshness, with no camera or motor owner."""
import json
import sys
import threading
from types import SimpleNamespace as NS

import numpy as np
import pytest

import grasp_search
import grasp_search_cli
from rebot_vr_mock.grasp_search import Region


class Worker(grasp_search.Search):
    def __init__(self):
        self.region = Region(.31, 0., .17, .2)
        self.busy = self.recovery_required = False
        self.lock = threading.RLock()
        self.publish_lock = threading.Lock()
        self.gate = grasp_search.PreviewGate()
        self.candidates = ['old detection']
        self.attached_visual = None
        self.reports = [1]
        self.preview_paths = [1]
        self.draws = 0
        self.init_surface_selection()

    def draw_region(self):
        self.draws += 1

    def clear_candidates(self):
        self.candidates.clear()
        self.mtc_run_id = None

    def publish(self):
        pass


@pytest.fixture
def worker(monkeypatch):
    transform = np.eye(4)
    transform[:3, :3] = [[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]]
    transform[:3, 3] = [.8, -.25, .27]
    support = NS(pose=transform, size=(.21,.25), circle=False, revision=7, ceiling=.12)
    surfaces = {'printer_right':support}
    n = Worker()
    monkeypatch.setattr(n, 'available_surfaces', lambda: surfaces)
    return n, surfaces


def test_selection_uses_world_support_and_restores_manual_region(worker):
    n,surfaces = worker
    manual = n.region
    n.set_search_surface('printer_right')
    assert (n.region.x, n.region.y, n.region.z) == (.8, -.25, .27)
    assert n.region.yaw == pytest.approx(np.pi/2)
    assert n.region.dimensions == pytest.approx((.21,.25))
    assert n.region.surface == 'printer_right' and n.surface_revision == 7
    assert not n.candidates and not n.reports and not n.preview_paths
    n.set_search_surface('manual')
    assert n.region == manual


def test_idle_refresh_invalidates_preview_for_height_or_layout_change(worker):
    n,surfaces = worker
    n.set_search_surface('printer_right')
    for change in ('height','revision'):
        n.candidates.append('old grasp')
        n.gate.approve(n.region, {'right_joint1':1.}, [0], 10.)
        if change == 'height':
            surfaces['printer_right'].pose[2,3] += .03
        else:
            surfaces['printer_right'].revision += 1
        n.refresh_search_surface()
        assert n.region.z == pytest.approx(.30)
        assert n.surface_revision == surfaces['printer_right'].revision
        assert n.gate.approval is None and not n.candidates


def test_lost_surface_blocks_plans_and_can_be_reselected(worker):
    n,surfaces = worker
    n.set_search_surface('printer_right')
    support = surfaces.pop('printer_right')
    n.refresh_search_surface()
    assert n.surface_error
    with pytest.raises(RuntimeError,match='unavailable'):
        n.require_current_surface()
    surfaces['printer_right'] = support
    n.refresh_search_surface()
    assert not n.surface_error
    n.require_current_surface()


def test_move_during_work_expires_reference_even_if_bed_returns(worker):
    n,surfaces = worker
    n.set_search_surface('printer_right')
    n.busy = n.guard_surface = True
    surfaces['printer_right'].pose[2,3] += .04
    n.refresh_search_surface()
    assert n.region.z == pytest.approx(.27)
    surfaces['printer_right'].pose[2,3] -= .04
    with pytest.raises(RuntimeError,match='changed'):
        n.require_current_surface()
    with pytest.raises(RuntimeError,match='busy'):
        n.set_search_surface('manual')
    n.busy = n.guard_surface = False
    n.refresh_search_surface()
    n.require_current_surface()


def test_rviz_region_has_support_outline_height_and_no_named_drag(worker):
    n,surfaces = worker
    surfaces['scale_pan'] = NS(**{**vars(surfaces['printer_right']), 'size':(.13,.13), 'circle':True})
    n.set_search_surface('scale_pan')
    markers = []
    n.server = NS(insert=lambda m,**kw:markers.append(m),applyChanges=lambda:None)
    n.menu = NS(apply=lambda *a:None)
    grasp_search.Search.draw_region(n)
    marker, = markers
    control, = marker.controls
    shape, = control.markers
    assert shape.type == shape.CYLINDER
    assert (shape.scale.x,shape.scale.y) == pytest.approx((.13,.13))
    assert marker.pose.position.z == pytest.approx(.273)


@pytest.mark.parametrize(('args','operation'), [(['surface','utm_platen'],'surfaces/utm_platen'),
                                                (['surface','manual'],'surfaces/manual'),
                                                (['surfaces'],'surfaces/list')])
def test_cli_and_rviz_share_the_surface_service(monkeypatch,args,operation):
    calls=[]
    monkeypatch.setattr(sys,'argv',['rebot-grasp',*args])
    monkeypatch.setattr(grasp_search_cli.subprocess,'run',lambda command,**kw: calls.append(command) or NS(returncode=0))
    with pytest.raises(SystemExit) as done:
        grasp_search_cli.main()
    assert done.value.code == 0 and calls[0][-2:] == ['_grasp-service',operation]


def test_services_apply_same_named_selection_and_list_only_available(worker):
    from std_srvs.srv import Trigger
    n,surfaces=worker
    registered={}
    n.search_services=[]
    n.create_service=lambda kind,path,callback,**kwargs:registered.setdefault(path,callback)
    n.register_surface_services(None)
    def call(name):
        return registered['/grasp_search/surfaces/'+name](Trigger.Request(),Trigger.Response())
    assert call('printer_right').success and n.region.surface=='printer_right'
    assert json.loads(call('list').message)==dict(selected='printer_right',available=['printer_right','manual'])
    assert not call('utm_platen').success and n.region.surface=='printer_right'
    n.busy=True
    assert not call('manual').success and n.region.surface=='printer_right'


def test_real_utm_clearance_is_independent_of_detector_height_limit(worker):
    n,surfaces=worker
    support=NS(**{**vars(surfaces['printer_right']), 'circle':True,'size':(.148,.148),'clearance_m':.30})
    surfaces['utm_platen']=support
    n.set_search_surface('utm_platen')
    assert n.region.ceiling==.30
    assert not n.region.contains([n.region.x,n.region.y,n.region.z+.13])
    support.clearance_m=.29
    with pytest.raises(RuntimeError,match='changed'):
        n.require_current_surface()


def test_stale_support_cannot_dispatch_observation_motion(worker,monkeypatch):
    n,surfaces=worker
    n.set_search_surface('printer_right')
    n.busy=n.guard_surface=True
    surfaces['printer_right'].revision=9
    monkeypatch.setattr(grasp_search.scan_motion,'execute',lambda *args:pytest.fail('unexpected motion'))
    with pytest.raises(RuntimeError,match='changed'):
        n.execute(np.eye(4),{})


def test_graspnet_rejects_off_support_grasp_and_keeps_clear_approach(tmp_path,monkeypatch):
    from rebot_vr_mock.grasp_search import Region
    region=Region(.8,.3,0.,.13,surface='scale_pan',circle=True,z=.2)
    xyz=np.full((48,3),[.8,.3,.23])
    rgb=np.zeros((48,3),np.uint8)
    mask=np.ones(48,bool)
    meta=dict(joints={},world_camera=np.eye(4).tolist(),table_registration={'method':'surface_plane_rigid_v1'})
    grasps=np.zeros((2,17))
    grasps[:,0]=.9;grasps[:,1]=.025;grasps[:,3]=.010;grasps[:,4:13]=np.eye(3).flatten()
    grasps[:,13:16]=[[.8,.3,.23],[.845,.34,.23]]
    monkeypatch.setattr(grasp_search,'MenuHandler',lambda:NS(insert=lambda *a,**kw:None,apply=lambda *a:None))
    node=NS(a=NS(runtime=tmp_path),region=region,run_dir=tmp_path,fused=(xyz,rgb,mask),
            capture_frames=[dict(meta=meta,source='saved',world_camera=np.eye(4),xyz=xyz,color=rgb,target=mask)],
            subprocess=lambda *a:np.save(tmp_path/'fused/grasps.npy',grasps),
            server=NS(insert=lambda *a:None,applyChanges=lambda:None))
    grasp_search.Search.infer_fused(node)
    assert len(node.candidates)==1
    assert node.candidates[0][1][:3,3]==pytest.approx([.81,.30,.23])
    assert json.loads((tmp_path/'fused/metadata.json').read_text())['registration']=='surface_plane_rigid_v1'


def test_restart_resolves_saved_surface_again_and_remembers_manual_roi(worker,tmp_path):
    n,surfaces=worker
    n.a=NS(output=tmp_path,use_saved_surface=True)
    manual=n.region
    n.set_search_surface('printer_right')
    surfaces['printer_right'].pose[2,3]+=.12
    fresh=Worker()
    fresh.a=NS(output=tmp_path,use_saved_surface=True)
    fresh.available_surfaces=lambda:surfaces
    fresh.init_surface_selection()
    assert fresh.region.surface=='printer_right' and fresh.region.z==pytest.approx(.39)
    fresh.set_search_surface('manual')
    assert fresh.region==manual


def test_explicit_region_file_wins_over_session_choice(worker,tmp_path):
    n,surfaces=worker
    n.a=NS(output=tmp_path,use_saved_surface=True)
    n.set_search_surface('printer_right')
    fresh=Worker()
    override=Region(.28,.07,.08,.17)
    fresh.region=override
    fresh.a=NS(output=tmp_path,use_saved_surface=False)
    fresh.available_surfaces=lambda:surfaces
    fresh.init_surface_selection()
    assert fresh.region==override


@pytest.mark.parametrize('operation', ['pick_plan', 'mtc_capture'])
def test_named_pick_requires_matching_scene_before_wrist_capture(worker, tmp_path, operation):
    from moveit_msgs.msg import PlanningScene
    from unittest.mock import Mock

    n, _ = worker
    n.set_search_surface('printer_right')
    n.a = NS(output=tmp_path, grasp_backend='graspnet')
    n.side = 'right'
    n.guard_surface = True
    n.moving = False
    n.stop_event = threading.Event()
    n.pick_scene = object()
    n.pick_service = lambda client, request: NS(scene=PlanningScene())
    n.log = Mock()
    n.get_logger = Mock()
    n.capture = Mock()
    n.execute = Mock()
    n.pick_gripper = Mock()

    n.run(operation)

    assert n.phase == 'FAILED'
    assert 'printer_right' in n.detail and 'missing printer enclosure' in n.detail
    n.capture.assert_not_called()
    n.execute.assert_not_called()
    n.pick_gripper.assert_not_called()


def test_printer_target_display_uses_the_same_registered_camera_as_planning(tmp_path):
    camera = np.eye(4); camera[:3, 3] = [.02, -.03, .004]
    raw = np.array([[[.1, .2, .3]]])
    mask = np.ones((1, 1), dtype=bool)
    np.savez(tmp_path/'rgbd.npz', xyz=raw, mask=mask, color=np.full((1, 1, 3), 100, dtype=np.uint8))
    (tmp_path/'metadata.json').write_text(json.dumps(dict(world_camera=np.eye(4).tolist(), frame='wrist', time=1.)))
    node = NS(a=NS(output=tmp_path), publish_lock=threading.Lock(), log=lambda *a, **kw:None,
              publish=lambda:None)
    grasp_search.Search.publish_capture(node, tmp_path, target_mask=mask, world_camera=camera)
    np.testing.assert_allclose(node.scene_points, [[.12, .17, .304]])
    assert node.scene_target == [True]
