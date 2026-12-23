"""Check physical placement against mesh bounds, not base-center spacing."""
import struct
import xml.etree.ElementTree as E
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from rebot_vr_mock.model import build_model, demo_positions

VENDOR = Path(__file__).parents[1]/'src/rebot_vr_mock/vendor'


def transform(origin):
    t=np.eye(4)
    t[:3,3]=np.fromstring(origin.get('xyz','0 0 0'),sep=' ')
    t[:3,:3]=Rotation.from_euler('xyz',np.fromstring(origin.get('rpy','0 0 0'),sep=' ')).as_matrix()
    return t


def test_table_top_is_zero_with_photo_25mm_wood_and_collision_geometry():
    root=E.fromstring(build_model(VENDOR)[0])
    table=root.find("link[@name='table_top']")
    assert table is not None
    for kind in ('visual','collision'):
        element=table.find(kind)
        assert np.allclose(np.fromstring(element.find('geometry/box').get('size'),sep=' '),[.9,.9,.025])
        assert np.allclose(transform(element.find('origin'))[:3,3],[.45,0,-.0125])


def test_photo_underframe_and_floor_preserve_robot_mount_datum():
    root=E.fromstring(build_model(VENDOR)[0])
    frame=root.find("link[@name='table_underframe']")
    assert frame is not None
    names={c.get('name') for c in frame.findall('collision')}
    assert {'leg_0','leg_1','leg_2','leg_3','lower_shelf'} <= names
    assert len([n for n in names if n.startswith('rail_')]) == 8
    assert len([n for n in names if n.startswith('wheel_')]) == 4
    # The frame fills the tabletop footprint; only shelf corners clear the legs.
    for kind in ('visual','collision'):
        legs=[c for c in frame.findall(kind) if c.get('name') in {f'leg_{i}' for i in range(4)}]
        bounds=[]
        for leg in legs:
            center=transform(leg.find('origin'))[:3,3]
            size=np.fromstring(leg.find('geometry/box').get('size'),sep=' ')
            bounds.extend([center-size/2,center+size/2])
        assert np.allclose(np.min(bounds,axis=0)[:2],[0,-.45])
        assert np.allclose(np.max(bounds,axis=0)[:2],[.9,.45])
    floor=root.find("link[@name='workcell_floor']/collision")
    origin=np.fromstring(floor.find('origin').get('xyz'),sep=' ')
    size=np.fromstring(floor.find('geometry/box').get('size'),sep=' ')
    assert abs(origin[2]+size[2]/2+.565) < 1e-9
    for side in ('left','right'):
        assert transform(root.find(f"joint[@name='{side}_mount']/origin"))[2,3] == .056922095885517096


def test_robot_base_clearance_and_ready_tcps_face_inward_on_outward_stands():
    root=E.fromstring(build_model(VENDOR)[0])
    data=(VENDOR/'RS/meshes/shared/base_link.STL').read_bytes()
    count=struct.unpack_from('<I',data,80)[0]
    points=np.array([struct.unpack_from('<9f',data,84+i*50+12) for i in range(count)]).reshape(-1,3)
    for side,sign in [('left',1),('right',-1)]:
        mount=transform(root.find(f"joint[@name='{side}_mount']/origin"))
        world=points@mount[:3,:3].T+mount[:3,3]
        # Placement now uses stand bottom edges (test_robot45_mount), not the
        # raised robot base. The latter can project beyond the tabletop edge.
        assert abs(world[:,0].min()-.085)<1e-7
        assert world[:,2].min()>0
        poses={f'{side}_base_link':mount}
        values={f'{side}_joint{i}':v for i,v in enumerate(demo_positions(Path(__file__).resolve().parents[1]/'src/rebot_vr_mock/vendor'),1)}
        remaining=list(root.findall('joint'))
        while remaining:
            pending=[]
            for j in remaining:
                parent=j.find('parent').get('link')
                if parent not in poses:
                    pending.append(j); continue
                origin=j.find('origin')
                t=transform(origin) if origin is not None else np.eye(4)
                if j.get('type')=='revolute':
                    axis=np.fromstring(j.find('axis').get('xyz'),sep=' ')
                    t[:3,:3]=t[:3,:3]@Rotation.from_rotvec(axis*values.get(j.get('name'),0)).as_matrix()
                poses[j.find('child').get('link')]=poses[parent]@t
            if len(pending)==len(remaining): break
            remaining=pending
        delta=poses[f'{side}_tcp'][:3,3]-mount[:3,3]
        assert sign*delta[1]<-.1, (side,delta)


def test_table_collision_exclusions_only_allow_fixed_base_contacts():
    sem=E.fromstring(build_model(VENDOR)[1])
    pairs=[{c.get('link1'),c.get('link2')} for c in sem.findall('disable_collisions') if 'table_top' in (c.get('link1'),c.get('link2'))]
    assert {frozenset(p) for p in pairs}=={
        frozenset(('table_top','table_underframe')),
        *(frozenset(('table_top',side+suffix)) for side in ('left','right') for suffix in ('_base_link','_robot45_support')),
    }
