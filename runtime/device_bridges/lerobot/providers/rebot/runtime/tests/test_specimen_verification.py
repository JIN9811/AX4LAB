"""No ROS node, camera device or hardware interface is started by these tests."""
import json
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

from rebot_vr_mock.specimen_verification import (
    VerificationStopped, cad_measurement, classify, surface_measurement,
)
import specimen_observation as observer


def at(x=.50, y=.03, z=.065):
    pose = np.eye(4)
    pose[:3, 3] = [x, y, z]
    return pose


def cad(pose):
    # Off-centre mesh origin, as allowed by FoundationPose.
    transform = pose.copy()
    transform[:3, 3] -= pose[:3, :3] @ [.015, .015, .015]
    return dict(accepted=True, held=True, mesh_bounds_m=[[0]*3, [.03]*3],
                object_world=transform, target_depth_coverage_within_5mm=.9,
                overlapping_depth_residual_mm=[1., 2., 3.])


def test_pick_uses_independent_measured_specimen_displacement():
    target = at()
    for z, outcome in [(.065, 'success'), (.015, 'failure'), (.040, 'failure')]:
        result = classify('pick', cad_measurement(cad(at(z=z))), target, start_z=.015)
        assert result['outcome'] == outcome
    assert classify('pick', cad_measurement(cad(target)), target, start_z=.064)['outcome'] == 'failure'


@pytest.mark.parametrize('change',[dict(held=False), dict(accepted=False), dict(target_depth_coverage_within_5mm=.2),
                                  dict(overlapping_depth_residual_mm=[6.,7.,8.])])
def test_projected_or_low_quality_fit_is_not_an_observation(change):
    with pytest.raises(ValueError):
        cad_measurement({**cad(at()), **change})


def test_partial_segmentation_has_uncertain_center():
    target = at()
    grid = np.linspace(-.014, .014, 12)
    patch = np.array([[x,y,.015] for x in grid for y in grid]) + target[:3, 3]
    observed = surface_measurement(patch, target, [.03]*3)
    assert classify('pick', observed, target, start_z=.015)['outcome'] == 'insufficient'


def test_visible_top_and_sides_can_verify_non_cad_placement():
    target = at(z=.015)
    grid = np.linspace(-.015,.015,28)
    points = np.array([[a,b,.015] for a in grid for b in grid] +
                      [[.015,a,b] for a in grid for b in grid] +
                      [[a,.015,b] for a in grid for b in grid]) + target[:3, 3]
    obs = surface_measurement(points, target, [.03]*3)
    assert classify('place', obs, target, support_z=0, level=True)['outcome'] == 'success'


def test_placement_requires_support_alignment_and_observable_face():
    expected = at(z=.015)
    def place(p, face=None):
        return classify('place',cad_measurement(cad(p)),expected,support_z=0,level=True,face=face)
    assert place(expected)['outcome'] == 'success'
    assert place(at(x=.525,z=.015))['outcome'] == 'failure'
    assert place(at(z=.023))['outcome'] == 'failure'
    tilted=expected.copy();theta=.12;c,s=np.cos(theta),np.sin(theta)
    tilted[:3,:3]=[[c,0,s],[0,1,0],[-s,0,c]]
    assert place(tilted)['outcome'] == 'failure'
    assert place(expected, face=4)['outcome'] == 'insufficient'


def rig(tmp_path,monkeypatch,samples,raw=.8,travel=.05):
    expected=at(); actual=at(z=travel); calls=[]; events=[]
    joints={'left_joint1':.3,'right_joint1':.8}
    n=NS(run_dir=tmp_path/'current',model=None,publish=lambda:None,pick_check=lambda:None,
         state=lambda ready:({'raw':{'right':[0.]*6+[raw]}},joints),
         log=lambda event,**info:events.append((event,info)))
    monkeypatch.setattr(observer,'fk',lambda *args:{'right_tcp':actual})
    def measure(node,cam,path,*args):
        calls.append((cam,path))
        sample=samples[len(calls)-1]
        if isinstance(sample,Exception):
            raise sample
        return sample, {'joints':dict(joints)}
    monkeypatch.setattr(observer,'measure',measure)
    def verify():
        observer.verify(n,'pick','right',expected,[.03]*3,tcp_before=at(z=0.),cad=True,start_z=.015)
    return n, calls, events, verify


def test_retry_only_observation_from_other_stationary_camera(tmp_path,monkeypatch):
    n,calls,events,verify=rig(tmp_path,monkeypatch,[ValueError('occluded'),cad_measurement(cad(at()))])
    verify()
    assert [c for c,p in calls]==['right','left'] and calls[0][1]!=calls[1][1]
    assert [v['action'] for _,v in events]==['reobserve','continue']
    assert n.verification['outcome']=='success' and n.verification['run_id']=='current'


@pytest.mark.parametrize('reason,raw,travel,outcome,captures',[
    ('aligned',0.,.05,'failure',1),('aligned',.8,.01,'insufficient',2),
    ('left behind',.8,.05,'failure',1),('occluded',.8,.05,'insufficient',2),
])
def test_unverified_pick_stops_before_transport(tmp_path,monkeypatch,reason,raw,travel,outcome,captures):
    sample=(ValueError('no target') if reason=='occluded' else
            cad_measurement(cad(at(z=.015 if reason=='left behind' else .065))))
    n,calls,events,verify=rig(tmp_path,monkeypatch,[sample,sample],raw,travel)
    from grasp_pick import PickMixin
    actions=[]
    def run(**kwargs):
        verify();actions.append('carry')
    n._single_pick=run;n.return_scan_home=lambda:actions.append('home')
    with pytest.raises(VerificationStopped):PickMixin.single_pick(n,place=True)
    assert actions==[] and len(calls)==captures
    assert n.verification['outcome']==outcome and n.verification['action']=='stop'


def test_owner_stop_during_observation_never_recaptures(tmp_path,monkeypatch):
    n,calls,events,verify=rig(tmp_path,monkeypatch,[ValueError('capture interrupted')])
    def guard():
        if calls:raise RuntimeError('Canceled')
    n.pick_check=guard
    with pytest.raises(VerificationStopped,match='Canceled'):verify()
    assert len(calls)==1 and n.verification['action']=='stop'


def test_stale_capture_or_other_camera_rejected_before_inference(tmp_path,monkeypatch):
    n=NS(a=NS(status='unused',runtime=tmp_path),subprocess=lambda *a:None)
    monkeypatch.setattr(observer.time,'time',lambda:100.)
    m=dict(side='right',serial='262422272015',feedback_time=99.8,time=99.9,hardware_fault=False)
    for meta in (m,dict(m,feedback_time=100.,time=100.,side='left')):
        (tmp_path/'metadata.json').write_text(json.dumps(meta))
        with pytest.raises(ValueError,match='fresh synchronized'):
            observer.capture_frame(n,'right',tmp_path)
    assert not (tmp_path/'registered-metadata.json').exists()


def test_numbered_placement_observes_after_retreat_and_before_home():
    from held_visual_feedback import HeldVisualFeedback
    events=[]
    class Motion:
        def move(self,stage):events.append(stage['name'])
    class Route(HeldVisualFeedback,Motion):
        def verify_released(self,side):
            events.append('verify '+side)
            raise VerificationStopped('face unobservable')
    with pytest.raises(VerificationStopped):
        for name in ('place_retreat','right_home'):
            Route().move(dict(name=name,side='right'))
    assert events==['place_retreat','verify right']


@pytest.mark.parametrize('height, expected_result',[(.055,'success'),(.005,'failure'),(None,'insufficient')])
def test_saved_rgbd_pipeline_distinguishes_lift_from_table_or_no_specimen(tmp_path,monkeypatch,height,expected_result):
    # Known stationary camera supplies synthetic on-disk images in normal
    # capture format. Exercise table registration, segmentation and both gates.
    xx,yy=np.meshgrid(np.linspace(.36,.64,151),np.linspace(-.11,.17,151))
    footprint=(abs(xx-.50)<=.015)&(abs(yy-.03)<=.015)
    zz=np.zeros_like(xx)
    color=np.full(xx.shape+(3,),70,dtype=np.uint8)
    if height is not None:
        zz[footprint]=height
        color[footprint]=[210,10,10]
    camera=at(x=.5,y=.03,z=.265)
    camera[:3,:3]=np.diag([1.,-1.,-1.])
    xyz=(np.stack((xx,yy,zz),axis=-1)-camera[:3,3])@camera[:3,:3]
    # Nominal extrinsics alone put the table 22 mm too high.
    camera[2,3]+=.022
    joint={'right_joint1':1.,'left_joint1':.2};events=[]
    monkeypatch.setattr(observer,'fk',lambda *_:{'right_tcp':at(z=.10)})
    def capture(args,timeout):
        folder=Path(args[args.index('--output')+1])
        side=args[args.index('--side')+1];folder.mkdir()
        stamp=observer.time.time()
        meta=dict(side=side,serial=observer.CAMERA_SERIALS[side],time=stamp,feedback_time=stamp,
                  hardware_fault=False,joints=joint,world_camera=camera.tolist())
        (folder/'metadata.json').write_text(json.dumps(meta))
        np.savez_compressed(folder/'rgbd.npz',xyz=xyz,color=color,mask=np.ones_like(xx,bool))
    n=NS(a=NS(runtime=tmp_path,status=tmp_path,grasp_backend='graspnet'),run_dir=tmp_path,model=None,
         subprocess=capture,publish=lambda:None,pick_check=lambda:None,
         state=lambda ready:({'raw':{'right':[0.]*6+[1.]}},joint),log=lambda e,**v:events.append(v))
    def run():
        observer.verify(n,'pick','right',at(z=.0525),[.03,.03,.005],tcp_before=at(z=.05),cad=False,start_z=.0025)
    if expected_result=='success':run()
    else:
        with pytest.raises(VerificationStopped):run()
    assert events[-1]['outcome']==expected_result
    assert len(events)==(2 if expected_result=='insufficient' else 1)
    assert json.loads(next(tmp_path.glob('*/registered-metadata.json')).read_text())['table_registration']['height_at_anchor_m']==pytest.approx(.022)


def test_release_uncertainty_does_not_send_arm_home():
    from held_place import HeldPlace
    actions=[]
    def uncertain(*args):
        actions.append('retreated')
        raise VerificationStopped('object obscured')
    n=NS(point_release_pending=False,point_place_context=lambda:{},plan_held_placement=lambda _: {},
         execute_held_placement=uncertain,return_scan_home=lambda:actions.append('home'))
    with pytest.raises(VerificationStopped):HeldPlace.place_held_point(n)
    assert actions==['retreated']


def test_empty_close_records_failure_without_lift():
    from grasp_pick import PickMixin
    n=NS(side='right',run_dir=Path('run'),log=lambda *args,**kw:None)
    with pytest.raises(VerificationStopped):PickMixin.stop_unconfirmed_closure(n,'failure','empty')
    assert (n.verification['stage'],n.verification['outcome'],n.verification['action'])==('close','failure','stop')


@pytest.mark.parametrize('confirmed',[True, False])
def test_combined_pick_place_gates_transport_on_lift_observation(monkeypatch,confirmed):
    import grasp_pick
    from rebot_vr_mock import grasp_geometry
    calls=[];before=at(z=.12);after=at(z=.17);source=at(z=.015)
    monkeypatch.setattr(grasp_pick,'run_single_pick',lambda ops:ops.lift(dict(lift=after)))
    monkeypatch.setattr(grasp_geometry,'fk',lambda model,q:{'right_tcp':after if 'lift' in calls else before})
    def observe(n,stage,side,expected,dimensions,**kw):
        assert stage=='pick' and side=='right' and kw['start_z']==pytest.approx(.015)
        np.testing.assert_allclose(expected,at(z=.065))
        calls.append('observe')
        if not confirmed:raise VerificationStopped('specimen stayed at source')
    monkeypatch.setattr(grasp_pick,'verify',observe)
    n=NS(side='right',a=NS(grasp_backend='graspnet'),model=None,specimen_world=source,held_cad=None,
         state=lambda ready:({},{}),pick_check=lambda:({},{}),
         pick_object=NS(primitives=[NS(dimensions=[.03]*3)]),
         pick_attach_object=lambda:calls.append('attach'),pick_scene=None,
         pick_service=lambda *a:NS(scene=NS(robot_state=None)),pick_live_start=lambda s:s,
         place_motion_plan=lambda *a:None,pick_run_trajectory=lambda _,for_capture: calls.append('lift' if for_capture else 'missing dwell'),
         run_place=lambda p:calls.append('carry'),return_scan_home=lambda:calls.append('home'))
    n.verify_lift=lambda *a:grasp_pick.PickMixin.verify_lift(n,*a)
    n._single_pick=lambda **kw:grasp_pick.PickMixin._single_pick(n,**kw)
    if confirmed:
        grasp_pick.PickMixin.single_pick(n,place=True)
        assert calls==['attach','lift','observe','carry','home']
    else:
        with pytest.raises(VerificationStopped):grasp_pick.PickMixin.single_pick(n,place=True)
        assert calls==['attach','lift','observe']


@pytest.mark.parametrize('placed', [False,True])
def test_verification_registers_actual_pick_or_placement_support(tmp_path,placed):
    from rebot_vr_mock.grasp_search import Region
    selected=Region(x=-.31,y=.03,z=.09,size=.148,circle=True,surface='utm_platen',ceiling=.15)
    x,y,z,name=(.55,-.11,.28,'scale_pan') if placed else (-.31,.03,.09,'utm_platen')
    xx,yy=np.meshgrid(np.linspace(-.055,.055,61)+x,np.linspace(-.055,.055,61)+y)
    world=np.stack([xx,yy,np.full_like(xx,z+.012)],axis=-1)
    w=np.diag([1.,-1.,-1.,1.]);w[:3,3]=[x,y,z+.25]
    xyz=(world-w[:3,3])@w[:3,:3]
    def capture(*args):
        stamp=observer.time.time()
        (tmp_path/'metadata.json').write_text(json.dumps(dict(side='right',serial=observer.CAMERA_SERIALS['right'],
            feedback_time=stamp,time=stamp,world_camera=w.tolist(),hardware_fault=False)))
        np.savez(tmp_path/'rgbd.npz',xyz=xyz,color=np.full(world.shape,90),mask=np.ones(xx.shape,bool))
    node=NS(a=NS(runtime=tmp_path,status='unused'),region=selected,subprocess=capture,
            scale_status=dict(pan_surface_estimated=[.55,-.11,.28]))
    result=observer.capture_frame(node,'right',tmp_path,support_xy=[x,y],support_z=z if placed else None)
    assert result['table_registration']['surface']==name
    assert result['table_registration']['support_z_m']==pytest.approx(z)
    aligned=np.array(result['world_camera'])
    np.testing.assert_allclose((xyz@aligned[:3,:3].T+aligned[:3,3])[...,2],z)
