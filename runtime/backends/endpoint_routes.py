"""Resolve stable connection references without model-specific routing rules."""
from __future__ import annotations

from copy import deepcopy
import ipaddress
from typing import Any, NamedTuple
from urllib.parse import urlsplit


def endpoint_ref(endpoint_id: str) -> str:
    return f"endpoint:{endpoint_id}"


def resolve_endpoint(backend, reference: str):
    """Legacy concrete pins are accepted only when their endpoint is unique."""
    routes = getattr(backend, '_endpoint_routes', None)
    if routes is None:
        if reference.startswith('endpoint:'):
            raise ValueError('Endpoint registry is not configured.')
        return None  # Compatibility for standalone adapters, not runtime routing.
    if reference.startswith('endpoint:'):
        row = routes.get(reference.removeprefix('endpoint:'))
        if row is None:
            raise ValueError('Endpoint is no longer registered. Select a registered connection.')
        return row
    if reference in routes:
        return routes[reference]
    matches = [row for row in routes.values() if row['model'] == reference]
    if len(matches) != 1:
        raise ValueError('Legacy model reference is missing or ambiguous. Select an endpoint ID.')
    return matches[0]


def endpoint_token(backend, row):
    if row is None:
        return backend._api_key
    if row.get('access_token') is not None:
        return row['access_token']
    if row['base_url'].rstrip('/') == getattr(backend, '_api_key_base_url', backend._base_url).rstrip('/'):
        return backend._api_key
    return ''


def has_endpoint_credentials(backend, references) -> bool:
    """Only credentials assigned to the selected API roles enable that route."""
    for reference in references:
        try:
            row = resolve_endpoint(backend, reference)
        except ValueError:
            continue
        if row is not None and row.get('access_token'):
            return True
    return False


def role_endpoint_references(router):
    """Include fallback-only connections when binding credentials and API usage."""
    return [reference
            for task in ('orchestrator_plan', 'design_reasoning')
            for selection in (router.select(task),)
            for reference in (selection.primary, selection.fallback) if reference]


async def refresh_inference_routes(ctx) -> None:
    """Refresh shared evidence for the two local roles, independently of UI polling."""
    local = getattr(ctx, "primary_backends", {}).get("vllm")
    router = getattr(ctx, "model_routers", {}).get("vllm")
    if not router or not getattr(local, "_endpoint_routes", None) or not hasattr(local, "refresh_serving"):
        return
    references = set()
    for task in ("orchestrator_plan", "design_reasoning"):
        try:
            references.add(router.select(task).primary)
        except ValueError:
            continue
    if references:
        await local.refresh_serving(references)


class InferenceRoute(NamedTuple):
    provider: str
    backend: Any
    reference: str
    role: str


def inference_routes(ctx, task, *, active=None, llm=None) -> list[InferenceRoute]:
    """Decide the provider once, before dispatch. No I/O or model startup here."""
    llm = llm or {}
    active = str(llm.get("backend") or active or ctx.active_backend).strip()
    if active != ctx.active_backend and active not in ctx.primary_backends:
        raise ValueError("Pinned backend is not registered.")
    router = ctx.model_routers.get(active) or ctx.model_router
    backend = ctx.primary_backends.get(active) or ctx.primary_backend
    choice = router.select(task)
    primary = llm.get("model") or llm.get("primary") or choice.primary
    secondary = llm.get("fallback") or (None if llm.get("model") or llm.get("primary") else choice.fallback)
    routes = [InferenceRoute(active, backend, primary, choice.role)]
    if secondary and secondary != primary:
        routes.append(InferenceRoute(active, backend, secondary, choice.role + ":model_fallback"))
    other = getattr(ctx, "backend_fallbacks", {}).get(active)
    alternate = (getattr(ctx, "fallback_backends", {}).get(active)
                 or ctx.primary_backends.get(other) or getattr(ctx, "fallback_backend", None))
    pinned = any(llm.get(k) for k in ("backend", "primary", "model", "fallback"))
    registered = getattr(backend, "_endpoint_routes", None) is not None
    if pinned and registered:
        return routes
    if not other or other == active or alternate is None:
        if not other and alternate is not None and alternate is not backend and not registered:
            routes.append(InferenceRoute(active, alternate, secondary or primary, choice.role + ":fallback"))
        return routes

    ready = getattr(backend, "is_serving", None)
    api = other == "openai" and active == "vllm"
    if api and not pinned and ready and ready(primary):
        return routes
    remote = ctx.model_routers.get(other, router).select(task)
    fallback = [InferenceRoute(other, alternate, remote.primary, remote.role + ":backend_fallback")]
    if remote.fallback and remote.fallback != remote.primary:
        fallback.append(InferenceRoute(other, alternate, remote.fallback,
                                       remote.role + ":backend_fallback_model_fallback"))
    if not api or pinned:
        return routes + fallback
    if not getattr(alternate, "_api_routing_enabled", True):
        return routes
    if getattr(alternate, "_endpoint_routes", None) is not None:
        def usable(route):
            try:
                row = resolve_endpoint(alternate, route.reference)
                return bool(endpoint_token(alternate, row) and row.get("capabilities", {}).get("text", True))
            except (ValueError, KeyError, AttributeError):
                return False
        fallback = [route for route in fallback if usable(route)]
        if not fallback:
            return routes
    # Registered providers never receive another provider's failed request.
    # Preserve legacy retry order for standalone, unregistered adapters.
    return fallback if registered else fallback + routes


def selected_uses_global_credential(backend, references, base_url) -> bool:
    """A legacy global key remains usable only at its explicitly bound address."""
    for reference in references:
        try:
            row = resolve_endpoint(backend, reference)
        except ValueError:
            continue
        if row is None:
            if backend._base_url.rstrip('/') == base_url.rstrip('/'):
                return True
        elif row.get('access_token') is None and row['base_url'].rstrip('/') == base_url.rstrip('/'):
            return True
    return False


def normalize_roles(config: dict) -> dict:
    """Read old worker-role keys once; expose only generic role names."""
    cfg = deepcopy(config)
    for models in [cfg.get('models', {}), *cfg.get('backend_models', {}).values(),
                   cfg.get('role_capabilities', {})]:
        if isinstance(models, dict) and 'e4b' in models:
            models.setdefault('worker', models.pop('e4b'))
    cfg['task_routes'] = {task: ('worker' if role == 'e4b' else role)
                          for task, role in cfg.get('task_routes', {}).items()}
    return cfg


def is_loopback_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (parts.scheme in {"http", "https"} and not parts.username and not parts.password
                and ipaddress.ip_address(parts.hostname or "").is_loopback)
    except ValueError:
        return False
