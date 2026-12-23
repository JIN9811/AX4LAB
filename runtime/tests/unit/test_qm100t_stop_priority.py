from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import threading

import pytest

from mcp_tools.tool_registry import ToolRegistry
from device_bridges.windows_pyautogui import tools as equipment


@pytest.mark.parametrize('version', ['0_5_1', '0_5_2', '0_5_3'])
def test_stop_executes_while_the_device_queue_is_waiting_for_monitor(tmp_path, monkeypatch, version):
    entered, release = threading.Event(), threading.Event()
    calls = []
    profile = 'utm_6db4e847e56c439a'
    stop_program = f'qm100t_stop_{version}_segment_001'
    class Bridge:
        def __init__(self, config): self.config = config
        def pin_computer_use_transport(self, payload): return self
        def _bridge_url(self): return "http://qm-worker.invalid:8080"
        def qm100t_measurement(self, payload): return {'ok': True, 'source': 'windows_native'}
        def run(self, payload):
            calls.append(payload['program_id'])
            if payload['program_id'] == 'monitor':
                entered.set()
                assert release.wait(3)
            return {'ok': True}
    monkeypatch.setattr(equipment, 'WindowsPyAutoGUIBridge', Bridge)
    monkeypatch.setattr(equipment.WindowsPyAutoGUIBridgeConfig, 'from_devices_config',
        lambda *a, **kw: SimpleNamespace(equipment_profile_id=profile, registered_programs={}))
    registry = ToolRegistry()
    equipment.register_equipment_tools(registry, repo_root=tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(registry.call, 'equipment.pyautogui.run',
                              {'equipment_profile_id':profile, 'program_id':'monitor'})
        try:
            if not entered.wait(1):
                if pending.done():
                    pytest.fail(f"monitor ended before entering the bridge: {pending.result()}")
                pytest.fail("monitor never entered the queued bridge")
            result = pool.submit(registry.call, 'equipment.pyautogui.qm100t_stop', {
                'equipment_profile_id':profile, 'program_id':stop_program,
                'runtime_mode':'live', 'confirm_execute':True}).result(timeout=.5)
            assert result['ok']
            assert not pending.done()
            measurement = pool.submit(registry.call, 'equipment.pyautogui.qm100t_measurement',
                {'equipment_profile_id': profile}).result(timeout=.5)
            assert measurement['source'] == 'windows_native'
            assert not pending.done()
            for extra in ({'program_id':'qm100t_start_0_5_1_segment_001'}, {'sequence':[{'action':'click','x':1,'y':1}]}, {'confirm_execute':False}):
                denied = registry.call('equipment.pyautogui.qm100t_stop', {
                    'equipment_profile_id':profile, 'program_id':'qm100t_stop_0_5_1_segment_001',
                    'runtime_mode':'live','confirm_execute':True, **extra})
                assert not denied['ok']
            assert calls == ['monitor', stop_program]
        finally:
            release.set()
        assert pending.result(timeout=1)['ok']
