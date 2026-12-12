import json
from concurrent.futures import ThreadPoolExecutor
import xml.etree.ElementTree as E
import numpy as np
import pytest
from rebot_vr_mock.gripper_assets import AssetConfig, parts, collision_mesh, managed_model
from rebot_vr_mock.model import build_model
from rebot_vr_mock.workcell import data_root


def test_persistence_and_independent_concurrent_arms(tmp_path):
    path=tmp_path/'grippers.json'
    store=AssetConfig(path)
    assert store.read()['arms']=={'left':'hard','right':'hard'}
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda arm:AssetConfig(path).select(arm,'soft'),['left','right']))
    assert AssetConfig(path).read()['arms']=={'left':'soft','right':'soft'}
    store.select('left','hard')
    assert store.read()['arms']=={'left':'hard','right':'soft'}


@pytest.mark.parametrize('arm,asset',[('both','soft'),('left','other'),('../x','hard'),('right',False)])
def test_invalid_selection_does_not_write(tmp_path,arm,asset):
    path=tmp_path/'grippers.json'
    with pytest.raises(ValueError):AssetConfig(path).select(arm,asset)
    assert not path.exists()


def test_corrupt_config_is_not_silently_overwritten(tmp_path):
    path=tmp_path/'grippers.json';path.write_text('{bad')
    with pytest.raises(ValueError):AssetConfig(path).select('left','soft')
    assert path.read_text()=='{bad'


def test_managed_model_keeps_all_joint_and_tcp_definitions():
    urdf,_=build_model(data_root()/'vendor');root=E.fromstring(urdf)
    before=[E.tostring(j) for j in root.findall('joint')]
    managed_model(root)
    assert before==[E.tostring(j) for j in root.findall('joint')]
    for arm in ('left','right'):
        for jaw in ('left','right'):
            link=root.find(f"link[@name='{arm}_gripper_{jaw}']")
            assert len(link.findall('visual'))==1
            assert link.find('visual/geometry/mesh').get('filename').endswith(f'cnc_{jaw}.STL')
            assert link.find('collision/geometry/mesh').get('filename').endswith(f'cnc_{jaw}.STL')


def test_assets_meter_scale_and_jaw_mirroring():
    for kind in ('soft','hard'):
        for jaw in ('left','right'):
            v,t=collision_mesh(kind,jaw)
            assert len(v)>0 and len(t)>0 and np.isfinite(v).all()
            assert np.max(np.abs(v))<.15
            assert t.min()>=0 and t.max()<len(v)
        a,_=collision_mesh(kind,'left');b,_=collision_mesh(kind,'right')
        np.testing.assert_allclose(np.sort(a@np.diag([-1,-1,1]),axis=0),np.sort(b,axis=0),atol=5e-5)
    assert len(parts('soft','left'))==2
    assert len(parts('hard','left'))==1


def test_reorientation_contact_policy_keeps_original_finger_only_exclusions():
    from rebot_vr_mock.gripper_assets import contact_names
    names=contact_names(['left'],fingers_only=True)
    assert set(names)=={'left_gripper_left','left_gripper_right','left_gripper_left_asset','left_gripper_right_asset'}


def test_payload_operations_preserve_tooling_but_do_not_hide_other_payloads():
    from types import SimpleNamespace as N
    from rebot_vr_mock.gripper_assets import ASSET_IDS,payload_attachments,replace_payload
    assets=[N(object=N(id=n))for n in ASSET_IDS];old=N(object=N(id='sample'));new=N(object=N(id='other'))
    state=N(attached_collision_objects=assets+[old])
    assert payload_attachments(state)==[old]
    replace_payload(state,[new])
    assert payload_attachments(state)==[new]
    assert all(a in state.attached_collision_objects for a in assets)
