import copy
import json
from pathlib import Path
import numpy as np
import pytest

ROOT=Path(__file__).resolve().parents[1]


def test_utm_scene_default_gap_and_floor_datum():
    from rebot_vr_mock.utm_scene import UTMSceneModel
    model=UTMSceneModel()
    transforms=model.transforms(30)
    assert len(transforms)==6
    # Gap is physical compression contact separation; tabletop is world Z=0.
    p=model.contact_points(30)
    assert p['lower'][2] == pytest.approx(.085)
    assert model.contact_points(model.gap_mm)['upper'][2] == pytest.approx(.452)
    assert p['upper'][2]-p['lower'][2] == pytest.approx(.030)
    assert model.contact_points(0)['upper']==pytest.approx(p['lower'])
    assert model.contact_points(450)['upper'][2]-p['lower'][2]==pytest.approx(.450)
    for bad in [None, '30', -1, 741, float('nan'), float('inf')]:
        with pytest.raises(ValueError): model.transforms(bad)


def test_utm_mesh_assets_and_collision_follow_same_pose():
    from rebot_vr_mock.utm_scene import UTMSceneModel
    model=UTMSceneModel()
    for group, transform in model.transforms(30).items():
        assert model.visual_path(group).is_file()
        vertices, triangles=model.collision_mesh(group,30)
        assert vertices.ndim==2 and vertices.shape[1]==3
        assert triangles.min()>=0 and triangles.max()<len(vertices)
        assert np.isfinite(vertices).all()
    fixed0=model.collision_mesh('Fixed',0)[0]
    assert np.allclose(fixed0,model.collision_mesh('Fixed',450)[0])
    a=model.collision_mesh('Crosshead',30)[0]
    b=model.collision_mesh('Crosshead',130)[0]
    assert np.allclose(b-a,[0,0,.1])


def test_utm_launch_and_rviz_integration():
    root=ROOT/'src/rebot_vr_mock'
    for name in ['mock','observe','grasp_planning','hardware_vr']:
        assert "executable='utm_scene'" in (root/'launch'/f'{name}.launch.py').read_text()
    for name in ['physical_planning','reorient_virtual','object_scan_virtual']:
        assert "executable='utm_scene'" in (ROOT/'tools'/f'{name}.launch.py').read_text()
    for name in ['mock','observe','grasp_planning','physical-output','hardware']:
        assert '/utm/interactive' in (root/'config'/f'{name}.rviz').read_text()
        if name in ('mock','physical-output'):
            assert 'Class: rebot_rviz_controls/Interact\n' in (root/'config'/f'{name}.rviz').read_text()
    for name in ['planning','grasp-search']:
        assert '/utm/interactive' in (ROOT/'config'/f'{name}.rviz').read_text()
