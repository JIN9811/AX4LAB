import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def test_gap_contact_and_fixed_lower_datum():
    from model import UTM
    m = UTM(ROOT / 'parameters.json')
    lower = m.pose(0)['lower_surface_z']
    assert lower == pytest.approx(.645)
    for q in [0, .0256, .110, .450, .740]:
        p = m.pose(q)
        assert p['lower_surface_z'] == lower
        assert p['upper_surface_z'] - lower == pytest.approx(q)
        assert p['crosshead_bottom_z'] - p['upper_surface_z'] == pytest.approx(m.upper_stack)
        assert p['upper_adapter_top_z'] <= m.fixed_top_adapter_bottom - .030 + 1e-9
        assert p['bellows_lower_height'] > 0 and p['bellows_upper_height'] > 0


@pytest.mark.parametrize('q', [-.001, .755, float('nan'), float('inf')])
def test_invalid_gap_rejected(q):
    from model import UTM
    m = UTM(ROOT / 'parameters.json')
    with pytest.raises(ValueError):
        m.pose(q)


def test_meshes_preserve_hierarchy_and_contact_faces():
    from model import UTM
    m = UTM(ROOT / 'parameters.json')
    parts = m.build_parts()
    by_name = {p.name: p for p in parts}
    low, up = by_name['LowerPlaten'], by_name['UpperPlaten']
    assert low.group == 'Fixed'
    assert up.group == 'Crosshead'
    assert low.v[:, 2].max() == pytest.approx(.645)
    assert up.v[:, 2].min() == pytest.approx(0)
    assert by_name['LoadCellBody'].group == 'Crosshead'
    for p in parts:
        import re
        assert re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', p.name), p.name
        assert np.isfinite(p.v).all(), p.name
        assert p.f.min() >= 0 and p.f.max() < len(p.v), p.name
        tri = p.v[p.f]
        assert (np.linalg.norm(np.cross(tri[:, 1]-tri[:, 0],tri[:, 2]-tri[:, 0]),axis=1) > 1e-12).all(), p.name


def test_exported_urdf_contact_and_asset_paths():
    import xml.etree.ElementTree as ET
    from model import UTM
    p = ROOT / 'exports' / 'utm.urdf'
    assert p.exists(), 'Run build.py first'
    root = ET.parse(p).getroot()
    joints = root.findall('joint')
    active = [j for j in joints if j.attrib['type'] != 'fixed']
    assert len(active) == 1
    j = active[0]
    assert j.attrib['type'] == 'prismatic'
    assert j.find('axis').attrib['xyz'] == '0 0 1'
    assert float(j.find('limit').attrib['upper']) == pytest.approx(.740)
    assert float(j.find('origin').attrib['xyz'].split()[2]) == pytest.approx(.645)
    for mesh in root.findall('.//mesh'):
        assert (p.parent / mesh.attrib['filename']).is_file()


def test_usd_gap_and_joint():
    from pxr import Usd, UsdGeom, UsdPhysics
    path = ROOT / 'exports' / 'utm.usda'
    assert path.exists(), 'Run build.py first'
    s = Usd.Stage.Open(str(path))
    assert UsdGeom.GetStageMetersPerUnit(s) == 1.0
    assert UsdGeom.GetStageUpAxis(s) == 'Z'
    j = UsdPhysics.PrismaticJoint(s.GetPrimAtPath('/UTM/CrossheadJoint'))
    assert j.GetAxisAttr().Get() == 'Z'
    assert j.GetUpperLimitAttr().Get() == pytest.approx(.740)
    for prim in s.Traverse():
        if prim.GetAttribute('info:id').Get() == 'UsdPrimvarReader_float2':
            assert str(prim.GetAttribute('inputs:varname').GetTypeName()) == 'string'
    for name, expected in [('LowerContact', .645), ('UpperContact', .675)]:
        prim = s.GetPrimAtPath('/UTM/Frames/' + name) if name == 'LowerContact' else s.GetPrimAtPath('/UTM/Crosshead/' + name)
        assert prim.IsValid()
        position = UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation()
        assert position[2] == pytest.approx(expected)
        assert position[1] == pytest.approx(-.095)


def test_indicator_standoff_and_rear_loadcell_label():
    from model import UTM
    m=UTM(ROOT/'parameters.json');parts={p.name:p for p in m.build_parts()}
    # The photo arm rises in two stages: long inner link, short outer link.
    # Mount and panel share depth; their heights follow the rising linkage.
    assert parts['IndicatorCase'].v[:,0].min() > m.d['frame_width']/2
    assert parts['IndicatorCase'].v[:,1].min() > parts['RightColumn'].v[:,1].min()
    panel=parts['IndicatorCase'].collision['center']
    mount=parts['IndicatorWallMount'].collision['center']
    assert panel[1] == pytest.approx(mount[1])
    layout=m.indicator_layout()
    assert mount[2] < layout['elbow_z'] < layout['elbow_upper_z'] < panel[2]
    # Separate coaxial knuckles: first link enters the lower one, second leaves
    # the upper one; the wall end has its own swivel instead of a bare shoe.
    lower,upper=parts['IndicatorElbowLower'],parts['IndicatorElbowUpper']
    np.testing.assert_allclose(lower.collision['center'][:2],upper.collision['center'][:2])
    assert lower.v[:,2].max() < upper.v[:,2].min()
    assert lower.v[:,2].min() < layout['elbow_z'] < lower.v[:,2].max()
    assert upper.v[:,2].min() < layout['elbow_upper_z'] < upper.v[:,2].max()
    np.testing.assert_allclose(parts['IndicatorWallPivot'].collision['center'],
                               [layout['mount_x'],layout['mount_y'],layout['mount_z']])
    wrist=parts['IndicatorWristPivot']
    assert wrist.v[:,2].min() < panel[2] < wrist.v[:,2].max()
    assert wrist.collision['center'][:2] == pytest.approx([layout['x'],layout['tip_y']])
    assert parts['IndicatorTiltJoint'].collision['rpy'][1] == pytest.approx(np.pi/2)
    assert 'IndicatorTiltYokeLeft' in parts and 'IndicatorTiltYokeRight' in parts
    assert parts['IndicatorArmInner'].collision['length'] == pytest.approx(.115)
    assert parts['IndicatorArmOuter'].collision['length'] == pytest.approx(.070)
    # The elbow must fold back toward the panel, not form one nearly straight
    # bar. Photo30608/30609 constrain the panel independently of the arm pose.
    inner=parts['IndicatorArmInner'].collision['rpy'][2]
    outer=parts['IndicatorArmOuter'].collision['rpy'][2]
    assert inner > 0 > outer
    assert np.degrees(inner-outer) > 35
    np.testing.assert_allclose(np.ptp(parts['IndicatorCase'].v,axis=0),[.180,.060,.260],atol=1e-7)
    assert parts['IndicatorRearBracket'].v[:,1].max() > parts['IndicatorCase'].v[:,1].max()
    assert parts['LoadCellLabel'].v[:,1].min() > m.d['frame_y_offset'] + m.d['loadcell_diameter']/2
    tri=parts['LoadCellLabel'].v[parts['LoadCellLabel'].f[0]]
    assert np.cross(tri[1]-tri[0],tri[2]-tri[0])[1] > 0
    assert parts['LoadCellNameplateRim'].v[:,1].max() < parts['LoadCellLabel'].v[:,1].min()
    for name in ('IndicatorTiltJoint',):
        p=parts[name]
        np.testing.assert_allclose(p.collision['center'],(p.v.min(0)+p.v.max(0))/2,atol=1e-7)


def test_frame_is_forward_of_cabinet_center_and_load_axis_follows():
    from model import UTM
    m=UTM(ROOT/'parameters.json'); parts={p.name:p for p in m.build_parts()}
    # User's front margin / column depth / rear margin: approximately 12 / 32 / 31 cm.
    assert m.d['body_depth'] == pytest.approx(.750)
    assert np.ptp(parts['BaseDeck'].v[:,0]) == pytest.approx(.920)
    assert parts['BaseDeck'].v[:,2].max() == pytest.approx(.531)
    left,right=parts['LeftColumn'],parts['RightColumn']
    np.testing.assert_allclose([left.v[:,0].min(),left.v[:,0].max(),right.v[:,0].min(),right.v[:,0].max()],[-.441,-.236,.236,.441],atol=1e-7)
    assert left.v[:,0].min()-parts['BaseDeck'].v[:,0].min() == pytest.approx(.019)
    assert parts['BaseDeck'].v[:,0].max()-right.v[:,0].max() == pytest.approx(.019)
    groups=m.groups(m.default_gap)
    world=np.concatenate([p.v*np.array(groups[p.group]['scale'])+np.array(groups[p.group]['translation']) for p in parts.values()])
    assert world[:,2].min() == pytest.approx(0)
    assert world[:,2].max() == pytest.approx(1.910)
    for name in ('LeftColumn','RightColumn','TopBeam','CrossheadBeam'):
        p=parts[name]
        assert (p.v[:,1].min()+p.v[:,1].max())/2 == pytest.approx(-.095)
        assert np.ptp(p.v[:,1]) == pytest.approx(.320)
    column=parts['RightColumn']
    assert column.v[:,1].min()+m.d['body_depth']/2 == pytest.approx(.120)
    assert m.d['body_depth']/2-column.v[:,1].max() == pytest.approx(.310)
    for name in ('LowerPlaten','UpperPlaten','LoadCellBody','CrossheadAdapter','TopAdapterSocket'):
        p=parts[name]
        assert (p.v[:,1].min()+p.v[:,1].max())/2 == pytest.approx(-.095)


def test_upper_fixture_dimensions_are_independent_and_keep_contact_datum(tmp_path):
    # Regression: changing an upper platen must not silently resize the lower one
    # or leave the load cell/beam at the former stack height.
    import json
    from model import UTM
    params=json.loads((ROOT/'parameters.json').read_text())
    params['dimensions']['upper_platen_diameter']={'value':170}
    params['dimensions']['upper_platen_thickness']={'value':28}
    params['dimensions']['upper_collar_height']={'value':26}
    params['dimensions']['upper_shaft_height']={'value':72}
    params['preview']['max_gap_mm']=600
    path=tmp_path/'parameters.json';path.write_text(json.dumps(params))
    m=UTM(path);p={p.name:p for p in m.build_parts()}
    assert np.ptp(p['UpperPlaten'].v[:,0])==pytest.approx(.170)
    assert np.ptp(p['UpperPlaten'].v[:,2])==pytest.approx(.028)
    assert np.ptp(p['LowerPlaten'].v[:,0])==pytest.approx(.148)
    assert p['UpperPlaten'].v[:,2].min()==pytest.approx(0)
    assert p['UpperCollar'].v[:,2].min()==pytest.approx(.028)
    assert p['UpperCollar'].v[:,2].max()==pytest.approx(.054)
    assert p['UpperShaft'].v[:,2].min()==pytest.approx(.054)
    assert p['UpperShaft'].v[:,2].max()==pytest.approx(.126)
    assert p['LoadCellBody'].v[:,2].max()==pytest.approx(p['CrossheadBeam'].v[:,2].min())


def test_black_top_plate_covers_columns_and_centre_beam():
    from model import UTM
    m=UTM(ROOT/'parameters.json');p={p.name:p for p in m.build_parts()}
    left,right,beam,plate=p['LeftColumn'],p['RightColumn'],p['TopBeam'],p['TopPlate']
    assert left.v[:,2].max()==pytest.approx(plate.v[:,2].min())
    assert right.v[:,2].max()==pytest.approx(plate.v[:,2].min())
    assert beam.v[:,0].min()==pytest.approx(left.v[:,0].max())
    assert beam.v[:,0].max()==pytest.approx(right.v[:,0].min())
    assert beam.v[:,2].max()==pytest.approx(plate.v[:,2].min())
    assert plate.v[:,0].min()==pytest.approx(left.v[:,0].min())
    assert plate.v[:,0].max()==pytest.approx(right.v[:,0].max())
    assert np.ptp(plate.v[:,1])==pytest.approx(m.d['column_depth'])
    assert plate.v[:,2].max()==pytest.approx(m.frame_top)
    assert plate.color==beam.color
