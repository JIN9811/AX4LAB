import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agents.equipment import qm100t_cycle as qm
from Pyautogui_server_for_window.bridge import windows_pyautogui_bridge_server as worker


def snapshot():
    return {'session_id': 'worker:window:process', 'controls': [
        {'rect': [200, 797, 191, 28], 'text': '0.0', 'visible': True},
        {'rect': [665, 797, 207, 28], 'text': '0.00', 'visible': True},
        {'rect': [1723, 517, 177, 22], 'text': '314.46', 'visible': True},
        {'rect': [1194, 250, 218, 22], 'text': 'E-test', 'visible': True},
        {'rect': [1194, 307, 218, 22], 'text': '0', 'visible': True},
        {'rect': [407, 796, 32, 35], 'text': 'kgf', 'visible': True},
        {'rect': [891, 796, 38, 35], 'text': 'mm', 'visible': True},
        {'rect': [1675, 650, 100, 23], 'text': '2000kgf', 'checked': True, 'visible': True},
    ]}


def test_native_measurement_reads_numeric_fields_and_checked_range_without_inputs(monkeypatch):
    monkeypatch.setattr(worker, '_qm100t_native_snapshot', snapshot, raising=False)
    result = worker._qm100t_measurement()
    assert result['ok']
    m = result['measurement']
    assert m['source'] == 'windows_native'
    assert m['values'] == {'load': 0., 'disp1': 0., 'disp2': 314.46, 'load_range': 2000}
    assert m['identity'] == {'test_no': 'E-test', 'sample_no': '0'}
    assert m['session_id'] == 'worker:window:process'


@pytest.mark.parametrize('fault', ['nan', 'missing', 'duplicate', 'wrong_unit', 'window_changed'])
def test_native_measurement_rejects_ambiguous_or_invalid_readback(monkeypatch, fault):
    data = snapshot()
    if fault == 'nan': data['controls'][0]['text'] = 'NaN'
    if fault == 'missing': data['controls'].pop(2)
    if fault == 'duplicate': data['controls'].append(deepcopy(data['controls'][0]))
    if fault == 'wrong_unit': data['controls'][5]['text'] = 'N'
    def read():
        if fault == 'window_changed': raise ValueError('window_changed')
        return data
    monkeypatch.setattr(worker, '_qm100t_native_snapshot', read, raising=False)
    assert not worker._qm100t_measurement()['ok']


def test_range_hidden_does_not_interrupt_meter_reads_but_cannot_authorize_start(monkeypatch):
    data = snapshot()
    data['controls'][-1]['checked'] = False
    monkeypatch.setattr(worker, '_qm100t_native_snapshot', lambda: data, raising=False)
    monkeypatch.setattr(worker, '_qm100t_visual_range', lambda controls: None, raising=False)
    result = worker._qm100t_measurement()
    assert result['ok']
    c = object.__new__(qm.Cycle)
    c.values = {'load_range_kgf': '2000'}
    with pytest.raises(ValueError, match='range'):
        c.check_range(result['measurement'])


def test_radio_readback_rejects_occlusion_and_finds_checked_center():
    from PIL import Image
    im = Image.new('RGB', (13, 13), 'white')
    for x, y in [(0, 6), (11, 6), (6, 0), (6, 11)]: im.putpixel((x, y), (128, 128, 128))
    assert worker._qm100t_radio_state(im, 6, 6) is False
    for x in range(5, 8):
        for y in range(5, 8): im.putpixel((x, y), (0, 0, 0))
    assert worker._qm100t_radio_state(im, 6, 6) is True
    assert worker._qm100t_radio_state(Image.new('RGB', (13, 13), 'black'), 6, 6) is None


def native_measurement():
    return {'ok': True, 'measurement': {'source': 'windows_native', 'session_id': 'worker:window:process',
        'valid': True, 'received_at': qm.time.time(), 'values': {'load': 0., 'disp1': 0., 'disp2': 314.46},
        'units': {'load': 'kgf', 'disp1': 'mm', 'disp2': 'mm'}}}


@pytest.mark.asyncio
async def test_windows_reader_never_touches_auxiliary_serial_and_does_not_block_event_loop():
    import threading
    entered, release = threading.Event(), threading.Event()
    cycle = object.__new__(qm.Cycle)
    cycle.session = None
    class ForbiddenSerial:
        def status(self, *args): pytest.fail('Auxiliary serial must not gate Windows measurement')
        latest = status
    cycle.owner = ForbiddenSerial()
    def read():
        entered.set()
        assert release.wait(2)
        return native_measurement()
    cycle.reader = read
    task = asyncio.create_task(cycle.read())
    try:
        for _ in range(30):
            if entered.is_set(): break
            await asyncio.sleep(.01)
        assert entered.is_set()
        assert not task.done()
    finally:
        release.set()
    assert (await task)['values']['disp2'] == 314.46


@pytest.mark.asyncio
@pytest.mark.parametrize('fault', ['stale', 'changed_session', 'failed', 'wrong_source', 'invalid', 'nonfinite', 'wrong_unit'])
async def test_windows_reader_still_rejects_unusable_primary_measurements(fault):
    result = native_measurement()
    m = result['measurement']
    if fault == 'stale': m['received_at'] -= 3
    if fault == 'changed_session': m['session_id'] = 'another-window'
    if fault == 'failed': result['ok'] = False
    if fault == 'wrong_source': m['source'] = 'serial'
    if fault == 'invalid': m['valid'] = False
    if fault == 'nonfinite': m['values']['disp2'] = float('nan')
    if fault == 'wrong_unit': m['units']['disp2'] = 'in'
    cycle = object.__new__(qm.Cycle)
    cycle.session = 'worker:window:process'
    cycle.reader = lambda: result
    with pytest.raises(ValueError):
        await cycle.read()


@pytest.mark.parametrize('second_worker', ['same-worker', 'another-worker'])
def test_qm_preflight_pins_measurement_to_the_worker_used_by_all_skills(tmp_path, monkeypatch, second_worker):
    from agents.equipment import agent as module
    monkeypatch.setattr(module.EquipmentProfileRegistry, 'default',
                        lambda: SimpleNamespace(get=lambda _: SimpleNamespace(equipment_module="qm100t")))
    monkeypatch.setattr(module.EquipmentSkillRegistry, 'get', lambda self, key, version: {
        'manifest': {'lifecycle': 'deployed', 'target_profile': qm.PROFILE,
                     'deployment': {'bridge_id': 'same-worker' if key == 'first' else second_worker}}})
    result = module.LabEquipmentAgent._preflight_skill_flow_resources(profile_id=qm.PROFILE,
        blocks=[{'id': key, 'skill': {'skill_id': key, 'skill_version': '1'}} for key in ['first', 'second']],
        registry_root=str(tmp_path))
    assert result['ok'] is (second_worker == 'same-worker')
    if result['ok']:
        assert result['bridge_id'] == 'same-worker'
