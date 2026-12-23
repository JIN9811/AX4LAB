"""Common equipment operations backed by the canonical Lab Equipment engine."""
import asyncio
import json
import os
from pathlib import Path
import tempfile

from .contract import BridgeError, RunRequest, SCHEMA
from .modules.qm100t import QM100TModule
from .modules.shimadzu import ShimadzuModule


class LabEquipmentBridge:
    def __init__(self, host, result_root, modules=None):
        self.host, self.root = host, Path(result_root)
        self.modules = tuple(modules if modules is not None else (QM100TModule(), ShimadzuModule()))
        self.bindings = {}
        ids = set()
        for module in self.modules:
            if module.module_id in ids:
                raise ValueError('Duplicate equipment module')
            ids.add(module.module_id)
            for profile in module.profile_ids:
                if profile in self.bindings or not profile.replace('_', '').isalnum():
                    raise ValueError('Invalid or duplicate equipment profile binding')
                self.bindings[profile] = module

    def resolve(self, profile):
        try:
            registered = self.host.profile(profile)
        except ValueError as exc:
            raise BridgeError('profile_not_found', str(exc), 404) from exc
        adapter = getattr(registered, 'equipment_module', '')
        if adapter and registered.profile_id == profile:
            for module in self.modules:
                if module.module_id == adapter and self.bindings.get(profile, module) is module:
                    return module
        if profile not in self.bindings or adapter:
            raise BridgeError('module_not_registered', 'No Lab Equipment module is bound to this profile', 404)
        return self.bindings[profile]

    def envelope(self, profile, operation, payload):
        return {**payload, 'schema': SCHEMA, 'profile_id': profile,
                'module_id': self.resolve(profile).module_id, 'operation': operation}

    def catalog(self):
        return {'schema': SCHEMA, 'ok': True, 'non_actuating': True,
                'modules': [module.describe() for module in self.modules]}

    def capabilities(self, profile):
        description = self.resolve(profile).describe()
        description['profile_ids'] = [profile]
        for branch in description.get('branch_modules', []):
            branch['profile_ids'] = [profile]
        return self.envelope(profile, 'capabilities',
            {'ok': True, 'non_actuating': True, **description})

    def validate(self, profile, parameters):
        module = self.resolve(profile)
        try:
            values = module.validate(parameters)
        except ValueError as exc:
            raise BridgeError('invalid_parameters', str(exc), 422) from exc
        return self.envelope(profile, 'validate_parameters',
                             {'ok': True, 'non_actuating': True, 'parameters': values})

    def status(self, profile):
        self.resolve(profile)
        flow = self.host.flow(profile)
        return self.envelope(profile, 'status', {'ok': True, 'non_actuating': True,
            'execution': flow.get('execution', {}), 'flow_digest': flow['flow_digest'],
            'flow_readiness': flow.get('readiness', {})})

    def flow(self, profile):
        self.resolve(profile)
        return self.envelope(profile, 'flow', self.host.flow(profile))

    async def preflight(self, profile):
        self.resolve(profile)
        return self.envelope(profile, 'preflight', await self.host.preflight(profile))

    def measurement(self, profile):
        module = self.resolve(profile)
        if not module.measurement_tool:
            raise BridgeError('measurement_not_supported',
                              'This module has no registered live measurement reader', 501)
        return self.envelope(profile, 'measurement', self.host.measurement(profile, module.measurement_tool))

    async def run(self, profile, request):
        request = request if isinstance(request, RunRequest) else RunRequest.model_validate(request)
        module = self.resolve(profile)
        if request.confirm_execute is not True:
            raise BridgeError('confirmation_required', 'confirm_execute=true is required', 422)
        parameters = self.validate(profile, request.parameters)['parameters']
        flow = self.host.flow(profile)
        if request.flow_digest != flow['flow_digest']:
            raise BridgeError('flow_changed', 'Review the current equipment flow before running')
        if flow.get('flow', {}).get('enabled') is False or flow.get('readiness', {}).get('ready') is not True:
            raise BridgeError('flow_not_ready', 'Registered equipment flow is disabled or not ready')
        # The existing engine owns physical dispatch, active-run exclusion,
        # cancellation, identity, evidence and the whole stop/return sequence.
        result = await self.host.run(profile, module.engine_request(parameters, request.flow_digest))
        result = self.envelope(profile, 'run', result)
        try:
            await asyncio.to_thread(self._save_result, profile, result)
        except OSError:
            # Never turn completed physical execution into an implicit retry.
            result['result_storage'] = {'ok': False, 'status': 'runtime_receipts_retained'}
        return result

    async def stop(self, profile, confirmed):
        self.resolve(profile)
        if confirmed is not True:
            raise BridgeError('confirmation_required', 'confirm_execute=true is required', 422)
        return self.envelope(profile, 'stop', await self.host.stop(profile))

    def _save_result(self, profile, result):
        self.root.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix='.result-', dir=self.root)
        try:
            with os.fdopen(fd, 'w') as stream:
                json.dump(result, stream, ensure_ascii=False, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.root / f'{profile}.json')
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def result(self, profile):
        self.resolve(profile)
        path = self.root / f'{profile}.json'
        result = json.loads(path.read_text()) if path.exists() else None
        return self.envelope(profile, 'result', {'ok': True, 'non_actuating': True,
            'result': result, 'latest_execution': self.host.latest(profile)})
