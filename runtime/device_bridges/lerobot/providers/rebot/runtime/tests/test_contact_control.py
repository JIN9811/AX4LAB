"""No ROS graph, images or devices needed for contact control and task roundtrips."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
import time
import numpy as np
import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'console'),str(ROOT/'src/rebot_vr_mock')]
from force_control import ContactLoop,contact_rates,force_projection
from rebot_tasks.contact import DEFAULTS,PROBE,STROKE,validate_contact
from rebot_tasks.contact_examples import bed_clear,parallel_pick
from rebot_tasks.model import to_xml,from_xml
from rebot_tasks.store import TaskStore
from rebot_tasks.mtc_spec import decode_spec
from xml.etree import ElementTree as ET


def test_pressure_limit_is_distinct_from_checked_travel_and_search_depth():
    from rebot_tasks.contact_examples import unit_cell_clear
    p = unit_cell_clear('right',-4.)['root']['params']
    p.update(press_mm=10.,target_n=10.,limit_n=11.,contact_n=1.)
    assert validate_contact(STROKE,p)['press_mm']==10.
    with pytest.raises(ValueError):
        validate_contact(STROKE,dict(p,press_mm=10.01))
    seed=loop()
    jac=np.zeros_like(seed.q)
    jac[:,:,2]=500.
    level=dict(bias_mm=0.,delta=np.zeros_like(seed.q),grid_travel_mm=24.)
    c=ContactLoop(p,seed.q,seed.project,jac,np.zeros_like(jac),level)
    q=c.command()
    for i in range(1600):
        t=1000.+i*.01
        measured=q.copy()
        measured[2]-=max(7.4,c.depth-11.)/500.
        q=c.update(sample(t,measured,1.4 if c.depth>=18.2 else 0.),t)
        assert c.depth <= (20. if c.contact_mm is None else 24.)
        if c.phase in ('done','failed'):
            break
    assert c.phase=='done' and c.command_limit==24. and c.swept==50.
    assert c.pull_start_mm==24. and c.pull_start_n==pytest.approx(1.4)
    assert c.status()['press_mm']==10. and c.status()['grid_travel_mm']==24.
    with pytest.raises(ValueError,match='checked contact travel'):
        ContactLoop(p,seed.q,seed.project,jac,np.zeros_like(jac),dict(level,grid_travel_mm=19.))


@pytest.mark.parametrize('side', ['left','right'])
def test_press_during_pull_moves_together_until_edge(side):
    from rebot_tasks.contact_examples import unit_cell_clear
    p = unit_cell_clear(side,-4.)['root']['params']
    p.update(press_mm=10.,press_during_pull=True,target_n=10.,limit_n=11.,contact_n=1.)
    seed=loop()
    jac=np.zeros_like(seed.q)
    jac[:,:,2]=500.
    c=ContactLoop(p,seed.q,seed.project,jac)
    q=c.command()
    rows=[]
    for i in range(1600):
        t=1000.+i*.01
        measured=q.copy()
        measured[2]-=max(7.4,c.depth-11.)/500.
        q=c.update(sample(t,measured,1.4 if c.depth>=18.2 else 0.),t)
        if c.phase=='stroke':
            rows.append((c.offset,c.depth))
        if c.phase in ('done','failed'):
            break
    assert c.phase=='done' and c.swept==50.
    assert rows[0]==(0.,c.contact_mm) and rows[1][0]>0 and rows[1][1]>c.contact_mm
    assert c.pull_start_mm==rows[1][1]
    assert all(abs(z-c.contact_mm-x*c.press_mm/c.bed_run)<1.e-6
               for x,z in rows if x<c.bed_run)
    assert np.ptp([z for x,z in rows if x>=c.bed_run])<1.e-6


@pytest.mark.parametrize('side', ['left','right'])
@pytest.mark.parametrize('touch_at', [10.6,12.6])
def test_pull_measures_press_from_first_contact_even_beyond_search_endpoint(side,touch_at):
    from rebot_tasks.contact_examples import unit_cell_clear
    p = unit_cell_clear(side,-4.)['root']['params']
    p.update(press_mm=10.,press_during_pull=True,target_n=10.,limit_n=11.,contact_n=1.)
    seed=loop()
    jac=np.zeros_like(seed.q)
    jac[:,:,2]=500.
    c=ContactLoop(p,seed.q,seed.project,jac)
    q=c.command()
    for i in range(1600):
        t=1000.+i*.01
        measured=q.copy()
        measured[2]-=5./500.
        q=c.update(sample(t,measured,1.4 if c.depth-5.>=touch_at else 0.),t)
        if c.phase in ('done','failed'):
            break
    assert c.phase=='done' and c.swept==50.
    assert c.touch_depth==pytest.approx(touch_at,abs=.05)
    assert c.press_endpoint==pytest.approx(c.touch_depth+10.)
    assert c.command_limit==pytest.approx(c.contact_mm+10.)
    assert c.command_limit-c.press_endpoint==pytest.approx(5.)
    assert 9.8 < c.status()['max_press_measured_mm'] <= 10.
    assert 9.8 < c.status()['max_press_command_mm'] <= 10.


@pytest.mark.parametrize('side', ['right','left'])
def test_wrist_follows_roll_during_seating_then_ramps_load_to_bed_edge(side):
    from rebot_tasks.contact_examples import unit_cell_clear
    p=unit_cell_clear(side,-4.)['root']['params']
    p.update(press_mm=10.,float_wrist=True,target_n=10.,end_target_n=15.,limit_n=16.,contact_n=1.)
    grid=np.zeros((6,4,6))
    delta=grid.copy()
    delta[:,1:3,5]=-.016
    jac=grid.copy()
    jac[:,:,2]=500.
    jaw=grid.copy()
    jaw[:,:,5]=-12.
    proj=grid.copy()
    proj[:,:,0]=2.
    level=dict(bias_mm=0.,delta=delta,grid_travel_mm=30.,checked_depths_mm=[30.,30.,30.,24.,24.,30.])
    c=ContactLoop(p,grid,proj,jac,jaw,level)
    assert c.checked_depth(0)==30. and c.checked_depth(30.)==24.
    q=c.command()
    observed=[]
    for i in range(1700):
        t=1000.+i*.01
        measured=q.copy()
        measured[2]-=max(5.,c.depth-11.)/500.
        measured[5]=.004
        position=c.offset
        q=c.update(sample(t,measured,1.4 if c.depth>=15.8 else 0.),t)
        if c.touch_depth is None:
            assert not c.floating
        if c.phase=='stroke':
            observed.append((position, c.target_n, q[5], c.floating))
            assert c.depth<=c.checked_depth(c.offset)+1.e-6
        if c.phase in ('done','failed'):
            break
    assert c.phase=='done'
    assert any(floating and roll==pytest.approx(.004) for x,_,roll,floating in observed if not x)
    assert c.pull_start_mm==pytest.approx(c.contact_mm+10.)
    assert all(n==pytest.approx(10.+5.*min(1.,x/c.bed_run)) for x,n,*_ in observed)
    assert not c.floating and q[5]==0.


def test_projection():
    jac=np.c_[np.eye(3)*.25,np.zeros((3,3))]
    assert force_projection(jac,[0,0,-1]) @ (jac.T @ [1,-1,-2]) == pytest.approx(2)
    with pytest.raises(ValueError):
        force_projection(np.zeros((3,6)),[0,0,-1])


@pytest.mark.parametrize('side', ['left', 'right'])
def test_unit_cell_uses_fixed_body_not_jaws(tmp_path, side):
    from contact_geometry import body_edge, contact_frame, housing_clear, raised_bed_features
    from rebot_tasks.contact_examples import unit_cell_clear
    from rebot_vr_mock.model import build_model
    model = ET.fromstring(build_model(ROOT/'src/rebot_vr_mock/vendor')[0])
    task = unit_cell_clear(side,-4.)
    p = task['root']['params']
    assert from_xml(to_xml(task))['root']['params'] == p
    pose, tip, down, out = contact_frame(model, {}, p, (np.eye(4),.082))
    edge = body_edge() @ pose[:3,:3].T + pose[:3,3]
    assert np.ptp(edge[:,2]) < 1.e-8
    assert np.ptp(edge[:,0]) == pytest.approx(.025,abs=1e-6)
    assert edge[0,2] == pytest.approx(.089)
    assert pose[2,0] > 0 and down @ out == pytest.approx(0)
    assert housing_clear(pose,edge,*raised_bed_features())
    pose[1,3] += .020
    assert not housing_clear(pose,edge,*raised_bed_features())


@pytest.mark.parametrize('sign', [-1,1])
def test_level_about_fixed_edge_before_contact(sign):
    from rebot_tasks.contact_examples import unit_cell_clear
    p = unit_cell_clear('right',-4.)['root']['params']
    seed = loop()
    row = np.zeros_like(seed.q)
    row[:,:,4] = 12.5
    grid = np.zeros((2,3,6))
    delta = np.zeros_like(grid)
    delta[:,1,4] = .017
    c = ContactLoop(p,grid,np.zeros_like(grid),np.zeros_like(grid),np.repeat(row[:,:1],3,axis=1),
                    dict(bias_mm=0.,delta=delta))
    q = grid[0,0].copy()
    for i in range(2000):
        t = 1000+i*.01
        measured = q.copy()
        measured[4] += sign*.008
        q = c.update(sample(t,measured,0.),t)
        assert abs(q[4]) <= .017001
        if c.phase == 'seek' and 9.9<c.depth<10.1:
            assert abs(c.jaw_gap) < .05
        if c.phase == 'done':
            break
    assert c.skipped and np.allclose(q,grid[0,0])


@pytest.mark.parametrize('side', ['left','right'])
@pytest.mark.parametrize('obstructed', [False,True])
def test_body_search_waits_for_measured_ten_mm_descent(side,obstructed):
    from rebot_tasks.contact_examples import unit_cell_clear
    p = unit_cell_clear(side,-4.)['root']['params']
    seed = loop()
    jac = np.zeros_like(seed.q)
    jac[:,:,2] = 500.
    c = ContactLoop(p,seed.q,seed.project,jac)
    q = c.command()
    for i in range(1600):
        t = 1000 + i*.01
        measured = q.copy()
        measured[2] -= .032 if obstructed else .002
        q = c.update(sample(t,measured,2.1 if c.depth >= 12. else 0.),t)
        if c.phase == 'seek':
            assert c.actual_depth >= 10.
        if c.phase in ('failed','done'):
            break
    assert c.search_start == 10.
    if obstructed:
        assert c.phase == 'failed' and np.allclose(q,seed.q[0,0])
        assert c.reason == 'Resistance above contact start' and c.swept == 0.
    else:
        assert c.phase == 'done' and np.allclose(q,seed.q[-1,0])
        assert c.touch_depth >= 10. and c.swept == 50.


@pytest.mark.parametrize('case', ['position','contact','lag','limit'])
def test_body_probe_stays_vertical_and_retracts(case):
    p=dict(DEFAULTS[PROBE],frame='printer_right',contact_surface='body_edge',
           travel_mm=10.,z_offset_mm=1.,tracking_mm=7.,contact_n=5.)
    seed = loop()
    jac = np.zeros_like(seed.q[:1])
    jac[:,:,2] = 500.
    c = ContactLoop(validate_contact(PROBE,p),seed.q[:1],seed.project[:1],jac)
    for i in range(2000):
        t = 1000 + i*.01
        measured = c.command()
        measured[2] -= .02 if case=='lag' else .002
        effort = {'contact':5.2,'limit':6.1}.get(case,0.) if c.depth>6 else 0.
        q = c.update(sample(t,measured,effort),t)
        assert c.offset == 0. and c.phase != 'stroke'
        if c.phase in ('failed','done'):
            break
    assert np.allclose(q,seed.q[0,0])
    if case == 'position':
        assert c.phase == 'done' and c.max_measured == pytest.approx(10.,abs=.021)
    elif case == 'contact':
        assert c.phase == 'done' and 4.<c.touch_depth<6.
    elif case == 'limit':
        assert c.reason == 'Contact force limit'
    else:
        assert c.reason == 'Position probe exhausted tracking compensation'


def loop(kind=STROKE):
    grid=np.zeros((2,2,6))
    grid[1,:,0]=.02
    grid[:,1,1]=.01
    proj=np.zeros_like(grid)
    proj[:,:,0]=2.
    return ContactLoop(DEFAULTS[kind],grid,proj)


def sample(t,q,n):
    return dict(stamp=t,torque_nm=[1.3+n*.5]+[0]*5,gravity_nm=[1.]+[0]*5,
                speed_rad_s=[0.]*6,position_rad=q)


@pytest.mark.parametrize('kind,mode,expected',[
    (PROBE,'contact','done'),(STROKE,'contact','done'),(STROKE,'absent','failed'),
    (STROKE,'excess','failed'),(STROKE,'lost','failed')])
def test_loop(kind,mode,expected):
    controller=loop(kind)
    q=np.zeros(6)
    largest=0.
    for i in range(900):
        t=1000.+i*.02
        n=max(0.,(controller.depth-2)*10)
        if mode=='absent' or (mode=='lost' and controller.offset>2):
            n=0.
        if mode=='excess' and controller.depth>1:
            n=9.
        q=controller.update(sample(t,q,n),t)
        largest=max(largest,controller.offset)
        if controller.phase in ('done','failed'):
            break
    assert controller.phase==expected
    assert np.allclose(q,0.)
    if expected=='done':
        assert 2<=controller.contact_mm<=2.4
        assert largest==DEFAULTS[kind].get('stroke_mm',0.)
    else:
        assert controller.reason and largest<10.


@pytest.mark.parametrize('surface',['absent','edge','overload'])
def test_finish_sweep_preserves_height_and_force_limit(surface):
    seed = loop()
    # Retain the original 20 mm program as a compatibility case.
    params = dict(DEFAULTS[STROKE], stroke_mm=20., travel_mm=4., finish_sweep=True)
    c = ContactLoop(params,seed.q,seed.project)
    q = seed.q[0,0]
    at_edge = None
    for i in range(1000):
        now = 1000+i*.02
        n = max(0.,(c.depth-2)*10)
        if surface=='absent' or c.offset>=10:
            n = 9. if surface=='overload' else 0.
            if c.offset>=10 and at_edge is None:
                at_edge = c.depth
        q = c.update(sample(now,q,n),now)
        if at_edge is not None:
            assert c.depth <= at_edge
        if c.phase in ('done','failed'):
            break
    assert np.allclose(q,0.)
    if surface=='overload':
        assert c.phase=='failed' and c.reason=='Contact force limit' and c.swept<20
    else:
        assert c.phase=='done' and c.status()['swept_mm']==20
        assert (c.contact_mm is None)==(surface=='absent')


def test_tare_uses_encoder_stability_and_window_velocity():
    c = loop()
    for i in range(24):
        now = 1000+i*.02
        s = sample(now,[.0003*i if i<16 else .0045]*6,0.)
        s['speed_rad_s'][3] = .08*(-1)**i
        c.update(s,now)
        if i<16:
            assert c.phase=='tare'
    assert c.phase=='seek'


def test_duplicate_and_stale():
    c=loop()
    for i in range(10):
        t=100+i*.02
        c.update(sample(t,[0]*6,0),t)
    depth=c.depth
    c.update(sample(t,[0]*6,0),t+.01)
    assert c.depth==depth
    with pytest.raises(ValueError,match='Stale'):
        c.update(sample(t,[0]*6,0),t+.2)


@pytest.mark.parametrize('side',['left','right'])
def test_saved_contact_and_linked_pickup(tmp_path,side):
    store=TaskStore(tmp_path)
    task=bed_clear(side)
    store.save(task['id'],task,None)
    assert from_xml(to_xml(task))['root']['params']==task['root']['params']
    source=json.loads((ROOT/f'console/examples/printer-scale-utm-{side}.json').read_text())
    combined=parallel_pick(source,side)
    compiled,calls=store.resolve(combined)
    assert len(calls)==1
    assert 'during_grasp' not in source['root']['children'][1]['params']['mtc']
    xml=ET.fromstring(to_xml(compiled,execution_revision=1))
    wire=xml.find('.//MtcTransfer').get('mtc_spec')
    job=decode_spec(wire,physical=True)['during_grasp']
    assert job['params']==task['root']['params'] and job['revision']==1
    assert job['params']['width_mm'] == 30.
    assert job['params']['direct_retreat'] is True
    p = job['params']
    assert p['frame'] == 'printer_'+side and p['level_sweep']
    assert p['touchdown_mm_s'] == 2. and p['travel_mm'] + p['tracking_mm'] == 20.
    assert p['contact_n'] == p['target_n'] == 2.
    assert p['limit_n'] == 6.
    assert p['velocity']==.7 and not {'seek_mm_s','speed_mm_s'}.intersection(p)
    assert p['x_mm'] - 122.63 == pytest.approx(-5.)  # local X relative to the taught point
    assert (p['y_mm'],p['direction_deg']) == (26.91,-90.)
    assert p['y_mm'] - p['stroke_mm'] == pytest.approx(-23.09)
    assert p['bed_correction_mm'] == -6.9 and p['z_offset_mm'] == -2.
    assert p['travel_mm'] == 13.
    assert p['travel_mm']+p['bed_correction_mm']+p['z_offset_mm'] == pytest.approx(4.1)
    assert store.list()[0]['contact']['arm']==side


@pytest.mark.parametrize('kind',[PROBE,STROKE])
def test_contact_speed_modes(kind):
    legacy=DEFAULTS[kind]
    grid=loop().q if kind==STROKE else loop().q[:1]
    assert contact_rates(legacy,grid)==legacy
    p={k:v for k,v in legacy.items() if k not in ('seek_mm_s','speed_mm_s')}
    p['velocity']=.7
    assert validate_contact(kind,p)==p
    rates=contact_rates(p,grid)
    assert 'velocity' not in rates and rates['seek_mm_s']==pytest.approx(7)
    if kind==STROKE:
        assert rates['speed_mm_s']==pytest.approx(35)
    for change in ({'velocity':0},{'velocity':1.01},{'seek_mm_s':2.},{'velocity':True}):
        with pytest.raises(ValueError):
            validate_contact(kind,dict(p,**change))


def test_joint_limited_contact_applies_scale_only_once():
    p=bed_clear('right')['root']['params']
    p.pop('tracking_mm')
    p.update(travel_mm=1.,stroke_mm=1.)
    grid=np.zeros((2,2,6))
    grid[:,1,0]+=.04
    grid[1,:,0]+=.06
    rates=contact_rates(p,grid)
    assert rates['speed_mm_s']*(.04+.06)==pytest.approx(.7*2.5)
    assert rates['seek_mm_s']==pytest.approx(rates['speed_mm_s']/5.)
    assert p['velocity']==.7 and 'speed_mm_s' not in p


@pytest.mark.parametrize('case',['sag','contact','overload'])
@pytest.mark.parametrize('direct',[True,False])
def test_level_sweep_limits_depth_and_releases_at_edge(case,direct):
    p=bed_clear('left')['root']['params']
    p.pop('touchdown_mm_s')  # pre-touchdown programs allow an unloaded sweep
    p.pop('tracking_mm')
    p.update(y_mm=16.91, stroke_mm=40., travel_mm=12., z_offset_mm=-1.)
    if not direct:
        p.pop('direct_retreat')
    grid=np.zeros((2,2,6))
    grid[:,1,1] = .024
    grid[1,:,2] = .03
    jac=np.zeros_like(grid)
    jac[:,:,1] = 500.
    c=ContactLoop(p,grid,loop().project,jac)
    q=grid[0,0].copy()
    edge=None
    for i in range(2000):
        ts=1000+i*.02
        measured=q.copy()
        measured[1]+=min(9.,c.offset*.3)/500.
        force=0.
        if case=='contact' and (c.depth>=10. or c.contact_mm is not None):
            force=2. if c.offset<26 else 0.
        if case=='overload' and c.offset>3:
            force=8.
        if c.offset>=26 and edge is None:
            edge=c.depth
        q=c.update(sample(ts,measured,force),ts)
        assert 0<=c.depth<=12.
        if c.phase=='stroke':
            assert c.actual_depth <= c.level+.1
            if edge is not None:
                assert c.depth<=edge
        if c.phase in ('failed','done'):
            break
    assert np.allclose(q,grid[-1 if direct and case!='overload' else 0,0])
    if case=='overload':
        assert c.reason=='Contact force limit' and c.phase=='failed'
    else:
        assert c.phase=='done' and c.swept==40.
        assert (c.contact_mm is None)==(case=='sag')
        assert edge < 5.


@pytest.mark.parametrize('side', ['left','right'])
@pytest.mark.parametrize('loaded', [True, False])
def test_press_budget_begins_at_contact_not_at_hover(side,loaded):
    from rebot_tasks.contact_examples import unit_cell_clear
    p = unit_cell_clear(side,-4.)['root']['params']
    p.update(press_mm=3.,target_n=10.,limit_n=11.,contact_n=1.)
    seed = loop()
    jac = np.zeros_like(seed.q)
    jac[:,:,2] = 500.
    c = ContactLoop(p,seed.q,seed.project,jac)
    q = c.command()
    deepest = 0.
    for i in range(1600):
        t = 1000. + .01*i
        measured = q.copy()
        measured[2] -= max(7.4,c.depth-11.)/500.
        q = c.update(sample(t,measured,1.4 if loaded and c.depth>=18.34 else 0.),t)
        deepest = max(deepest,c.depth)
        if c.contact_mm is None:
            assert c.depth<=20.
        if c.phase in ('done','failed'):
            break
    assert c.phase=='done' and c.endpoint==13. and c.search_limit==20.
    if loaded:
        assert 20. < deepest <= c.contact_mm + 3.
        assert c.swept==50.
    else:
        assert c.skipped and c.swept==0. and deepest==20.


def test_tracking_does_not_accumulate_relief_against_a_stationary_bed():
    p = bed_clear('right')['root']['params']
    p['contact_n'] = 1.  # Original 1.25 N contact trace.
    grid = np.zeros((2,2,6))
    grid[:,1,1] = .040
    jac = np.zeros_like(grid)
    jac[:,:,1] = 500.
    c = ContactLoop(p,grid,loop().project,jac)
    q = grid[0,0].copy()
    while_pulling = []
    for i in range(1500):
        t = 1000. + i*.01
        measured = q.copy()
        measured[1] = min(q[1], (.0176 if c.phase=='stroke' else .0172))
        effort = 1.25 if c.depth >= 9.8 else 0.
        q = c.update(sample(t,measured,effort),t)
        if c.phase == 'stroke' and c.offset <= c.bed_run:
            while_pulling.append(c.depth)
        if c.phase == 'done':
            break
    assert c.swept == p['stroke_mm']
    assert min(while_pulling) >= c.contact_mm - c.seek_rate*c.bed_run/c.p['speed_mm_s'] - .03


def test_level_sweep_recovers_normal_load_only_over_supported_bed():
    p = bed_clear('right')['root']['params']
    p['contact_n'] = 1.  # The saved program regulates from 1 N toward 2 N.
    p.update(tracking_mm=0.,y_mm=16.91,stroke_mm=40.,touchdown_mm_s=1.)
    grid = np.zeros((2,2,6))
    grid[:,1,1] = .024
    jac = np.zeros_like(grid)
    jac[:,:,1] = 500.
    c = ContactLoop(p,grid,loop().project,jac)
    q = grid[0,0].copy()
    start = edge = None
    for i in range(1000):
        t = 1000. + i*.02
        force = 1.6 if c.depth >= 10. else 0.
        if c.offset >= p['y_mm'] and edge is None:
            edge = c.depth
        q = c.update(sample(t,q,force),t)
        if c.phase == 'stroke' and start is None:
            start = c.depth
        if edge is not None:
            assert c.depth <= edge
        if c.phase == 'done':
            break
    assert start < edge <= p['travel_mm']
    assert c.status()['loaded_mm'] == pytest.approx(p['y_mm'])
    assert c.status()['on_bed_mean_n'] == pytest.approx(1.6, abs=.01)
    assert c.phase == 'done' and c.swept == 40.


@pytest.mark.parametrize('side', ['left','right'])
def test_equal_trigger_and_target_requires_two_samples(side):
    seed = loop()
    p = bed_clear(side)['root']['params']
    c = ContactLoop(p, seed.q, seed.project, np.zeros_like(seed.q))
    q = seed.q[0,0].copy()
    for i in range(100):
        t = 1000 + i*.02
        q = c.update(sample(t, q, 0.), t)
        if c.phase == 'seek':
            break
    for n in (2.1, 1.99, 2.):
        t += .02
        q = c.update(sample(t, q, n), t)
        assert c.phase == 'seek' and c.contact_mm is None
    t += .02
    c.update(sample(t, q, 2.), t)
    assert c.phase == 'stroke' and c.contact_mm is not None


@pytest.mark.parametrize('side', ['left','right'])
@pytest.mark.parametrize('surface', [True,False])
def test_touchdown_before_any_horizontal_motion(side, surface):
    p=bed_clear(side)['root']['params']
    p.update(tracking_mm=0.,y_mm=16.91,stroke_mm=40.,touchdown_mm_s=1.)
    seed=loop()
    c=ContactLoop(p,seed.q,seed.project,np.zeros_like(seed.q))
    q=seed.q[0,0].copy()
    for i in range(1100):
        t=1000+i*.02
        n=2. if surface and c.depth>=11. else 0.
        old_depth=c.depth
        q=c.update(sample(t,q,n),t)
        if c.phase=='seek':
            assert c.depth-old_depth <= .020001
        if c.contact_mm is None:
            assert c.offset == 0.
        if c.phase=='done':
            break
    assert c.phase=='done' and c.status()['seek_mm_s']==1.
    assert c.status()['skipped_no_contact'] == (not surface)
    assert c.swept == (40. if surface else 0.)
    assert np.allclose(q,seed.q[-1 if surface else 0,0])


@pytest.mark.parametrize('side', ['left','right'])
def test_local_bed_correction_and_finger_contact_scope(side):
    from contact_geometry import contact_frame, within_bed_contact
    from rebot_vr_mock.model import build_model
    from rebot_vr_mock.grasp_geometry import fk
    model=ET.fromstring(build_model(ROOT/'src/rebot_vr_mock/vendor')[0])
    p=bed_clear(side)['root']['params']
    p.pop('tracking_mm')
    q={f'{side}_gripper_joint{i}':p['width_mm']/2000 for i in (1,2)}
    body=np.eye(4)
    body[:2,:2]=[[0.,-1.],[1.,0.]]
    pose,tip,down,out=contact_frame(model,q,p,(body,.1))
    assert (pose[:3,:3]@tip+pose[:3,3])[2]==pytest.approx(.1041)
    assert down@out==pytest.approx(0.) and down@pose[:3,1]==pytest.approx(0.)
    # Place the local bed under the actual URDF fingers at the seek endpoint.
    endpoint=pose.copy()
    endpoint[:3,3]+=.012*down
    base=fk(model,q)[side+'_tcp']@np.linalg.inv(endpoint)@body
    pair=SimpleNamespace(contact_body_1=f'ax4lab_printer_{side}_bed_z',
                         contact_body_2=side+'_gripper_left_asset')
    assert within_bed_contact(model,q,p,(base,.1),[pair])
    assert not within_bed_contact(model,q,p,(base,.1005),[pair])
    assert not within_bed_contact(model,q,p,(base,.1),[])
    other=SimpleNamespace(contact_body_1=pair.contact_body_1,contact_body_2=side+'_link6')
    assert not within_bed_contact(model,q,p,(base,.1),[pair,other])
    assert not within_bed_contact(model,q,dict(p,bed_correction_mm=0.),(base,.1),[pair])


@pytest.mark.parametrize('side',['left','right'])
@pytest.mark.parametrize('lag,contact,reserve',[(0.,False,3.),(3.,False,3.),(3.,True,3.),
                                                (4.1,True,7.),(4.1,False,7.)])
@pytest.mark.parametrize('travel',[12.,13.])
def test_compensated_touchdown(side,lag,contact,travel,reserve):
    p=bed_clear(side)['root']['params']
    p['tracking_mm']=reserve
    if reserve == 3.:
        p.update(width_mm=20., y_mm=21.91, stroke_mm=45.)
    if travel == 12.:
        p.update(travel_mm=12.,z_offset_mm=-1.)  # already saved programs
    grid=np.zeros((2,2,6))
    grid[:,1,1]=(travel+reserve)/500.
    rows=np.zeros_like(grid)
    rows[:,:,1]=500.
    c=ContactLoop(p,grid,loop().project,rows)
    q=grid[0,0].copy()
    deepest=0.
    for i in range(1000):
        now=1000.+i*.02
        actual=q.copy()
        actual[1]-=lag/500.
        force=2. if contact and actual[1]*500>=11.2 else 0.
        prev=c.depth
        phase=c.phase
        q=c.update(sample(now,actual,force),now)
        if phase=='approach':
            assert c.depth-prev<=.14001
        if phase=='seek':
            assert c.depth-prev<=.04001
        deepest=max(deepest,c.depth)
        assert c.offset==0. or c.contact_mm is not None
        if c.phase=='done':
            break
    assert c.phase=='done' and c.seek_rate==2. and c.travel==travel+reserve
    assert c.swept==(p['stroke_mm'] if contact else 0.)
    assert c.max_measured<=travel+.05
    if contact:
        assert 11.2+lag<=c.contact_mm<11.5+lag
    else:
        assert c.skipped and deepest==pytest.approx(travel+lag,abs=.05)

@pytest.mark.parametrize('side', ['right','left'])
@pytest.mark.parametrize('overload', [False, True])
def test_taught_displacement_precedes_pull(side, overload):
    from rebot_tasks.contact_examples import unit_cell_clear
    task = unit_cell_clear(side,-4.)
    p = task['root']['params']
    p.pop('tracking_mm')
    p.update(displacement_mm=5., travel_mm=11., pitch_deg=4., roll_deg=-1., yaw_deg=.25,
             level_sweep=False, contact_n=10., target_n=10., limit_n=16.)
    assert from_xml(to_xml(task))['root']['params'] == p
    seed = loop()
    c = ContactLoop(p,seed.q,seed.project,np.zeros_like(seed.q))
    q = c.command()
    for i in range(1200):
        t=1000.+i*.01
        effort=17. if overload and c.depth >= 13. else 0.
        before=c.offset
        q=c.update(sample(t,q,effort),t)
        if c.offset > before:
            assert c.depth == 16.
        if c.phase in ('done','failed'):
            break
    if overload:
        assert c.reason == 'Contact force limit' and c.swept == 0. and c.phase=='failed'
    else:
        assert c.phase=='done' and c.swept==50. and c.pull_start_mm==16.
        assert c.max_press_command==5. and c.target_n is None
    assert c.depth == 0.
