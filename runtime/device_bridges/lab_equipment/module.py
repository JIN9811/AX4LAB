"""Code-owned declaration; discovery performs no device access."""
import json
from device_bridges.module_contract import BridgeModule

MODULE = BridgeModule('lab_equipment', '1.0.0', json.dumps({
    'label': 'Lab Equipment Bridge', 'root': 'device_bridges/lab_equipment',
    'registration': 'device_bridges.lab_equipment.host.install_lab_equipment_bridge',
    'runtime_bridge_ids': ['windows_pyautogui_bridge'],
    'contract': 'ax4lab.lab_equipment_bridge.v1',
    'equipment_modules': ['qm100t', 'shimadzu_trapezium'],
    'tools': [f'equipment.lab_bridge.{name}' for name in
              ('capabilities', 'validate_parameters', 'status', 'measurement', 'result')],
    'resources': ['equipment.lab_bridge'],
    'apis': ['/api/equipment/bridge/modules', '/api/equipment/profiles/{profile_id}/bridge'],
    'ui': {'workspace': '/equipment/windows', 'api': '/api/equipment/bridge/modules'},
    'storage': {'results': 'memory/equipment_runtime/lab_bridge_results/'},
    'documentation': 'device_bridges/lab_equipment/README.md',
}, allow_nan=False))
