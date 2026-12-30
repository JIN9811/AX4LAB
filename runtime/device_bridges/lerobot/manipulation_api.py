"""Endpoint-only access to the existing task, vision and workcell owners."""
import asyncio
import re
import subprocess
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from . import task_console, saved_runs
from .console_transport import ConsoleTransport
from .workcell_alignment import alignment_scene, router as alignment_router

router = APIRouter(prefix='/api/manipulation', tags=['Manipulation Bridge'])
_ID = r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}'
_ROUTES = {
    'GET': [r'status', r'connector', r'catalog', r'states', r'trajectories', r'tasks', rf'tasks/{_ID}(?:/xml)?',
            r'runs', rf'runs/{_ID}', r'mtc/(?:status|recovery|transfer-graph)', r'recovery',
            r'grasp/(?:cameras|models/status|stls)', r'teaching/status', r'vla/options', r'skills'],
    'POST': [r'runs', rf'runs/{_ID}/(?:pause|resume|cancel|resolve|instruction)', r'tasks/projects', rf'tasks/{_ID}/(?:archive|restore)',
             r'validate', r'import', r'mtc/(?:recover|reconnect)', r'target/reconnect', r'recovery/(?:start|cancel)', r'skills',
             r'grasp/specimen/reset', r'grasp/stls', rf'grasp/stls/{_ID}/apply',
             rf'grasp/models/(?:{_ID}/)?(?:load|unload|backend)', r'teaching/(?:pose|trajectory)'],
    'PUT': [rf'tasks/{_ID}'],
    'DELETE': [rf'tasks/{_ID}', rf'grasp/stls/{_ID}'],
    'PATCH': [r'recovery/config', rf'grasp/cameras/{_ID}'],
}


def _client():
    return task_console._client()


def _provider():
    # Resolve the registered bridge lazily; importing this router starts no services.
    from app.main import _lerobot_bridge
    return _lerobot_bridge().rebot_provider


@router.get('/capabilities')
async def capabilities():
    return _provider().capabilities()


@router.get('/services')
async def services():
    return await asyncio.to_thread(_provider().service_status)


@router.post('/workcell/isaac-lab', dependencies=[Depends(task_console._local_operator)])
async def export_isaac_lab():
    """Pin the current layout and bed poses. The caller cannot supply commands or paths."""
    snapshot = await alignment_scene()
    try:
        return await asyncio.to_thread(_provider().export_isaac_lab, snapshot)
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(504, 'Isaac Lab scene export timed out.') from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


class CANOn(BaseModel):
    # No remote command, interface name, bitrate or privilege options.
    model_config = ConfigDict(extra='forbid', strict=True)


class CANPair(CANOn):
    left: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
    right: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')

    @model_validator(mode='after')
    def distinct(self):
        if self.left == self.right:
            raise ValueError('Select two different USB adapters')
        return self


def _can_change(action, operation, *args):
    # Hold the workcell ticket through completion, including client disconnect.
    # Standalone bridge distributions predate the optional workcell scheduler.
    reserve = getattr(task_console, '_reserve', None)
    cell, entry = reserve(action) if reserve else (None, None)
    try:
        result = operation(*args)
    except (ValueError, RuntimeError, OSError) as exc:
        # Lost replies and failed postchecks can follow a link or pair change.
        # Only the provider can confirm refusal before dispatch.
        if entry and getattr(exc, 'not_dispatched', False) is True:
            cell.record_manual(entry, {'not_dispatched': True}, synchronous=True)
        raise HTTPException(409, str(exc)) from exc
    if entry:
        cell.record_manual(entry, {'success': True}, synchronous=True)
    return result


@router.get('/can', dependencies=[Depends(task_console._local_operator)])
def can_status():
    try:
        return _provider().can_status()
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.put('/can', dependencies=[Depends(task_console._local_operator)])
def save_can(pair: CANPair):
    return _can_change('rs.can.save', _provider().can_save, pair.model_dump())


@router.post('/can/on', dependencies=[Depends(task_console._local_operator)])
def can_on(options: CANOn):
    return _can_change('rs.can.on', _provider().can_on)


@router.post('/services/{service_id}/{action}')
async def service_action(service_id: str, action: str, request: Request):
    task_console._local_operator(request)
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(422, 'Expected an object')
    cell, entry = (await task_console.reserve_after_run(ConsoleTransport(_client), "rs.service.start")
                   if action == "start" else (None, None))
    try:
        result = await asyncio.to_thread(_provider().service_action, service_id, action, payload)
    except ValueError as exc:
        if entry:
            cell.record_manual(entry, {"not_dispatched": True})
        raise HTTPException(422, str(exc)) from exc
    if entry:
        cell.record_manual(entry, result, synchronous=True)
    return result


# Reuse the original handlers and their contracts; no second layout writer.
for route in alignment_router.routes:
    router.add_api_route(route.path.replace('/workcell-alignment', '/workcell', 1), route.endpoint,
                         methods=list(route.methods), dependencies=[Depends(task_console._local_operator)],
                         status_code=route.status_code, name='manipulation_' + route.name)


@router.get('/receipts')
async def receipts(request: Request, download: bool = False):
    """Compact, target-specific index for the console's recent run history."""
    target = request.headers.get('X-AX4LAB-Target', 'physical')
    result = await ConsoleTransport(_client).request('GET', '/runs', target=target)
    runs = task_console._response(result.as_httpx())['runs']
    items = [saved_runs.receipt(run) for run in runs]
    if download:
        import json
        return Response(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in items),
            media_type='application/x-ndjson', headers={'Cache-Control': 'no-store',
                'Content-Disposition': f'attachment; filename="{target}-runs.jsonl"'})
    return {'target': target, 'receipts': items}


@router.api_route('/{path:path}', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'])
async def relay(path: str, request: Request):
    if not any(re.fullmatch(pattern, path) for pattern in _ROUTES[request.method]):
        raise HTTPException(404, 'Unknown Manipulation Bridge endpoint')
    if request.method != 'GET':
        task_console._local_operator(request)
    target = request.headers.get('X-AX4LAB-Target', 'physical')
    query = '?' + request.url.query if request.url.query else ''
    timeout = 320.0 if path.startswith(('grasp/models/', 'grasp/stls', 'target/')) else 60.0 if path == 'mtc/recover' else 20.0 if path == 'mtc/reconnect' else 10.0
    if path == 'grasp/stls' and request.method == 'POST' and int(request.headers.get('content-length', 0)) > 64 * 1024 * 1024:
        raise HTTPException(413, 'STL upload exceeds 64 MiB.')
    result = await task_console.manual_request(ConsoleTransport(_client), request.method, '/' + path + query, target=target,
        raw_body=await request.body() if request.method != 'GET' else None,
        content_type=request.headers.get('content-type'), timeout_s=timeout)
    if request.method == 'GET' and path == 'mtc/recovery' and result.status_code == 200:
        status = task_console._response(result.as_httpx())
        action = status.get('recovery_api')
        if isinstance(action, dict) and action.get('path') == '/api/mtc/recover':
            action['path'] = request.url.path.removesuffix('/recovery') + '/recover'
            action['headers'] = {'X-AX4LAB-Target': target}
        return JSONResponse(status, headers={'Cache-Control':'no-store'})
    return Response(result.body, status_code=result.status_code, headers={'Content-Type': result.content_type, 'Cache-Control':'no-store'})
