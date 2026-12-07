"""Attach the common service to the bridge host without creating a new runner."""
from utils.equipment_profiles import equipment_profile_scope

from .api import create_router
from .contract import EquipmentHost
from .service import LabEquipmentBridge


def install_lab_equipment_bridge(app, *, paths, tools, profile, flow, preflight, run, stop, latest):
    async def scoped(operation, profile_id, *args):
        with equipment_profile_scope(profile_id):
            return await operation(profile_id, *args)

    def measurement(profile_id, tool):
        with equipment_profile_scope(profile_id):
            return tools.call(tool, {'equipment_profile_id': profile_id,
                                     'runtime_mode': 'live', 'force_live_bridge': True})

    service = LabEquipmentBridge(EquipmentHost(profile=profile, flow=flow,
        preflight=lambda key: scoped(preflight, key), run=lambda key, payload: scoped(run, key, payload),
        stop=lambda key: scoped(stop, key), measurement=measurement, latest=latest),
        paths.memory_root / 'equipment_runtime/lab_bridge_results')
    app.include_router(create_router(service))
    tools.register_resource('equipment.lab_bridge', service)
    for operation in ('capabilities', 'status', 'result', 'measurement'):
        tools.register(f'equipment.lab_bridge.{operation}',
            lambda payload, operation=operation: getattr(service, operation)(payload['profile_id']))
    tools.register('equipment.lab_bridge.validate_parameters',
        lambda payload: service.validate(payload['profile_id'], payload.get('parameters', {})))
    return service
