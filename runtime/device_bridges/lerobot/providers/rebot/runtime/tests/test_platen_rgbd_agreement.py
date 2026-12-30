"""UTM wrist observations, no hardware or ROS spin."""
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from grasp_search import filter_platen_glare, register_platen_grasps
from rebot_vr_mock.grasp_search import Region
from rebot_vr_mock.table_registration import register_capture


def region():
    return Region(-.285, .01, size=.148, circle=True, surface='utm_platen', z=.085, depth=.148, ceiling=.367)


@pytest.mark.parametrize('side',['left','right'])
def test_occupied_rim_does_not_count_specimen_as_metal(side):
    q=region()
    y,x=np.indices((151,151))
    u,v=(x-75)*.001,(y-75)*.001
    h=q.z+.002+u*.03
    sample=np.stack((q.x+u,q.y+v,h),-1)
    rgb=np.full(sample.shape,148,np.uint8)
    red=(u if side=='left' else -u)>.017
    # Return one curved face on the outer band. Missing depth and coloured
    # specimen pixels must not vote on platen height.
    sample[red,2]=q.z+.006+((x[red]+3*y[red])%9)*.001
    rgb[red]=[213,54,41]
    valid=np.ones(x.shape,bool)
    result=register_capture(sample,rgb,valid,dict(world_camera=np.eye(4).tolist()),q,platen_rim=True)
    report=result['table_registration']
    assert report['height_at_anchor_m']==pytest.approx(q.z+.002,abs=.00001)
    assert report['reference']=='utm_platen_rim' and report['inlier_fraction']>.99
    assert report['excluded_foreground_points']>300
    assert not result['calibrated']
    with pytest.raises(ValueError):
        register_capture(sample,rgb,valid&red,dict(world_camera=np.eye(4).tolist()),q,platen_rim=True)


@pytest.mark.parametrize('case',['highlight','plain','flat','partial_target','isolated','tall','only_other','missing_mask'])
def test_unconfirmed_contact_keeps_obstacle_and_never_licenses_second_pick(tmp_path,case):
    q=region()
    y,x=np.indices((128,128))
    xyz=np.stack((q.x+(x-64)*.001,q.y+(y-64)*.001,np.full(x.shape,q.z)),axis=-1)
    color=np.full(xyz.shape,150,np.uint8)
    main=(x>=33)&(x<79)&(y>=43)&(y<86)
    other=(x>=87)&(x<97)&(y>=55)&(y<65)
    xyz[main,2]+=.016
    xyz[other,2]+=.009 if case=='flat' else .0068+.002*((x[other]+y[other])%2)
    if case=='tall':xyz[other,2]+=.007
    color[main]=[221,65,43]
    color[(x>=82)&(x<114)&(y>=39)&(y<85)]=[255,255,247]
    if case=='plain':color[other]=112
    if case=='isolated':
        color[~other&~main]=135
    valid=np.ones(x.shape,bool)
    np.savez(tmp_path/'rgbd.npz',xyz=xyz,color=color,mask=valid)
    rgbd=main.copy()
    if case=='partial_target':rgbd[60,91]=True
    frame=dict(source=str(tmp_path),xyz=xyz[valid],color=color[valid],target=rgbd[valid])
    if case=='missing_mask':frame['target']=np.zeros_like(frame['target'])
    logs=[]
    node=SimpleNamespace(region=q,capture_frames=[frame],log=lambda event,**d:logs.append((event,d)),
                         publish_lock=threading.RLock())
    meta=dict(world_camera=np.eye(4).tolist(),table_registration=dict(method='surface_plane_rigid_v1'))
    rows=np.zeros((3,17))
    rows[:,1:4]=[.045,.02,.01]
    rows[:,4:13]=np.eye(3).ravel()
    rows[:,13:16]=[xyz[60,91],xyz[60,76],xyz[60,47]]
    if case!='highlight':
        with pytest.raises(ValueError):
            register_platen_grasps(node,tmp_path,{},rows[:1] if case=='only_other' else rows,registered=meta)
        return
    kept,_=register_platen_grasps(node,tmp_path,{},rows,registered=meta)
    np.testing.assert_array_equal(kept,rows[2:])
    np.testing.assert_array_equal(frame['target'],main[valid])
    assert len(node.platen_obstacles)==1
    np.testing.assert_allclose(node.platen_obstacles[0],xyz[other])
    assert [d['rejected'] for e,d in logs if e=='PLATEN_OFF_MASK_CONTACT']==[1]


@pytest.mark.parametrize('mirror', [False, True])
@pytest.mark.parametrize('case', ['streak', 'flat', 'dark', 'no_gap', 'no_target', 'separate', 'clipped_edge', 'clipped_low'])
def test_platen_stereo_streak_needs_continuous_metal_and_a_specimen_edge(mirror, case):
    q = region()
    y, x = np.indices((60, 80))
    if mirror:
        x = 79 - x
    xyz = np.stack((q.x + (x-35)*.001, q.y + (y-28)*.001, np.full(x.shape, q.z)), -1)
    color = np.full(xyz.shape, [211, 198, 186], np.uint8)
    band = (y >= 20) & (y < 40)
    ramp = band & (x >= 25) & (x <= 28)
    spot = band & (x >= 29) & (x <= 33)
    main = band & (x >= 38) & (x < 60)
    valid = np.ones(x.shape, bool)
    if case != 'separate':
        xyz[ramp, 2] += (x[ramp]-24)*.0012
    xyz[spot, 2] += .0065 if case == 'flat' else np.where(
        x[spot] == 29, .0065, np.where((x[spot]+y[spot])%2, .008, .017))
    if case == 'dark':
        color[spot] = [42, 40, 37]
    if case != 'no_gap':
        valid[(x >= 34) & (x < 38)] = False
    if case == 'no_target':
        main[:] = False
    xyz[main, 2] += .05
    if case.startswith('clipped'):
        color[:] = [255, 248, 235]
        if case == 'clipped_low':
            xyz[main, 2] = q.z + .020
    node = SimpleNamespace(region=q, platen_obstacles=[xyz[spot]], log=lambda *a, **k: None)
    filter_platen_glare(node, xyz[valid], valid, color, main[valid], [np.flatnonzero(spot[valid])])
    assert len(node.platen_obstacles) == (0 if case in ('streak', 'clipped_edge') else 1)


def test_platen_collision_body_uses_same_rgbd_selection_as_graspnet(tmp_path):
    q = region()
    y, x = np.indices((120, 120))
    xyz = np.stack((q.x + (x-60)*.001, q.y + (y-60)*.001, np.full(x.shape, q.z)), -1)
    main = (x >= 36) & (x < 76) & (y >= 37) & (y < 80)
    bleed = (x >= 76) & (x < 83) & (y >= 40) & (y < 75)
    other = (x >= 92) & (x < 99) & (y >= 46) & (y < 55)
    xyz[main | bleed, 2] += .016
    xyz[other, 2] += .012
    color = np.full(xyz.shape, 150, np.uint8)
    color[main] = [220, 60, 45]
    valid = np.ones(x.shape, bool)
    np.savez(tmp_path/'rgbd.npz', xyz=xyz, color=color, mask=valid)
    frame = dict(source=str(tmp_path), xyz=xyz[valid], color=color[valid], target=main[valid])
    node = SimpleNamespace(region=q, capture_frames=[frame], log=lambda *a, **k: None,
                           publish_lock=threading.RLock())
    meta = dict(world_camera=np.eye(4).tolist(), table_registration=dict(method='surface_plane_rigid_v1'))
    rows = np.zeros((1, 17))
    rows[:, 1:4] = [.045, .02, .01]
    rows[:, 4:13] = np.eye(3).ravel()
    rows[:, 13:16] = xyz[60, 50]
    register_platen_grasps(node, tmp_path, {}, rows, registered=meta)
    np.testing.assert_array_equal(frame['target'], main[valid])
    np.testing.assert_allclose(frame['platen_contacts'], xyz[main])
    np.testing.assert_allclose(node.platen_obstacles, [xyz[other]])


@pytest.mark.parametrize('case', ['glare', 'raised_base', 'solid', 'no_contrast', 'intervening_body'])
def test_steep_platen_streak_needs_floor_and_visible_foreground(case):
    q = region()
    y, x = np.indices((60, 80))
    xyz = np.stack((q.x + (x-35)*.001, q.y + (y-28)*.001, np.full(x.shape, q.z)), -1)
    band = (y >= 16) & (y < 38)
    spot = band & (x >= 29) & (x <= 31)
    target = band & (x >= 38) & (x < 60)
    rgb = np.full(xyz.shape, [254, 248, 229], np.uint8)
    if case != 'no_contrast':
        rgb[target] = [218, 50, 63]
    xyz[target, 2] += .04
    xyz[band & (x == 28), 2] += .0026
    xyz[spot, 2] += np.where(x[spot] == 29, .0062, .011 + .004*(y[spot] % 2))
    for col, h in enumerate([.018, .021, .024, .028, .032, .036], 32):
        xyz[band & (x == col), 2] += h
    valid = np.ones(x.shape, bool)
    if case != 'solid':
        valid[band & (x == 32)] = False
    if case == 'raised_base':
        xyz[band & (x == 27), 2] += .008
    if case == 'intervening_body':
        xyz[band & (x == 34), 2] += .022
    node = SimpleNamespace(region=q, platen_obstacles=[xyz[spot]], log=lambda *a, **k: None)
    filter_platen_glare(node, xyz[valid], valid, rgb, target[valid], [np.flatnonzero(spot[valid])])
    assert (not node.platen_obstacles) == (case == 'glare')


@pytest.mark.parametrize('mirror', [False, True])
@pytest.mark.parametrize('case', ['halo', 'solid', 'no_metal', 'no_target', 'no_contrast', 'step'])
def test_wide_platen_highlight_needs_a_nonplanar_metal_ramp_and_taller_part(mirror, case):
    yy, xx = np.indices((75, 94))
    if mirror:
        xx = 93 - xx
    z = np.zeros_like(xx, dtype=float)
    color = np.full((*xx.shape, 3), [254, 254, 250], dtype=np.uint8)
    target = (xx >= 57) & (xx < 80) & (yy > 20) & (yy < 60)
    z[target] = .045
    color[target] = [240, 40, 50]
    spot = (xx >= 35) & (xx <= 49) & (yy >= 32) & (yy <= 46)
    ramp = (xx >= 28) & (xx < 35) & (yy >= 32) & (yy <= 46)
    z[ramp] = .0008 * (xx[ramp] - 27)
    z[spot] = .0065 + .009 * np.sin((xx[spot] - 35) * np.pi / 14)**2
    if case == 'solid':
        z[spot] = .011
    if case == 'no_metal':
        color[~spot & ~target] = 145
    if case == 'no_target':
        target[:] = False
    if case == 'no_contrast':
        color[target] = 255
    if case == 'step':
        z[ramp] = 0.
    p = np.stack((-.285 + (xx - 47) * .001, (yy - 37) * .001, z + .085), axis=2)
    node = SimpleNamespace(region=Region(-.285, 0., size=.148, circle=True, surface='utm_platen', z=.085),
                           platen_obstacles=[p[spot]], log=lambda *a, **kw: None)
    filter_platen_glare(node, p.reshape(-1, 3), np.ones_like(xx, dtype=bool), color,
                        target.ravel(), [np.flatnonzero(spot)])
    assert bool(node.platen_obstacles) == (case != 'halo')


@pytest.mark.parametrize('mirror', [False, True])
@pytest.mark.parametrize('case', ['edge', 'neutral', 'step_back', 'separate_color', 'solid', 'raised_floor'])
@pytest.mark.parametrize('last_floor_column', [30, 32])
def test_platen_interpolated_occlusion_needs_monotone_rgbd_transition(mirror, case, last_floor_column):
    y, x = np.indices((60, 80))
    if mirror:
        x = 79 - x
    band = (y >= 20) & (y < 40)
    spot = band & (x >= 34) & (x < 37)
    target = band & (x >= 43) & (x < 60)
    heights = np.zeros_like(x, dtype=float)
    color = np.full((*x.shape, 3), [212, 198, 186], dtype=np.uint8)
    if case != 'neutral':
        color[target] = [25, 190, 52]
    for col, h in enumerate([1, 2, 4, 5, 6, 9, 12, 15, 25, 27, 29, 31, 35, 39], 29):
        heights[band & (x == col)] = h * .001
    if last_floor_column == 32:
        heights[band & (x == 31)] = .002
        heights[band & (x == 32)] = .003
    heights[target] = .042
    heights[spot] += .009 * (y[spot] % 2)
    if case == 'step_back':
        heights[band & (x == 38)] = .009
    if case == 'separate_color':
        color[spot] = [110, 220, 145]
    if case == 'solid':
        heights[spot] = .019
    if case == 'raised_floor':
        heights[band & (x <= 31)] = .005
    q = region()
    xyz = np.stack([q.x + (x-38)*.001, q.y + (y-30)*.001, q.z + heights], axis=-1)
    node = SimpleNamespace(region=q, platen_obstacles=[xyz[spot]], log=lambda *a, **k: None)
    filter_platen_glare(node, xyz.reshape(-1, 3), np.ones_like(x, dtype=bool), color, target.ravel(),
                        [np.flatnonzero(spot)])
    assert bool(node.platen_obstacles) == (case != 'edge')


@pytest.mark.parametrize('mirror',[False,True])
@pytest.mark.parametrize('case',['ramp','smooth','flat','gap','different_body','no_floor','no_target'])
def test_fanned_plate_edge_tracks_metal_through_to_foreground(mirror,case):
    from grasp_search import _platen_rgbd_edge
    y,x=np.indices((56,108))
    if mirror:
        x=107-x
    band=(y>=18)&(y<40)
    glint=band&(x>=34)&(x<41)
    target=band&(x>=53)&(x<78)
    z=np.zeros_like(x,float)
    z[band&(x==33)]=.0045
    ripple=.00043 if case=='smooth' else .0009
    z[glint]=.0065+.0014*(x[glint]-34)+ripple*(y[glint]%9)
    inner=band&(x>=41)&(x<53)
    z[inner]=.024+.0017*(x[inner]-41)
    z[target]=.045
    color=np.full((*x.shape,3),[251,240,223],np.uint8)
    color[target]=[30,190,25]
    if case=='flat':
        z[glint]=.014
    if case=='gap':
        z[band&(x==45)]=.001
    if case=='different_body':
        color[glint]=[120,178,220]
    if case=='no_floor':
        z[x<34]=.005
    if case=='no_target':
        target[:]=False
    body=np.column_stack([x[glint]*.001,y[glint]*.001,z[glint]])
    assert _platen_rgbd_edge(body,*np.nonzero(glint),np.ones_like(band),target,z,color)==(case=='ramp')


@pytest.mark.parametrize('mirror', [False, True])
@pytest.mark.parametrize('case', ['glint', 'flat', 'detached', 'no_part', 'distinct', 'gap'])
def test_compact_taper_requires_continuous_depth_to_a_distinct_target(mirror, case):
    from grasp_search import _platen_rgbd_edge
    y, x = np.indices((32, 60))
    if mirror:
        x = 59-x
    band = (y >= 11) & (y < 21)
    part = band & (x >= 38)
    # Millimetres above the plate in ten adjacent D405 scanlines.
    profile = [[6.1,6.4,6.4,6.8,6.7,9.7,16.2,16.2], [6.7,7.4,8.1,9.6,9.5,13.9,15.7,15.6],
               [6.9,7.6,9.1,11.7,11.6,16.6,16.6], [6.7,8.2,9.7,11.1,12.9],
               [6.2,7.7,9.9,9.8,13.8], [7.1,9.3,9.3,13.2], [6.2,8.4,8.3,12.7],
               [7.0,11.8], [10.5], [8.9]]
    width = np.array(list(map(len, profile)))[(y-11).clip(0, 9)]
    edge = band & (x >= 29) & (x < 29+width)
    z = np.zeros_like(x, float)
    z[band & (x == 28)] = .004
    for row, values in enumerate(profile, 11):
        z[edge & (y == row)] = np.array(values[::-1] if mirror else values) * .001
    inside = band & (x >= 29+width) & ~part
    z[inside] = .018 + .022*(x[inside]-29-width[inside])/(9-width[inside])
    z[part] = .043
    rgb = np.full((*x.shape,3), [252,248,243], np.uint8)
    rgb[part] = [40,184,67]
    if case == 'flat':
        z[edge] = .011
    elif case == 'detached':
        z[inside & (x == 37)] = .002
    elif case == 'no_part':
        part[:] = False
    elif case == 'distinct':
        rgb[edge] = [240,168,66]
    elif case == 'gap':
        z[inside & (x == 37)] = np.nan
    body = np.column_stack([x[edge]*.001, y[edge]*.001, z[edge]])
    assert _platen_rgbd_edge(body, *np.nonzero(edge), np.isfinite(z), part, z, rgb) == (case == 'glint')


@pytest.mark.parametrize('case', ['dip', 'internal_step', 'second_step', 'plate', 'missing', 'raised'])
def test_steep_highlight_shoulder_only_at_one_measured_cutoff(case):
    from platen_rgbd import _continuous_highlight
    z = np.array([15., 7., 4.1, 4.1, 4.5, 5.2, 6.9, 7.6, 11.]) * .001
    cols = np.flatnonzero(z > .006)
    part = np.zeros(z.shape, bool)
    color = np.full((len(z), 3), [254, 255, 251], np.uint8)
    if case == 'internal_step':
        z[3:5] = [.0032, .0059]
    elif case == 'second_step':
        z[6] = .0079
    elif case == 'plate':
        z[3] = .002
    elif case == 'missing':
        z[3] = np.nan
    elif case == 'raised':
        z[3] = .009
    assert _continuous_highlight(cols, part, z, color) == (case == 'dip')


@pytest.mark.parametrize('case', ['dip', 'missing', 'plate', 'step', 'part', 'paint', 'raised'])
def test_saturated_strip_only_spans_a_measured_depth_dip(case):
    from platen_rgbd import _continuous_highlight
    z = np.array([9.4, 8.2, 7.4, 6.6, 5.7, 4.8, 4.8, 5.2, 5.2, 5.6, 6.8, 7.6, 8.7]) * .001
    cols = np.flatnonzero(z > .006)
    part = np.zeros(z.shape, bool)
    color = np.full((len(z), 3), [252,255,249], np.uint8)
    if case == 'missing':
        z[6] = np.nan
    elif case == 'plate':
        z[6] = .002
    elif case == 'step':
        z[3] = .010
    elif case == 'part':
        part[6] = True
    elif case == 'paint':
        color[6] = [235,217,194]
    elif case == 'raised':
        z[6] = .0067
    assert _continuous_highlight(cols, part, z, color) == (case == 'dip')


@pytest.mark.parametrize('case', ['glint', 'flat', 'off_plate', 'no_part'])
def test_short_depth_glint_still_requires_a_tall_independent_silhouette(case):
    from platen_rgbd import _shared_ramp
    y, x = np.indices((48, 72))
    band = (y >= 12) & (y <= 34)
    col = x - np.rint(4 * np.sin(y * .4))
    part = band & (col >= 40) & (col < 61)
    stripe = band & (col >= 34) & (col < 38)
    z = np.zeros_like(x, float)
    z[part] = .047
    ramp = band & (col >= 27) & (col < 34)
    z[ramp] = .0008 * (col[ramp]-26)
    z[stripe] = .0061 + .0026 * (col[stripe]-34)
    if case == 'flat':
        z[stripe] = .010
    elif case == 'off_plate':
        z[ramp] = 0.
    elif case == 'no_part':
        part[:] = False
    color = np.full((*x.shape, 3), 254, np.uint8)
    color[part] = [210, 30, 20]
    xyz = np.stack((x*.001,y*.001,z),axis=-1)
    assert _shared_ramp(xyz[stripe], y[stripe], x[stripe], part, z<=.003, z, color) == (case=='glint')


@pytest.mark.parametrize('case', ['glare','solid','separate','low','dark','no_floor','gap'])
def test_floating_highlight_requires_measured_top_below_and_connected_floor_colour(case):
    from platen_rgbd import _floating_highlight
    y, x = np.indices((40, 40))
    stripe = (10 <= x) & (x < 20) & (12 <= y) & (y < 17)
    part = (y >= 18) & (x > 10)
    floor = y < 10
    valid = stripe | part | floor
    rgb = np.full((*x.shape, 3), 252, np.uint8)
    rgb[part] = [217, 0, 15]
    measured = np.stack([x*.001, y*.001, np.full(x.shape,.05)], axis=-1)
    body = measured[stripe].copy()
    body[:,2] = np.linspace(.065,.080,len(body))
    if case == 'solid':
        valid[:] = True
    elif case == 'separate':
        body[:,0] += .025
    elif case == 'low':
        body[:,2] -= .014
    elif case == 'dark':
        rgb[stripe] = 135
    elif case == 'no_floor':
        floor[:] = False
    elif case == 'gap':
        rgb[10] = 85
    assert _floating_highlight(body, measured.reshape(-1,3), *np.where(stripe), part,
                               floor, valid, rgb) == (case == 'glare')


@pytest.mark.parametrize('case', ['stripe', 'wide', 'planar', 'short', 'shallow'])
def test_low_narrow_return_requests_only_a_stationary_recapture(case):
    from platen_rgbd import uncertain_edge
    along = np.linspace(-15, 15, 48)
    across = np.tile([-1., 0., 1.], 16)
    height = 6.05 + np.tile([0., 2., 1., 5.], 12)
    if case == 'wide':
        across *= 6
    elif case == 'planar':
        height = 8.5 + along / 6
    elif case == 'short':
        along /= 4
    elif case == 'shallow':
        height = 6. + (height-6.) / 2
    points = np.column_stack((along, across, height)) * .001
    assert uncertain_edge([points], 0.) == (case == 'stripe')


def test_short_flat_fragment_does_not_veto_reobserving_a_second_rough_edge():
    from platen_rgbd import uncertain_edge
    y, x = np.indices((9, 5))
    stripe = np.column_stack((x.ravel(), y.ravel(), 6.5 + 2*x.ravel())) * .001
    rough = stripe.copy()
    rough[:, 2] += (y.ravel() % 2) * .004
    assert not uncertain_edge([stripe], 0.)
    assert uncertain_edge([stripe, rough], 0.)
    assert uncertain_edge([rough, stripe], 0.)


@pytest.mark.parametrize('mirror', [False, True])
@pytest.mark.parametrize('case', ['bright', 'occluded', 'no_plate', 'second_colour', 'step'])
def test_short_metal_strip_needs_connected_support_and_tall_face(mirror, case):
    from platen_rgbd import _silhouette_ramp
    y, x = np.indices((14, 70))
    if mirror:
        x = 69 - x
    part = x >= 42
    stripe = (x >= 29) & (x < 33)
    z = np.clip(.007 + .0026*(x-29), .002, .047)
    rgb = np.full(x.shape + (3,), 248, np.uint8)
    rgb[part] = [190, 35, 25]
    if case == 'occluded':
        z[x == 28] = np.nan
    elif case == 'no_plate':
        z[x < 29] = np.nan
    elif case == 'second_colour':
        rgb[x == 28] = [80, 120, 30]
    elif case == 'step':
        z[x == 34] = .003
    assert _silhouette_ramp(*np.where(stripe), part, z, rgb, bright_strip=True) == (case == 'bright')


@pytest.mark.parametrize('mirror', [False, True])
@pytest.mark.parametrize('case', ['split','step','flat','second_color','no_plate','no_object','no_contrast'])
def test_split_stereo_stripe_needs_a_single_colour_and_depth_transition(mirror, case):
    from platen_rgbd import _split_silhouette
    y, x = np.indices((32,88))
    if mirror:
        x = 87-x
    part = x >= 47
    z = np.clip(.007+.0039*(x-36), .002, .047)
    rgb = np.full((*x.shape,3), [248,225,210], np.uint8)
    rgb[part] = [210,48,44]
    stripe = ((x>=36) & (x<=37)) | ((x>=40) & (x<=41))
    if case=='step':
        z[x==39]=.001
    elif case=='flat':
        z[stripe]=.014
    elif case=='second_color':
        rgb[x==40]=[125,60,180]
    elif case=='no_plate':
        z[x<36]=np.nan
    elif case=='no_object':
        part[:]=False
    elif case=='no_contrast':
        rgb[part]=rgb[0,0] if not mirror else rgb[0,-1]
    assert _split_silhouette(*np.where(stripe), part, z, rgb)==(case=='split')


@pytest.mark.parametrize('mirror', [False, True])
@pytest.mark.parametrize('case', ['fan','fixed','step','flat','object','no_floor','no_target','no_contrast'])
def test_tapered_rim_requires_raised_and_floor_rows_on_one_arc(mirror, case):
    from platen_rgbd import _rim_fan
    y, x = np.indices((22, 88))
    if mirror:
        x = 87 - x
    edge = 34 if case == 'fixed' else 36-y
    part = x >= 48
    rgb = np.full(x.shape+(3,), 80, np.uint8)
    rgb[x >= edge] = [247, 233, 218]
    rgb[x >= 50] = [211, 30, 12] if case != 'no_contrast' else [250,228,201]
    z = np.where(y<11, .006 + .0015*np.maximum(0,x-34), .001 + .0006*np.maximum(0,x-28))
    z[part] = .047
    stripe = (x>=36) & (x<=42)
    if case=='step':
        z[x==39] = .028
    elif case=='flat':
        z[stripe] = .015
    elif case=='object':
        rgb[x==39] = [125,72,25]
    elif case=='no_floor':
        z[x<36] = np.nan
    elif case=='no_target':
        part[:]=False
    assert _rim_fan(*np.where(stripe), part, z, rgb)==(case=='fan')


@pytest.mark.parametrize('mirror', [True, False])
@pytest.mark.parametrize('case', ['arc', 'ledge', 'gap', 'no_plate', 'second_surface', 'flat', 'no_foreground'])
def test_short_arc_requires_measured_taper_onto_metal(mirror, case):
    from platen_rgbd import _rim_disparity
    y, x = np.indices((11, 86))
    if mirror:
        x = 85-x
    edge = 36 - y
    part = x >= 49
    stripe = (x >= 35) & (x <= 39)
    # Each row peaks lower as the rim emerges from behind the sample.
    peak = .023 - .0016*y
    z = np.maximum(.001, peak + .002*(x-39))
    z[part] = .047
    z[(y >= 7) & (x > 39) & (x < 44)] = np.nan
    rgb = np.full((*x.shape, 3), 80, np.uint8)
    rgb[x >= edge] = [247, 233, 218]
    rgb[part] = [210, 35, 25]
    if case == 'ledge':
        z[(y == 8) & (x == 39)] = .021
    elif case == 'gap':
        z[(y == 9) & (x == 32)] = np.nan
    elif case == 'no_plate':
        z[x < 35] = .006
    elif case == 'second_surface':
        rgb[(y == 7) & (x == 37)] = [203, 88, 39]
    elif case == 'flat':
        z[stripe] = .015
    elif case == 'no_foreground':
        part[:] = False
    assert _rim_disparity(*np.where(stripe), part, z, rgb, compact_only=True) == (case == 'arc')


@pytest.mark.parametrize('mirror',[True,False])
@pytest.mark.parametrize('case', ['rim','fixed_stripe','occlusion','flat','object','no_floor','no_target'])
def test_backlit_rim_requires_a_moving_highlight_and_depth_anchors(mirror, case):
    from platen_rgbd import _rim_disparity
    y, x = np.indices((16, 84))
    if mirror:
        x = 83 - x
    edge = 25 if case == 'fixed_stripe' else 36 - y
    stripe = (x >= 35) & (x <= 41)
    z = np.clip(.007 + .0026*(x-35), .002, .048)
    rgb = np.zeros(x.shape + (3,), np.uint8)
    rgb[:] = 80
    rgb[x >= edge] = [247, 233, 218]
    part = x >= 49
    rgb[part] = [210, 35, 25]
    if case == 'occlusion':
        z[x == 42] = np.nan
    elif case == 'object':
        rgb[x == 39] = [120, 45, 73]
    elif case == 'flat':
        z[stripe] = .015
    elif case == 'no_floor':
        z[x < 35] = np.nan
    elif case == 'no_target':
        part[:] = False
    assert _rim_disparity(*np.where(stripe), part, z, rgb) == (case == 'rim')


@pytest.mark.parametrize('mirror', [False, True])
@pytest.mark.parametrize('case', ['ramp','second_edge','no_floor','no_color','missing','no_target'])
def test_platen_rim_requires_continuous_depth_across_neighboring_rows(mirror, case):
    from platen_rgbd import _silhouette_ramp
    y, x = np.indices((48,96))
    if mirror:
        x = 95-x
    rows = (y >= 10) & (y < 37)
    stripe = rows & (x >= 40) & (x < 45)
    part = rows & (x >= 54) & (x < 73)
    z = np.zeros_like(x,float)
    for col, h in enumerate([2.9,3.6,4.7,5.1,6.3,7.8,10.9,14.,17.6,21.9,
                             26.4,30.7,34.3,37.6,40.1,41.8,43.3,44.4],36):
        z[rows & (x == col)] = h * .001
    z[part] = .046
    color = np.full((*x.shape,3), [247,227,204], np.uint8)
    if case != 'no_color':
        color[part] = [192,35,46]
    if case == 'second_edge':
        z[rows & (x == 45)] = .003
    if case == 'no_floor':
        z[x < 40] = .005
    if case == 'missing':
        z[rows & (x == 47)] = np.nan
    if case == 'no_target':
        part[:] = False
    assert _silhouette_ramp(*np.nonzero(stripe), part, z, color) == (case == 'ramp')


@pytest.mark.parametrize('mirror', [False, True])
@pytest.mark.parametrize('case', ['edge', 'flat', 'off_plate', 'mask', 'dim', 'separate', 'only_edge'])
def test_grasp_contacts_use_registered_colour_before_body_count(tmp_path, mirror, case):
    """Two 3D fragments can form one optical edge larger than 10% of the cloud."""
    q = region()
    yy, xx = np.indices((100, 128))
    if mirror:
        xx = 127 - xx
    part = (xx >= 53) & (xx < 99) & (yy >= 24) & (yy < 74)
    stripe = (xx >= 35) & (xx <= 50) & (yy >= 33) & (yy < 56)
    ramp = (xx >= 28) & (xx < 35) & (yy >= 33) & (yy < 56)
    z = np.zeros_like(xx, dtype=float)
    z[part] = .048
    z[ramp] = .0008 * (xx[ramp] - 27)
    z[stripe] = .0065 + .011 * np.sin((xx[stripe] - 35) * np.pi / 15)**2
    z[stripe & (xx >= 48)] += .010
    rgb = np.full((*xx.shape, 3), 255, np.uint8)
    rgb[part] = [220, 25, 33]
    selected = part.copy()
    if case == 'dim':
        rgb[stripe] = 110
    elif case == 'mask':
        selected[stripe] = True
    elif case == 'separate':
        selected[xx < 63] = False
    elif case == 'off_plate':
        z[ramp] = 0.
    elif case == 'flat':
        z[stripe] = .014
    xyz = np.stack([q.x+(xx-64)*.001, q.y+(yy-50)*.001, z+q.z], axis=-1)
    valid = np.ones_like(part)
    np.savez(tmp_path/'rgbd.npz', xyz=xyz, color=rgb, mask=valid)
    frame = dict(source=str(tmp_path), xyz=xyz[valid], color=rgb[valid], target=selected[valid])
    node = SimpleNamespace(region=q, capture_frames=[frame], publish_lock=threading.RLock(),
                           log=lambda *a, **kw: None)
    meta = dict(world_camera=np.eye(4).tolist(), table_registration=dict(method='surface_plane_rigid_v1'))
    proposals = np.zeros((2, 17))
    proposals[:, 1:4] = [.045, .02, .01]
    proposals[:, 4:13] = np.eye(3).ravel()
    proposals[:, 13:16] = [xyz[43, np.argmax(xx[43] == j)] for j in (41, 84)]
    if case != 'edge':
        with pytest.raises(ValueError):
            register_platen_grasps(node, tmp_path, {}, proposals[:1] if case == 'only_edge' else proposals,
                                   registered=meta)
        return
    kept, _ = register_platen_grasps(node, tmp_path, {}, proposals, registered=meta)
    np.testing.assert_array_equal(kept, proposals[1:])
    np.testing.assert_array_equal(frame['target'], part[valid])
    assert not node.platen_obstacles
