import xml.etree.ElementTree as E
from pathlib import Path
import pytest
from rebot_vr_mock.model import build_model, seed_mock_from_measured


@pytest.mark.parametrize('angle', [-.008, -.1, -.8])
def test_measured_start_preserves_joint_values_and_clips_only_virtual_limit_overrun(angle):
    urdf=build_model(Path(__file__).parents[1]/'src/rebot_vr_mock/vendor')[0]
    raw={side:[.2,angle,.01,.03,-.04,.08,-.1] for side in ('left','right')}
    seeded,adjusted=seed_mock_from_measured(urdf,raw)
    root=E.fromstring(seeded)
    for side in raw:
        for i,expected in enumerate((.2,0.,.01,.03,-.04,.08),1):
            value=root.find(f"ros2_control/joint[@name='{side}_joint{i}']/state_interface[@name='position']/param")
            assert float(value.text)==pytest.approx(expected)
        assert adjusted[f'{side}_joint2']==pytest.approx(-angle)
    assert raw['left'][1]==angle


def test_measured_start_rejects_missing_or_nonfinite_measurements():
    urdf=build_model(Path(__file__).parents[1]/'src/rebot_vr_mock/vendor')[0]
    with pytest.raises(ValueError):seed_mock_from_measured(urdf,{'left':[0.]*7})
    raw={side:[0.,float('nan'),0.,0.,0.,0.,0.] for side in ('left','right')}
    with pytest.raises(ValueError):seed_mock_from_measured(urdf,raw)
