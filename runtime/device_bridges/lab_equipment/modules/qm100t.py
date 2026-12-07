"""QM100T parameter and capability adapter for the common equipment boundary."""
from agents.equipment.qm100t_cycle import PROFILE, TrialParameters, trial_values
from device_bridges.lab_equipment.branches import branch_catalog


class QM100TModule:
    module_id = 'qm100t'
    profile_ids = (PROFILE,)
    measurement_tool = 'equipment.pyautogui.qm100t_measurement'

    def describe(self):
        schema = TrialParameters.model_json_schema()
        schema['properties']['load_range_kgf']['enum'] = [2000, 5000, 10000]
        return {'module_id': self.module_id, 'label': 'QM100T', 'version': '1.0.0',
                'branch_modules': branch_catalog(PROFILE),
                'profile_ids': list(self.profile_ids), 'parameters_schema': schema,
                'parameter_source': 'per_trial', 'csv_source': 'automatic_exact_test_sample_file',
                'capabilities': {'run': True, 'stop': True, 'measurement': True,
                                 'parameters': True, 'result': True},
                'position_presets': {'write_supported': False, 'unit': 'mm',
                    'status': 'future_configuration_api',
                    'roles': {'test_approach': {'preset': 3}, 'robot_clearance': {'preset': 2}},
                    'change_policy': 'idle_only_with_device_readback',
                    'values_source': 'instrument_stored_positions'}}

    def validate(self, parameters):
        normalized = TrialParameters.model_validate(parameters).model_dump()
        trial_values(normalized, 'E-validation')
        return normalized

    def engine_request(self, parameters, digest):
        return {'runtime_mode': 'live', 'confirm_execute': True,
                'flow_digest': digest, 'qm100t_trial': parameters}
