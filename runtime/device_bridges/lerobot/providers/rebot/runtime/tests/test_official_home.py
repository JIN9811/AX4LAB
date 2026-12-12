from pathlib import Path
import xml.etree.ElementTree as E
from rebot_vr_mock.model import build_model


def test_home_is_copied_from_official_srdf_without_replacing_ready():
    vendor = Path(__file__).parents[1] / 'src/rebot_vr_mock/vendor'
    original = E.parse(vendor / 'single_rs.srdf').getroot()
    expected = {j.get('name'): float(j.get('value')) for j in original.find("group_state[@name='home']")}
    _, srdf = build_model(vendor)
    sem = E.fromstring(srdf)
    for side in ('left', 'right'):
        home = sem.find(f"group_state[@name='home'][@group='{side}_arm']")
        assert home is not None, 'Official home is missing'
        assert {j.get('name'): float(j.get('value')) for j in home} == {side+'_'+k: v for k, v in expected.items()}
        ready = sem.find(f"group_state[@name='seeed_demo'][@group='{side}_arm']")
        assert ready is not None


def test_default_startup_positions_equal_official_home():
    vendor = Path(__file__).parents[1] / 'src/rebot_vr_mock/vendor'
    root = E.fromstring(build_model(vendor)[0])
    official = E.parse(vendor/'single_rs.srdf').getroot().find("group_state[@name='home']")
    for side in ('left', 'right'):
        for joint in official:
            actual = root.find(f"ros2_control/joint[@name='{side}_{joint.get('name')}']/state_interface[@name='position']/param[@name='initial_value']")
            assert float(actual.text) == float(joint.get('value'))
