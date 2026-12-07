"""One HTTP contract for every installed Lab Equipment module."""
import asyncio
from fastapi import APIRouter, HTTPException

from .contract import BridgeError, ParametersRequest, RunRequest, StopRequest


def create_router(service):
    router = APIRouter()
    base = '/api/equipment/profiles/{profile_id}/bridge'

    def call(operation):
        try:
            return operation()
        except BridgeError as exc:
            raise HTTPException(exc.status, {'code': exc.code, 'message': str(exc)}) from exc

    async def await_call(operation):
        try:
            return await operation()
        except BridgeError as exc:
            raise HTTPException(exc.status, {'code': exc.code, 'message': str(exc)}) from exc

    @router.get('/api/equipment/bridge/modules')
    def modules():
        return service.catalog()

    @router.get(base)
    def capabilities(profile_id: str):
        return call(lambda: service.capabilities(profile_id))

    @router.get(base + '/parameters')
    def parameters(profile_id: str):
        return call(lambda: service.capabilities(profile_id))

    @router.post(base + '/parameters/validate')
    def validate(profile_id: str, body: ParametersRequest):
        return call(lambda: service.validate(profile_id, body.parameters))

    @router.get(base + '/position-presets')
    def positions(profile_id: str):
        return call(lambda: service.envelope(profile_id, 'position_presets', {'ok': True,
            'non_actuating': True, **service.capabilities(profile_id)['position_presets']}))

    @router.get(base + '/status')
    def status(profile_id: str):
        return call(lambda: service.status(profile_id))

    @router.get(base + '/flow')
    def flow(profile_id: str):
        return call(lambda: service.flow(profile_id))

    @router.post(base + '/preflight')
    async def preflight(profile_id: str):
        return await await_call(lambda: service.preflight(profile_id))

    @router.get(base + '/measurement')
    async def measurement(profile_id: str):
        return await asyncio.to_thread(call, lambda: service.measurement(profile_id))

    @router.get(base + '/result')
    def result(profile_id: str):
        return call(lambda: service.result(profile_id))

    @router.post(base + '/run')
    async def run(profile_id: str, body: RunRequest):
        return await await_call(lambda: service.run(profile_id, body))

    @router.post(base + '/stop')
    async def stop(profile_id: str, body: StopRequest):
        return await await_call(lambda: service.stop(profile_id, body.confirm_execute))

    return router
