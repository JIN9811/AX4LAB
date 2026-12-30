"""Inference: AX4LAB web interface."""

from __future__ import annotations

from typing import Any
from fastapi import FastAPI, HTTPException
from app.runtime_requests import (
    BackendSwitchRequest,
    RuntimeModelRequest,
    LLMConnectionRequest,
    RuntimeApiKeyRequest,
    LocalModelsRequest,
)


def install_inference(app: FastAPI, services):
    @app.post("/api/runtime/backend")
    async def post_runtime_backend(req: BackendSwitchRequest) -> dict[str, object]:
        """Switch active inference backend for future model calls."""
        return await services.controller.switch_inference_backend(req.backend)

    @app.get('/api/runtime/llm-connections')
    async def get_llm_connections() -> dict[str, object]:
        result = services._llm_connections().public()
        result['api_key'] = services._public_api_key_settings(services._read_api_key_settings(import_env=True))
        result['runtime'] = services.controller._runtime_profile()
        result['local_models'] = await services._llm_connections().local_models_public()
        result['resolved_endpoints'] = {}
        backend = services.controller._deps.agent_context.primary_backends['vllm']
        local = result['profiles']['vllm']
        try:
            for role in ('orchestrator', 'worker'):
                result['resolved_endpoints'][role] = await backend._base_url_for_model('endpoint:' + local[role + '_endpoint'])
        except (RuntimeError, OSError, ValueError):
            result['endpoint_notice'] = 'Managed endpoint unavailable. Check that the existing local cluster is running.'
        return result

    @app.put('/api/runtime/llm-connections')
    async def put_llm_connections(req: LLMConnectionRequest) -> dict[str, object]:
        try:
            result = services._llm_connections().save(req.provider, req.connection)
        except ValueError:
            raise HTTPException(400, 'Invalid role assignment. Choose registered endpoints for this provider.') from None
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None
        except OSError:
            raise HTTPException(500, 'Could not save connection settings. Current settings were not changed.') from None
        result['api_key'] = await services._apply_runtime_api_key_settings(services._read_api_key_settings(), emit_event=False)
        result['message'] = 'Connection settings saved and applied. No experiment or model was started.'
        return result

    @app.post('/api/runtime/llm-connections/test')
    async def test_llm_connection(req: LLMConnectionRequest) -> dict[str, object]:
        service = services._llm_connections()
        settings = services._read_api_key_settings(import_env=True)
        key = ''
        from app.llm_connections import endpoint_url
        try:
            if req.provider == 'openai':
                profile = service.validate(req.provider, req.connection)
                selected = service._endpoints.get(profile.get(req.role + '_endpoint'), {})
                if endpoint_url(selected.get('base_url', '')) == endpoint_url(settings.get('base_url') or services.API_KEY_DEFAULT_BASE_URL):
                    key = str(settings.get('api_key') or '')
            return await service.probe(req.provider, req.connection, req.role, api_key=key)
        except ValueError:
            raise HTTPException(400, 'Invalid connection settings. Check the base URL and model names.') from None
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.get("/api/runtime/models")
    async def get_runtime_models() -> dict[str, object]:
        """Return managed model serving status for the selected backend."""
        result = await services.controller.runtime_model_statuses()
        service = services._llm_connections()
        result['registered_models'] = await service.local_models_public()
        result['local_roles'] = service.public()['profiles']['vllm']
        result['pending_action'] = service.model_action
        return result

    @app.post('/api/runtime/llm-connections/models/discover')
    async def discover_local_models(req: LocalModelsRequest):
        raise HTTPException(410, 'Model discovery was removed. Register an endpoint and its served model ID.')

    @app.post('/api/runtime/llm-connections/models')
    async def register_local_models(req: LocalModelsRequest):
        raise HTTPException(410, 'Register a connection through /api/runtime/llm-connections/endpoints/{id}.')

    @app.delete('/api/runtime/llm-connections/models')
    async def remove_local_model(model: str):
        raise HTTPException(410, 'Remove the endpoint registration by ID, not by model name.')

    @app.put('/api/runtime/llm-connections/endpoints/{endpoint_id}')
    async def put_llm_endpoint(endpoint_id: str, record: dict[str, Any]):
        try:
            result = services._llm_connections().save_endpoint(endpoint_id, record)
        except ValueError:
            raise HTTPException(400, 'Invalid endpoint. Check its ID, URL, served model ID and management target.') from None
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None
        except OSError:
            raise HTTPException(500, 'Could not save endpoint settings. Current settings were not changed.') from None
        result['api_key'] = await services._apply_runtime_api_key_settings(services._read_api_key_settings(), emit_event=False)
        result['message'] = 'Endpoint saved. No model or experiment was started.'
        return result

    @app.delete('/api/runtime/llm-connections/endpoints/{endpoint_id}')
    async def delete_llm_endpoint(endpoint_id: str):
        try:
            return services._llm_connections().remove_endpoint(endpoint_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None
        except OSError:
            raise HTTPException(500, 'Could not save endpoint settings.') from None

    @app.post("/api/runtime/models/load")
    async def post_runtime_model_load(req: RuntimeModelRequest) -> dict[str, object]:
        """Load the selected endpoint's server management target."""
        try:
            reference = req.reference()
            async with services._llm_connections().lifecycle('load', reference):
                return await services.controller.load_runtime_model(reference)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post("/api/runtime/models/unload")
    async def post_runtime_model_unload(req: RuntimeModelRequest) -> dict[str, object]:
        """Unload the selected endpoint's server management target."""
        try:
            reference = req.reference()
            async with services._llm_connections().lifecycle('unload', reference):
                return await services.controller.unload_runtime_model(reference)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.get("/api/runtime/api-key")
    async def get_runtime_api_key() -> dict[str, object]:
        """Return the local OpenAI API key status without exposing the secret."""
        settings = services._read_api_key_settings(import_env=True)
        return await services._apply_runtime_api_key_settings(settings, emit_event=False)

    @app.post("/api/runtime/api-key")
    async def post_runtime_api_key(req: RuntimeApiKeyRequest) -> dict[str, object]:
        """Save the OpenAI API key to the local gitignored single-file store."""
        current_url = services.controller._deps.agent_context.primary_backends['openai']._base_url
        if req.expected_base_url is not None and req.expected_base_url.rstrip('/') != current_url.rstrip('/'):
            raise HTTPException(status_code=409, detail='API endpoint changed. Reopen the key dialog for the current address.')
        settings = services._write_api_key_settings(req.api_key, enabled=req.enabled, source="user")
        return await services._apply_runtime_api_key_settings(settings)

    @app.post("/api/runtime/api-key/load")
    async def post_runtime_api_key_load() -> dict[str, object]:
        """Enable the saved OpenAI API key for runtime fallback use."""
        settings = services._read_api_key_settings(import_env=True)
        if not str(settings.get("api_key") or "").strip() and not services._selected_api_endpoint_has_key():
            public = services._public_api_key_settings(settings)
            public.update({"ok": False, "message": "API key is not configured."})
            return public
        settings = services._write_api_key_settings(
            str(settings.get("api_key") or ""),
            enabled=True,
            source=str(settings.get("source") or "memory"),
            base_url=str(settings.get('base_url') or services.API_KEY_DEFAULT_BASE_URL),
        )
        return await services._apply_runtime_api_key_settings(settings)

    @app.post("/api/runtime/api-key/unload")
    async def post_runtime_api_key_unload() -> dict[str, object]:
        """Disable the saved OpenAI API key without deleting it from the local store."""
        settings = services._read_api_key_settings(import_env=True)
        settings = services._write_api_key_settings(
            str(settings.get("api_key") or ""),
            enabled=False,
            source=str(settings.get("source") or "memory"),
            base_url=str(settings.get('base_url') or services.API_KEY_DEFAULT_BASE_URL),
        )
        return await services._apply_runtime_api_key_settings(settings)

    return post_runtime_model_load
