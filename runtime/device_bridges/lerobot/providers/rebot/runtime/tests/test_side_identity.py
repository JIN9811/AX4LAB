"""Renaming must preserve controller -> physical adapter and mounting geometry."""
import json
from pathlib import Path
from math import pi
from rebot_vr_mock.side_identity import ADAPTER_SERIALS, CONTROLLER_TO_ARM, SIDE_SCHEMA
from rebot_vr_mock.model import MOUNTS


def test_renaming_keeps_each_hand_on_its_existing_physical_arm():
    assert ADAPTER_SERIALS[CONTROLLER_TO_ARM['left']]=='0044003E4646570E20323433'
    assert ADAPTER_SERIALS[CONTROLLER_TO_ARM['right']]=='002A00174346570220333833'
    assert MOUNTS['left']==((.185,.26307790466239195,.056922095885517096),-pi/2)
    assert MOUNTS['right']==((.185,-.26307790466239195,.056922095885517096),pi/2)


def test_camera_labels_follow_new_arm_names():
    cfg=json.loads((Path(__file__).parents[1]/'config/media.json').read_text())
    assert cfg['side_schema']==SIDE_SCHEMA
    assert cfg['cameras']['left_wrist']['serial_number_or_name']=='262622274935'
    assert cfg['cameras']['right_wrist']['serial_number_or_name']=='262422272015'
