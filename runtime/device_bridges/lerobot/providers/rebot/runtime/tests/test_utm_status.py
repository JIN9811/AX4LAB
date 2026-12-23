"""Host diagnostics against fake GET responses and a temporary scene only."""
import json
from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import grasp_search_cli as cli
from rebot_vr_mock.utm_live import UTMSerialClient


@pytest.fixture
def report(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'ROOT', tmp_path)
    monkeypatch.setattr(sys, 'argv', ['rebot-grasp', 'utm-status'])
    monkeypatch.setattr(UTMSerialClient, '_post_session', lambda *_: pytest.fail('unexpected POST'))
    state = tmp_path / '.runtime/utm-live/domain-73.json'
    scene = tmp_path / '.runtime/workcell-scene/live.json'
    state.parent.mkdir(parents=True)
    scene.parent.mkdir(parents=True)

    def run(*, offline=False, mode='serial', cache_age=0, sample_age=0, **changes):
        now = time.time()
        saved = dict(schema=1, mode=mode, gap_mm=83., references={'qm': [500., 110.]})
        state.write_text(json.dumps(saved))
        utm = dict(profile_id='qm', mode='serial', gap_source='serial', applied=True,
                   gap_mm=100., requested_gap_mm=100., serial_connected=True, serial_received_at=now)
        utm.update(changes)
        if cache_age is not None:
            scene.write_text(json.dumps(dict(timestamp=now-cache_age, utm=utm)))

        def get(self, path):
            if offline:
                raise OSError('API unavailable')
            if path == '/api/serial/profiles':
                return {'profiles': [{'id': 'qm', 'module_id': 'qm_indicator'}]}
            assert path == '/api/serial/profiles/qm/latest'
            return dict(state='connected', stale=False, age_s=.1,
                        measurement=dict(valid=True, checksum_valid=True, received_at=now-sample_age,
                                         values={'disp2': -510.}, units={'disp2': 'mm'}))

        monkeypatch.setattr(UTMSerialClient, '_get_json', get)
        cli.main()
        assert json.loads(state.read_text()) == saved
        return json.loads(capsys.readouterr().out)

    return run


def test_stale_scene_is_not_serial_disconnection(report):
    result = report(cache_age=60, gap_mm=83., serial_connected=False, serial_received_at=None)
    assert result['serial']['measurement_fresh']
    assert result['serial']['disp2_mm'] == -510.
    assert result['serial']['gap_mm'] == 100.
    assert not result['moveit_scene']['cache_fresh']
    assert result['moveit_scene']['gap_mm'] == 83.
    assert result['comparison'] == 'stale_scene'


@pytest.mark.parametrize('options', [{'offline': True}, {'sample_age': 10}])
def test_fresh_scene_cannot_substitute_for_missing_live_measurement(report, options):
    result = report(**options)
    assert result['moveit_scene']['cache_fresh']
    assert not result['serial']['measurement_fresh']
    assert result['serial']['gap_mm'] is None
    assert result['comparison'] == 'no_live_measurement'


@pytest.mark.parametrize('options, expected', [
    ({}, 'same_gap'), ({'mode': 'manual'}, 'manual'),
    ({'profile_id': 'other'}, 'profile_mismatch'), ({'gap_mm': 95.}, 'gap_mismatch'),
    ({'serial_received_at': 1.}, 'retained_scene_gap'), ({'applied': False}, 'unapplied'),
    ({'requested_gap_mm': 105.}, 'pending_scene_gap'), ({'cache_age': None}, 'missing_scene'),
    ({'mode': 'invalid'}, 'no_live_gap'),
])
def test_compare_only_fresh_applied_serial_gaps(report, options, expected):
    result = report(**options)
    assert result['comparison'] == expected
    if expected in ('manual', 'no_live_gap'):
        assert result['serial']['measurement_fresh'] and result['serial']['gap_mm'] is None
