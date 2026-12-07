"""Existing Shimadzu/TRAPEZIUM Skill Flow; settings remain owned by its method."""
from pydantic import BaseModel, ConfigDict


class MethodParameters(BaseModel):
    model_config = ConfigDict(extra='forbid')


class ShimadzuModule:
    module_id = 'shimadzu_trapezium'
    profile_ids = ('utm_windows_v1',)
    measurement_tool = None

    def describe(self):
        return {'module_id': self.module_id, 'label': 'Shimadzu / TRAPEZIUM', 'version': '1.0.0',
                'profile_ids': list(self.profile_ids),
                'parameters_schema': MethodParameters.model_json_schema(),
                'parameter_source': 'instrument_method', 'csv_source': 'registered_export_and_validation',
                'capabilities': {'run': True, 'stop': True, 'measurement': False,
                                 'parameters': False, 'result': True},
                'position_presets': {'write_supported': False, 'status': 'instrument_method_owned'}}

    def validate(self, parameters):
        return MethodParameters.model_validate(parameters).model_dump()

    def engine_request(self, parameters, digest):
        return {'runtime_mode': 'live', 'confirm_execute': True, 'flow_digest': digest}
