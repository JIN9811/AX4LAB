from types import SimpleNamespace

import numpy as np
import pytest

from grasp_search_surfaces import (BED_CENTER_Y, CameraGrid, BedHeights, RedFrame,
                                   bed_entities, search_surfaces, Surface)


def pose(x=0., y=0., z=0.):
    transform = np.eye(4)
    transform[:3, 3] = [x, y, z]
    return transform


def scene():
    entities = []
    for name, xyz, down in [('bench', (0,0,0), None), ('foamboard',(.5475,0,.085),None),
                            ('printer_left', (.8,.28,.19),100), ('printer_right', (.84,-.3,.24),260)]:
        t = pose(*xyz)
        if down is not None:
            t[:2,:2] = [[0,1],[-1,0]]
        entities.append(dict(id=name, world_transform=t.tolist(), state={'bed_down_mm':down}))
    live = dict(timestamp=100., utm=dict(applied=True,layout_revision=7,contacts={'lower':[-.28,0,.08],'upper':[-.28,0,.11]}),
                scale=dict(layout_revision=7,pan_surface_estimated=[.65,0,.28]))
    return dict(revision=7, entities=entities), live


def test_desk_mount_offset_is_already_in_device_transforms_and_never_applied_twice():
    layout, live = scene()
    poses = bed_entities(layout)
    original = search_surfaces(layout, live, {}, (.9,.9), now=101.)
    layout['entities'].append(dict(id='desk', top_mm=759.4, equipment_offset_mm=-11.4))
    surfaces = search_surfaces(layout, live, {}, (.9,.9), now=101.)
    for name in poses:
        np.testing.assert_array_equal(bed_entities(layout)[name], poses[name])
    for name, surface in surfaces.items():
        np.testing.assert_array_equal(surface.pose, original[name].pose)
        raw = np.tile(surface.pose[:3,3] + [0.,0.,.010], (60,1))
        frame = RedFrame(np.ones(60, dtype=int), raw.copy())
        np.testing.assert_allclose(frame.specimen(surface), raw)
        np.testing.assert_array_equal(frame.points, raw)


def test_scene_tracks_each_registered_support_and_printer_axis():
    layout, live = scene()
    def surfaces():
        return search_surfaces(layout, live, {}, (.9,.9), now=101.)
    s = surfaces()
    assert list(s) == ['table', 'utm_platen', 'scale_pan', 'printer_left', 'printer_right']
    assert s['table'].size == pytest.approx((.545,.9))
    assert s['utm_platen'].ceiling == pytest.approx(.03)
    assert s['utm_platen'].size == (.148,.148)
    assert s['scale_pan'].size == (.130,.130)
    np.testing.assert_allclose(s['printer_left'].pose[:3,3], [.8+BED_CENTER_Y,.28,.4322])
    np.testing.assert_allclose(s['printer_right'].pose[:3,3], [.84+BED_CENTER_Y,-.30,.3222])
    layout['entities'][2]['state']['bed_down_mm'] += 50
    assert surfaces()['printer_left'].pose[2,3] == pytest.approx(.3822)
    assert surfaces()['printer_right'].pose[2,3] == pytest.approx(.3222)
    live['utm']['layout_revision'] = 6
    assert 'utm_platen' not in surfaces()
    assert 'scale_pan' in surfaces()
    layout['entities'][3]['state']['bed_down_mm'] = 301
    assert 'printer_right' not in surfaces()


def test_per_surface_depth_circle_and_ambiguity():
    intr = SimpleNamespace(fx=250.,fy=250.,ppx=80.,ppy=60.,width=160,height=120,coeffs=[0.]*5)
    camera = pose(z=1.)
    camera[:3,:3] = np.diag([1.,-1.,-1.])
    grid = CameraGrid(intr)
    rgb=np.zeros((120,160,3),np.uint8)
    depth=np.full((120,160),970,np.uint16)
    rgb[54:66,74:86,0]=200
    rgb[54:66,125:137,0]=200
    depth[:,120:] = 840
    frame=grid.red_points(rgb,depth,.001,camera)
    for s in [Surface(pose(),(.13,.13),circle=True),Surface(pose(.17,0,.12),(.08,.08))]:
        assert len(frame.specimen(s)) == 144
    assert len(frame.specimen(Surface(pose(),(.13,.13),ceiling=.02))) == 0
    assert not Surface(pose(),(.13,.13),circle=True).contains(np.array([[.06,.06,.05]])).any()
    assert not len(frame.specimen(Surface(pose(),(.6,.6),ceiling=.20)))


def test_bed_refresh_independent_consensus_and_layout_revision():
    h = BedHeights()
    h.reset(7)
    for left,right in [(140.,110.),(141.,150.),(140.5,None)]:
        h.observe({'printer_left':left, 'printer_right':right})
    assert h.down == {'printer_left':pytest.approx(140.5)}
    h.observe({'printer_left':210.})
    assert h.down['printer_left'] == pytest.approx(140.5)
    h.reset(8)
    assert not h.down


def test_bed_sync_modifies_only_observed_axes_and_checks_revision():
    import copy
    from grasp_bed_refresh import bed_patch
    saved = {'revision':7, 'entities':[{'id':'printer_left','state':{'bed_down_mm':30,'door':1}},
                                     {'id':'printer_right','state':{'bed_down_mm':90}}, {'id':'scale'}]}
    original = copy.deepcopy(saved)
    reading = dict(timestamp=10., layout_revision=7, observed_bed_down_mm={'printer_left':51.3})
    new,changes = bed_patch(saved,reading,now=11.)
    assert saved == original
    assert changes == {'printer_left':51.3}
    assert new['entities'][0]['state'] == {'bed_down_mm':51.3,'door':1}
    assert new['entities'][1:] == saved['entities'][1:]
    for field,value in [('timestamp',1.),('layout_revision',6),('observed_bed_down_mm',{})]:
        with pytest.raises(ValueError):
            bed_patch(saved,{**reading,field:value},now=11.)


def test_moving_bed_does_not_fall_back_to_the_old_layout_height():
    h = BedHeights()
    h.reset(1)
    for _ in range(3):
        h.observe({'printer_left':100.,'printer_right':90.})
    h.observe({'printer_left':140.,'printer_right':90.})
    assert h.pending == {'printer_left'}
    for _ in range(2):
        h.observe({'printer_left':140.,'printer_right':90.})
    assert not h.pending
    assert h.down['printer_left'] == pytest.approx(140.)
    layout, live = scene()
    s = search_surfaces(layout,live,{},(.9,.9),101.,unconfirmed={'printer_left'})
    assert 'printer_left' not in s and 'printer_right' in s


def test_disconnected_scene_keeps_registered_pan_and_draws_only_the_fixed_utm_face():
    from grasp_search_surfaces import display_surfaces
    layout, live = scene()
    layout['entities'].extend([dict(id='utm',world_transform=pose(-.4,.01,-.5).tolist()),
                               dict(id='scale',world_transform=pose(.6,0,.2).tolist())])
    ss = search_surfaces(layout,live,{},(.9,.9),now=120.)
    assert 'utm_platen' not in ss
    np.testing.assert_allclose(ss['scale_pan'].pose[:3,3],[.643,0,.283])
    overlays = display_surfaces(ss,layout,dict(frame_y_offset=-.095,lower_surface_z=.645))
    assert len(overlays)==5
    idle=overlays['utm_platen']
    np.testing.assert_allclose(idle.pose[:3,3],[-.4,-.085,.145])
    assert idle.ceiling == 0 and idle.clearance_m is None
    assert 'utm_platen' not in ss


def test_preview_can_use_only_a_current_applied_retained_utm_scene():
    layout, live = scene()
    live['utm'].update(mode='serial', serial_connected=False)
    assert 'utm_platen' not in search_surfaces(layout, live, {}, (.9, .9), 101.)
    def preview(now=101.):
        return search_surfaces(layout, live, {}, (.9, .9), now, allow_retained_utm=True)
    assert preview()['utm_platen'].retained_gap
    assert preview()['utm_platen'].clearance_m == pytest.approx(.03)
    assert 'utm_platen' not in preview(110.)
    live['utm']['applied'] = False
    assert 'utm_platen' not in preview()
    live['utm'].update(applied=True, layout_revision=6)
    assert 'utm_platen' not in preview()


def test_serial_utm_surface_expires_even_if_the_scene_bridge_is_current():
    layout, live = scene()
    live['utm'].update(mode='serial', serial_connected=True, serial_received_at=100.)
    assert 'utm_platen' in search_surfaces(layout, live, {}, (.9, .9), 101.)
    live['timestamp'] = 103.
    assert 'utm_platen' not in search_surfaces(layout, live, {}, (.9, .9), 103.)
    preview = search_surfaces(layout, live, {}, (.9, .9), 103., allow_retained_utm=True)
    assert preview['utm_platen'].retained_gap


def test_rgb_connectivity_survives_a_gap_in_aligned_depth():
    intr = SimpleNamespace(fx=250., fy=250., ppx=80., ppy=60.,
                           width=160, height=120, coeffs=[0.]*5)
    camera = pose(z=1.)
    camera[:3,:3] = np.diag([1.,-1.,-1.])
    grid = CameraGrid(intr)
    rgb = np.zeros((120,160,3), np.uint8)
    rgb[50:70,70:90,0] = 200
    depth = np.full((120,160), 970, np.uint16)
    depth[50:70,79:81] = 0
    cloud = grid.red_points(rgb, depth, .001, camera).specimen(Surface(pose(), (.30,.30)))
    assert len(cloud) == 360
    assert np.isclose(np.median(cloud, axis=0)[2], .03)
