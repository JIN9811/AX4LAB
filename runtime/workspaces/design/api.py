"""Loopback/same-origin Design API; host paths are never request inputs."""
import ipaddress
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .profiles import DesignError

MAX_BODY = 65536


def artifact_download_name(request, artifact_id):
    """Name exports from the accepted request, never the current editable draft.

    Archive basenames and receipts stay immutable; historical jobs gain readable
    downloads without renaming any files used by agent/print consumers.
    """
    from .engine import request_sha256
    from .jobs import ARTIFACTS
    def slug(value):
        return re.sub(r'[^A-Za-z0-9_-]+', '-', str(value)).strip('-_')[:64] or 'geometry'
    parameters = request['parameters']
    if request['module_id'] == 'airless_tire_designer':
        dimensions = '_'.join(f'{label}{parameters[key]:g}' for label, key in (
            ('od', 'outer_diameter_mm'), ('id', 'inner_diameter_mm'), ('w', 'width_mm'))) + 'mm'
    else:
        dimensions = 'x'.join(f'{value:g}' for value in request['specimen_size_mm']) + 'mm'
    stem = '_'.join((slug(request['geometry_id']), slug(request['representation']),
                     dimensions, request_sha256(request)[:12]))
    suffix = {'section_svg':'_section.svg', 'original_stl':'_original.stl'}.get(
        artifact_id, '.' + ARTIFACTS[artifact_id][0].rsplit('.', 1)[1])
    return stem + suffix


def local_only(request):
    def loopback(host):
        try:
            return ipaddress.ip_address(host).is_loopback
        except (ValueError, TypeError):
            return host == 'localhost'
    if not request.client or not loopback(request.client.host) or not loopback(request.url.hostname):
        raise HTTPException(403, 'Design workspace is available on this PC only')
    origin = request.headers.get('origin')
    if origin:
        try:
            parsed = urlsplit(origin)
        except ValueError as exc:
            raise HTTPException(403, 'Invalid Design origin') from exc
        if (parsed.scheme, parsed.netloc) != (request.url.scheme, request.url.netloc) or parsed.path or parsed.query or parsed.fragment:
            raise HTTPException(403, 'Cross-origin Design access is disabled')
    if request.headers.get('sec-fetch-site') == 'cross-site':
        raise HTTPException(403, 'Cross-site Design access is disabled')


class LocalBoundedRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def bounded(request):
            local_only(request)
            chunks, size = [], 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_BODY:
                    raise HTTPException(413, 'Design payload exceeds 64 KiB')
                chunks.append(chunk)
            request._body = b''.join(chunks)
            return await handler(request)
        return bounded


class Payload(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Validate(Payload):
    request: dict


class Submit(Validate):
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')


class Profile(Validate):
    name: str = Field(min_length=1, max_length=120)


class UpdateProfile(Profile):
    revision: int = Field(ge=1, strict=True)


def save_profile(service, profile_id, body: UpdateProfile):
    return service.update_profile(profile_id, body.model_dump(exclude={'revision'}), body.revision)


class DeleteProfile(Payload):
    revision: int = Field(ge=1, strict=True)
    confirmed: StrictBool


class ModuleState(Payload):
    revision: int = Field(ge=1, strict=True)
    enabled: StrictBool


class Thickness(Payload):
    minimum_mm: float = Field(gt=0, le=5, strict=True)


class PrintCheck(Payload):
    profile_id: str = Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')


class ProposalSelection(Payload):
    proposal_sha256: str = Field(pattern=r'^[a-f0-9]{64}$', min_length=64, max_length=64)


def create_router(service, templates=None, *, select_sea_proposal=None):
    router = APIRouter(route_class=LocalBoundedRoute)

    def call(operation):
        try:
            return operation(service() if callable(service) else service)
        except DesignError as exc:
            status = {'not_found':404, 'module_unavailable':404, 'invalid_request':422,
                'queue_full':429, 'compute_unavailable':503, 'unavailable':503,
                'store_write_failed':503, 'store_invalid':503}.get(exc.code, 409)
            raise HTTPException(status, {'code':exc.code, 'message':str(exc)}) from exc

    @router.get('/design', include_in_schema=False)
    def workspace(request: Request):
        if templates is None:
            raise HTTPException(404)
        return templates.TemplateResponse(request=request, name='design.html', context={})

    @router.get('/api/design/domains')
    def domains():
        return call(lambda s:s.domains())

    @router.get('/api/design/modules/{module_id}/domain')
    def domain(module_id: str):
        return call(lambda s:s.domain(module_id))

    @router.get('/api/design/modules')
    def modules():
        return call(lambda s: {'modules':s.modules(), 'errors':s.catalog.errors})

    @router.post('/api/design/modules/refresh')
    def refresh():
        return call(lambda s:s.refresh())

    @router.get('/api/design/modules/{module_id}/icon')
    def icon(module_id: str):
        return call(lambda s:FileResponse(s.icon(module_id), media_type='image/svg+xml', headers={'Content-Security-Policy':"default-src 'none'; sandbox", 'X-Content-Type-Options':'nosniff'}))

    @router.get('/api/design/modules/{module_id}/geometries')
    def geometries(module_id: str):
        return call(lambda s:{'geometries':s.geometries(module_id)})

    @router.get('/api/design/modules/{module_id}/geometries/{geometry_id}/contract')
    def contract(module_id: str, geometry_id: str, representation: str | None = None):
        return call(lambda s:s.contract(module_id, geometry_id, representation))

    @router.get('/api/design/modules/{module_id}/state')
    def state(module_id: str):
        return call(lambda s:s.module_state(module_id))

    @router.put('/api/design/modules/{module_id}/state')
    def set_state(module_id: str, body: ModuleState):
        return call(lambda s:s.module_state(module_id, **body.model_dump()))

    @router.get('/api/design/profiles')
    def profiles():
        return call(lambda s:{'profiles':s.profiles()})

    @router.post('/api/design/profiles', status_code=201)
    def create(body: Profile):
        return call(lambda s:s.create_profile(body.model_dump()))

    @router.post('/api/design/profiles/from-sea-proposal')
    def select_draft(body: ProposalSelection):
        if select_sea_proposal is None:
            raise HTTPException(409, 'No active SEA proposal context')
        return call(lambda workspace:select_sea_proposal(workspace, body.proposal_sha256))

    @router.get('/api/design/profiles/{profile_id}')
    def profile(profile_id: str):
        return call(lambda s:s.profile(profile_id))

    @router.put('/api/design/profiles/{profile_id}')
    def update(profile_id: str, body: UpdateProfile):
        return call(lambda s:save_profile(s, profile_id, body))

    @router.delete('/api/design/profiles/{profile_id}')
    def delete(profile_id: str, body: DeleteProfile):
        call(lambda s:s.delete_profile(profile_id, body.revision, confirmed=body.confirmed))
        return {'deleted':True}

    @router.post('/api/design/validate')
    def validate(body: Validate):
        return call(lambda s:s.validate(body.request))

    @router.post('/api/design/layout')
    def layout(body: Validate):
        return call(lambda s:s.layout(body.request))

    @router.get('/api/design/jobs')
    def jobs(limit: int | None = Query(None, ge=1, le=100), offset: int = Query(0, ge=0)):
        # Preserve the full, unpaged contract for existing clients.
        return call(lambda s: {'jobs': s.jobs()} if limit is None else s.job_page(limit, offset))

    @router.get('/api/design/printer-profiles')
    def printer_profiles():
        return call(lambda s:{'profiles':s.printer_profiles()})

    @router.post('/api/design/jobs/{job_id}/thickness')
    def thickness(job_id: str, body: Thickness):
        return call(lambda s:s.thickness(job_id, body.minimum_mm))

    @router.get('/api/design/jobs/{job_id}/print-checks')
    def print_checks(job_id: str):
        return call(lambda s:{'checks':s.print_checks(job_id)})

    @router.post('/api/design/jobs/{job_id}/print-checks')
    def print_check(job_id: str, body: PrintCheck):
        return call(lambda s:s.print_checks(job_id, **body.model_dump()))

    @router.post('/api/design/jobs', status_code=202)
    def submit(body: Submit):
        return call(lambda s:s.submit(body.request, idempotency_key=body.idempotency_key))

    @router.get('/api/design/jobs/{job_id}')
    def job(job_id: str):
        return call(lambda s:s.job(job_id))

    @router.post('/api/design/jobs/{job_id}/cancel')
    def cancel(job_id: str):
        return call(lambda s:s.cancel(job_id))

    @router.get('/api/design/jobs/{job_id}/artifacts/{artifact_id}')
    def artifact(job_id: str, artifact_id: str):
        from .jobs import ARTIFACTS
        def download(s):
            path = s.artifact(job_id, artifact_id)
            _, mime = ARTIFACTS[artifact_id]
            name = artifact_download_name(s.job(job_id)['receipt']['request'], artifact_id)
            return FileResponse(path, filename=name, media_type=mime, headers={
                'X-Content-Type-Options':'nosniff', 'Content-Security-Policy':"default-src 'none'; sandbox"})
        return call(download)

    return router
