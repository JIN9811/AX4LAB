"""
File purpose:
- Async vLLM OpenAI-compatible API client for the shared AgentContext backend switch.

Key classes/functions:
- VLLMBackend

Inputs/outputs:
- Input: model id and prompts
- Output: normalized LLMResponse containing chat completion text

Dependencies:
- httpx.AsyncClient
- backends.llm_backend.BaseLLMBackend

Modification guide:
- Safe places to edit: request payload parameters and response parsing
- Risky places to edit: OpenAI-compatible endpoint contract
- Related files: app/bootstrap.py, agents/base_agent.py
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from agents.core.orchestrator.experiment_route import InverseRouteResponseSchema
import logging
import asyncio
import json
import math
import os
from copy import deepcopy
from time import monotonic

import httpx

from backends.chat_cards import is_chat_request
from backends.docker_vllm import DockerVLLM
from backends.llm_backend import routed_completion, BaseLLMBackend, LLMImageInput, LLMResponse, NativeToolRequest, openai_user_content
from backends.nemoclaw_vllm_runtime import NemoClawVLLMRuntime
from backends.endpoint_routes import is_loopback_url, resolve_endpoint, endpoint_token, endpoint_ref

LOG = logging.getLogger(__name__)
DEFAULT_HTTP_TIMEOUT_S = 300.0


DEFAULT_MAX_TOKENS_BY_TASK = {
    "orchestrator_plan": 320,
    "design_reasoning": 256,
    "specimen_reasoning": 256,
    "analysis_reasoning": 192,
    "knowledge_query": 4096,  # Complete source-curation JSON, including block provenance.
    "bo_policy": 768,
    "guardian_reasoning": 256,
    "manipulation_plan": 768,
    "vision_observation": 1536,
    "tool_formatting": 96,
    "equipment_workflow_decision": 768,
    "gui_helper": 96,
    "module_designer": 1400,
    "equipment_skill_timeline_chunk": 768,
    "equipment_skill_annotation": 1536,
}


def _reports_serving(payload, expected: str) -> bool:
    rows = payload.get("data") if isinstance(payload, dict) else None
    return isinstance(rows, list) and any(
        isinstance(row, dict) and row.get("id") == expected and row.get("ready", True) is True
        and str(row.get("status", "ready")).lower() in {"ready", "serving", "running", "loaded", "available"}
        for row in rows
    )


async def _read_route_stream(response, on_prefix):
    """Reassemble one OpenAI-compatible choice; partial content is never a receipt."""
    if 'text/event-stream' not in response.headers.get('content-type', '').lower():
        # Some compatible servers ignore stream=true. Do not replay their reply.
        await response.aread()
        return response.json()
    identity, text, finish, usage = {}, '', None, None
    async for line in response.aiter_lines():
        if not line or line.startswith(':'):
            continue
        if not line.startswith('data:'):
            raise ValueError('Malformed route event')
        data = line[5:].strip()
        if data == '[DONE]':
            break
        event = json.loads(data)
        if not isinstance(event, dict) or event.get('error') or event.get('mock'):
            raise ValueError('Invalid route event')
        for key in ('model', 'id'):
            value = event.get(key)
            if value and identity.setdefault(key, value) != value:
                raise ValueError('Route event identity changed')
        if isinstance(event.get('usage'), dict):
            usage = event['usage']
        choices = event.get('choices')
        if choices == [] and usage is not None:
            continue
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise ValueError('Expected one route choice')
        choice = choices[0]
        delta = choice.get('delta') or {}
        if (finish is not None or choice.get('index', 0) != 0 or not isinstance(delta, dict)
                or delta.get('refusal') or delta.get('tool_calls') or delta.get('function_call')):
            raise ValueError('Invalid route delta')
        part = delta.get('content') or ''
        if not isinstance(part, str) or len(text) + len(part) > 24000:
            raise ValueError('Invalid route content')
        text += part
        if '}' in part:
            await on_prefix(text)
        finish = choice.get('finish_reason')
    else:
        raise ValueError('Route stream ended before DONE')
    return {**identity, 'usage': usage, 'choices': [
        {'message': {'role': 'assistant', 'content': text}, 'finish_reason': finish}]}


class VLLMBackend(BaseLLMBackend):
    """LLM backend backed by a vLLM OpenAI-compatible server."""

    supports_native_tools = True

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8000/v1",
        timeout_s: float = DEFAULT_HTTP_TIMEOUT_S,
        api_key: str | None = None,
        model_base_urls: dict[str, str] | None = None,
        nemoclaw_runtime: NemoClawVLLMRuntime | None = None,
        docker_targets: dict[str, DockerVLLM] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._api_key = api_key or "EMPTY"
        self._api_key_base_url = self._base_url
        self._model_base_urls = {
            str(model): str(url).rstrip("/")
            for model, url in (model_base_urls or {}).items()
            if str(model).strip() and str(url).strip()
        }
        self._nemoclaw_runtime = nemoclaw_runtime
        self.docker_targets = docker_targets or {}
        self._serving: dict[str, tuple[dict, float]] = {}
        self._probe_epoch = 0

    def is_serving(self, reference: str) -> bool:
        """Only a recent /models observation of this exact registration counts."""
        try:
            row = resolve_endpoint(self, reference)
        except ValueError:
            return False
        if not row or not row.get("id"):
            return False
        saved, expires = self._serving.get(row["id"], (None, 0))
        return monotonic() < expires and saved == row

    async def _probe_serving(self, client, ref, row, current: Callable[[], bool]):
        """Observe the exact registration, without preparing a model or following redirects."""
        async with asyncio.timeout(2):
            url = await self._base_url_for_model(ref)
            if resolve_endpoint(self, ref) != row or not current():
                return None
            token = endpoint_token(self, row)
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            response = await client.get(f"{url}/models", headers=headers)
            response.raise_for_status()
            return _reports_serving(response.json(), row["model"])

    async def recheck_expired_serving(self, ref: str, still_bound: Callable[[], bool]) -> None:
        """One fresh observation for an in-flight reply. Never renew from stale evidence."""
        epoch = self._probe_epoch
        try:
            row = deepcopy(resolve_endpoint(self, ref))
            if not row or not row.get("id") or row.get("provider") != "vllm":
                return
            previous = self._serving.get(row["id"])
            if not previous or previous[0] != row or monotonic() < previous[1]:
                return

            def current():
                return (epoch == self._probe_epoch and self._serving.get(row["id"]) is previous
                        and resolve_endpoint(self, ref) == row and still_bound())

            async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as client:
                ready = await self._probe_serving(client, ref, row, current)
            if ready is not None and current():
                if ready:
                    self._serving[row["id"]] = (row, monotonic() + 12)
                else:
                    self._serving.pop(row["id"], None)
        except (httpx.HTTPError, ValueError, TimeoutError, RuntimeError, OSError):
            # Failed observation never authorizes a reply. The original pin check still runs.
            return

    async def refresh_serving(self, references) -> None:
        """Observe configured local roles, never prepare or launch a model."""
        self._probe_epoch += 1
        epoch = self._probe_epoch

        async def probe(client, ref):
            try:
                row = deepcopy(resolve_endpoint(self, ref))
            except ValueError:
                return
            if not row or not row.get("id") or row.get("provider") != "vllm":
                return
            ok = False
            try:
                ok = await self._probe_serving(client, ref, row, lambda: epoch == self._probe_epoch)
                if ok is None:
                    return
            except (httpx.TimeoutException, TimeoutError):
                # A timeout immediately disables routing, like any failure. Preserve only
                # the fact that this registration previously reported ready.
                if epoch == self._probe_epoch and self._serving.get(row["id"], (None,))[0] == row:
                    self._serving[row["id"]] = (row, float("-inf"))
                    return
            except (httpx.HTTPError, ValueError, TimeoutError, RuntimeError, OSError):
                pass
            if epoch == self._probe_epoch:
                if ok:
                    self._serving[row["id"]] = (row, monotonic() + 12)
                else:
                    self._serving.pop(row["id"], None)

        async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as client:
            await asyncio.gather(*(probe(client, ref) for ref in set(references)))

    def route_author_timeout_s(self, model: str) -> float | None:
        """Read the local operator's opt-in wall-clock budget for this registered model."""
        raw = os.getenv("AX4LAB_VLLM_ROUTE_AUTHOR_TIMEOUTS")
        if not raw:
            return None
        endpoint = resolve_endpoint(self, model)
        if not endpoint or not is_loopback_url(endpoint["base_url"]):
            return None
        if len(raw) > 4096:
            raise ValueError("Local route-author timeout profile is too large.")
        profile = json.loads(raw)
        if not isinstance(profile, dict) or len(profile) > 16:
            raise ValueError("Expected at most 16 model-specific route-author timeouts.")
        model_name = endpoint["model"]
        if model_name not in profile:
            return None
        seconds = profile[model_name]
        if type(seconds) not in (float, int) or not 1 <= seconds <= 1800:
            raise ValueError("Local route-author timeout must be between 1 and 1800 seconds.")
        if self._timeout_s != DEFAULT_HTTP_TIMEOUT_S:
            if not math.isfinite(self._timeout_s) or self._timeout_s <= 0:
                raise ValueError("Configured vLLM timeout must be finite and positive.")
            seconds = min(seconds, self._timeout_s)
        for key in ("VLLM_TIMEOUT_S", "AUTONOMOUS_PLANNING_PRIMARY_TIMEOUT_S"):
            configured = os.getenv(key)
            if configured is not None:
                limit = float(configured)
                if not math.isfinite(limit) or limit <= 0:
                    raise ValueError(f"{key} must be finite and positive.")
                seconds = min(seconds, limit)
        return float(seconds)

    @staticmethod
    def _max_tokens_for_metadata(metadata: dict[str, Any] | None) -> int | None:
        """Keep local vLLM calls bounded so GUI/stage handoffs do not over-generate."""
        if not isinstance(metadata, dict):
            return None
        task_type = str(metadata.get("task_type", "")).strip()
        explicit = metadata.get("max_tokens")
        if explicit is not None:
            try:
                return max(1, int(explicit))
            except (TypeError, ValueError):
                return None
        return DEFAULT_MAX_TOKENS_BY_TASK.get(task_type)

    @staticmethod
    def _response_format_for_metadata(metadata: dict[str, Any] | None) -> dict[str, Any] | None:
        if isinstance(metadata, dict) and metadata.get("task_type") == "equipment_computer_use":
            value = metadata.get("response_format")
            if isinstance(value, dict) and value.get("type") == "json_schema":
                if len(json.dumps(value, allow_nan=False)) > 32768:
                    raise ValueError("Response schema exceeds metadata limit")
                return deepcopy(value)
        if isinstance(metadata, dict) and metadata.get("response_format") == "json_object":
            return {"type": "json_object"}
        return None

    @staticmethod
    def _uses_docker(endpoint) -> bool:
        return bool(endpoint and str(endpoint.get("management_id", "")).startswith("docker:"))

    def _docker_target(self, endpoint) -> DockerVLLM:
        target = self.docker_targets.get(endpoint["management_id"])
        if target is None:
            raise ValueError("This Docker target is no longer configured on the server.")
        return target

    async def _base_url_for_model(self, model: str) -> str:
        endpoint = resolve_endpoint(self, model)
        if endpoint is not None:
            if self._uses_docker(endpoint):
                return endpoint["base_url"].rstrip("/")
            if endpoint.get('management_id') and self._nemoclaw_runtime is not None:
                url = await self._nemoclaw_runtime.base_url_for_model(endpoint['management_id'])
                if not url:
                    raise ValueError('The endpoint management target is not configured.')
                return url.rstrip('/')
            return endpoint['base_url'].rstrip('/')
        route = getattr(self, '_connection_routes', {}).get(model)
        if route and not route['managed']:
            return route['base_url']
        if self._nemoclaw_runtime is not None:
            runtime_url = await self._nemoclaw_runtime.base_url_for_model(model)
            if runtime_url:
                return runtime_url.rstrip("/")
        return self._model_base_urls.get(model, self._base_url)

    async def scale_down_idle_models(self, *, include_persistent: bool = False) -> dict[str, Any]:
        """Scale NemoClaw-hosted vLLM models down to zero replicas."""
        if self._nemoclaw_runtime is None:
            return {"enabled": False, "scaled_down": [], "errors": []}
        return await self._nemoclaw_runtime.scale_down_idle_models(include_persistent=include_persistent)

    async def scale_down_models_except(
        self,
        keep_models: set[str] | None = None,
        *,
        include_persistent: bool = False,
    ) -> dict[str, Any]:
        """Scale non-selected NemoClaw-vLLM models down to zero replicas."""
        if self._nemoclaw_runtime is None:
            return {"enabled": False, "scaled_down": [], "errors": []}
        targets = set()
        for model in keep_models or set():
            row = resolve_endpoint(self, model)
            if row is None:
                targets.add(model)
            elif row.get('management_id'):
                targets.add(row['management_id'])
        return await self._nemoclaw_runtime.scale_down_models_except(
            targets,
            include_persistent=include_persistent,
        )

    async def prepare_model(self, model: str) -> None:
        """Ensure an on-demand NemoClaw-hosted model is serving before inference timeout starts."""
        endpoint = resolve_endpoint(self, model)
        if endpoint is not None:
            if self._uses_docker(endpoint):
                return  # Only explicit Load starts a standalone server.
            target = endpoint.get('management_id')
            if target:
                if self._nemoclaw_runtime is None or target not in self._nemoclaw_runtime._models:
                    raise ValueError('The endpoint management target is not configured.')
                await self._nemoclaw_runtime.ensure_model(target)
            return
        route = getattr(self, '_connection_routes', {}).get(model)
        if route and not route['managed']:
            return
        if self._nemoclaw_runtime is not None:
            await self._nemoclaw_runtime.ensure_model(model)

    async def load_model(self, model: str) -> dict[str, Any]:
        """Load the selected server and verify the exact served model."""
        endpoint = resolve_endpoint(self, model)
        if self._uses_docker(endpoint):
            await self._docker_target(endpoint).set_running(endpoint, True)
            result = {"enabled": True, "model": endpoint["management_id"], "loaded": True}
        elif endpoint is not None:
            if not endpoint.get('management_id') or self._nemoclaw_runtime is None:
                raise ValueError('This endpoint has no startup/shutdown management target.')
            result = await self._nemoclaw_runtime.load_model(endpoint['management_id'])
        elif self._nemoclaw_runtime is None:
            return {"enabled": False, "model": model, "loaded": False}
        else:
            result = await self._nemoclaw_runtime.load_model(model)
        if not result.get('loaded'):
            raise RuntimeError('Model is not ready; deployment availability was not confirmed.')
        # A restarted Kubernetes API can return persisted availability from
        # before shutdown. Confirm the actual configured serving route too.
        await self._wait_for_loaded_endpoint(model, endpoint)
        if endpoint is not None:
            self._probe_epoch += 1
            self._serving[endpoint["id"]] = (deepcopy(endpoint), monotonic() + 12)
        return result

    async def _wait_for_loaded_endpoint(self, model: str, endpoint: dict[str, Any] | None) -> None:
        expected = endpoint['model'] if endpoint is not None else model
        token = endpoint_token(self, endpoint) if endpoint is not None else self._api_key
        headers = {'Authorization': f'Bearer {token}'} if token else {}
        loop = asyncio.get_running_loop()
        docker = self._docker_target(endpoint) if self._uses_docker(endpoint) else None
        startup_budget = getattr(self._nemoclaw_runtime, 'startup_timeout_s', 1200 if docker else self._timeout_s)
        deadline = loop.time() + max(0.01, startup_budget)
        async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as client:
            while loop.time() < deadline:
                try:
                    url = await self._base_url_for_model(model)
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        break
                    async with asyncio.timeout(remaining):
                        response = await client.get(f'{url}/models', headers=headers, timeout=min(10.0, remaining))
                    response.raise_for_status()
                    if _reports_serving(response.json(), expected):
                        return
                except (httpx.HTTPError, ValueError, TimeoutError):
                    pass
                if docker:
                    info = await docker.inspect_info(endpoint)
                    state = info["State"]["Status"]
                    if state != "running":
                        detail = await docker.startup_detail(info)
                        raise RuntimeError(detail or f"The vLLM container stopped during startup (state {state}).")
                await asyncio.sleep(min(1.0, max(0.0, deadline - loop.time())))
        raise RuntimeError('Model is not ready; its serving endpoint did not report the configured model.')

    async def unload_model(self, model: str) -> dict[str, Any]:
        """Stop only the server assigned to the requested registration."""
        endpoint = resolve_endpoint(self, model)
        if endpoint is not None:
            if self._uses_docker(endpoint):
                await self._docker_target(endpoint).set_running(endpoint, False)
                result = {"enabled": True, "model": endpoint["management_id"], "unloaded": True}
            elif not endpoint.get('management_id') or self._nemoclaw_runtime is None:
                raise ValueError('This endpoint has no startup/shutdown management target.')
            else:
                result = await self._nemoclaw_runtime.unload_model(endpoint['management_id'])
            self._probe_epoch += 1
            for key, row in self._endpoint_routes.items():
                if row.get("management_id") == endpoint["management_id"]:
                    self._serving.pop(key, None)
            return result
        if self._nemoclaw_runtime is None:
            return {"enabled": False, "model": model, "unloaded": False}
        return await self._nemoclaw_runtime.unload_model(model)

    async def _docker_status(self, key, row):
        ref = endpoint_ref(key)
        status = dict(model=ref, endpoint_id=key, management_id=row["management_id"],
                      served_model=row["model"], loaded=False, state="unknown")
        try:
            target = self._docker_target(row)
            info = await target.inspect_info(row)
            state = info["State"]["Status"]
            if state in {"exited", "created"}:
                return {**status, "state": "unloaded"}
            if state != "running":
                return {**status, "error": f"Container state: {state}"}
            # A running process may still be loading weights. Never start it on a poll.
            try:
                async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as client:
                    if await self._probe_serving(client, ref, row, lambda: True):
                        return {**status, "state": "loaded", "loaded": True}
            except (httpx.HTTPError, TimeoutError):
                pass
            return {**status, "state": "loading", "progress": await target.startup_detail(info)}
        except (RuntimeError, ValueError, OSError) as exc:
            return {**status, "error": str(exc)}

    async def managed_model_statuses(self) -> dict[str, Any]:
        """Report each managed server under its registered endpoint ID."""
        endpoints = getattr(self, '_endpoint_routes', None)
        result = (await self._nemoclaw_runtime.model_statuses() if self._nemoclaw_runtime
                  else {"enabled": False, "models": []})
        if endpoints is not None:
            by_target = {row['model']: row for row in result.get('models', [])}
            result = {**result, 'models': [
                {**by_target[row['management_id']], 'model': endpoint_ref(key),
                 'endpoint_id': key, 'served_model': row['model'], 'management_id': row['management_id']}
                for key, row in endpoints.items() if row.get('management_id') in by_target]}
            standalone = await asyncio.gather(*(self._docker_status(key, row) for key, row in endpoints.items()
                                                if self._uses_docker(row)))
            if standalone:
                result["enabled"] = True
                result["models"].extend(standalone)
        return result

    @routed_completion
    async def complete(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        metadata: dict[str, Any] | None = None,
        images: list[LLMImageInput] | None = None,
        reference_check: Callable[[], Any] | None = None,
        harness_pre_send: Callable[[], None] | None = None,
        tool_request: NativeToolRequest | None = None,
        response_timeout_s: float | None = None,
        inverse_route_schema: InverseRouteResponseSchema | None = None,
    ) -> LLMResponse:
        response_format = self._response_format_for_metadata(metadata)
        on_prefix = None
        if inverse_route_schema is not None:
            from agents.core.orchestrator.experiment_route import InverseRouteResponseSchema, route_observer
            if (not isinstance(inverse_route_schema, InverseRouteResponseSchema) or not metadata
                    or metadata.get("task_type") != "orchestrator_plan" or images or reference_check is not None):
                raise ValueError("Invalid inverse-route schema binding.")
            if 'graph_edit' in inverse_route_schema.schema.get('properties', {}):
                on_prefix = route_observer.get()
            # The owner supplies this session's registered vocabulary separately from the operator's text.
            response_format = {"type": "json_schema", "json_schema": {
                "name": "ax4lab_inverse_route", "strict": True, "schema": inverse_route_schema.schema}}
        endpoint = resolve_endpoint(self, model)
        if images and endpoint is not None and not endpoint.get('capabilities', {}).get('vision', False):
            raise ValueError('This endpoint is not configured for image input.')
        base_url = await self._base_url_for_model(model)
        if reference_check is not None:
            if not endpoint:
                raise ValueError("Missing registered destination.")
            if base_url.rstrip("/") != endpoint["base_url"].rstrip("/"):
                target = endpoint.get("management_id")
                if not (target and is_loopback_url(endpoint["base_url"])
                        and isinstance(self._nemoclaw_runtime, NemoClawVLLMRuntime)
                        and await self._nemoclaw_runtime.verifies_local_url(target, base_url)):
                    raise ValueError("Managed attachment destination differs from the registered endpoint.")

        payload: dict[str, Any] = {
            "model": endpoint['model'] if endpoint is not None else model,
            "stream": on_prefix is not None,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": openai_user_content(user_prompt, images)},
            ],
        }
        max_tokens = self._max_tokens_for_metadata(metadata)
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if response_format is not None:
            payload["response_format"] = response_format
        if tool_request is not None:
            if response_format is not None or (reference_check is not None and (
                    not is_chat_request(tool_request) or images or (metadata or {}).get("task_type") != "orchestrator_plan")):
                raise ValueError("Native calls cannot replace a fixed response contract")
            tool_request.apply(payload)
        if metadata:
            payload["metadata"] = metadata

        headers = {"Content-Type": "application/json"}
        route = getattr(self, '_connection_routes', {}).get(model)
        token = endpoint_token(self, endpoint) if endpoint is not None else (
            route['access_token'] if route and not route['managed'] else self._api_key)
        if token:
            headers["Authorization"] = f"Bearer {token}"

        # A consent-bound loopback request must not acquire an external proxy from the host environment.
        local_transport = {"trust_env": False} if reference_check is not None and is_loopback_url(endpoint["base_url"]) else {}
        timeout = (httpx.Timeout(self._timeout_s, read=response_timeout_s)
                   if response_timeout_s is not None else self._timeout_s)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, **local_transport) as client:
            if reference_check is not None:
                reference_check()
            if harness_pre_send is not None:
                harness_pre_send()
            url = f"{base_url}/chat/completions"
            if on_prefix is not None:
                async with client.stream("POST", url, json=payload, headers=headers) as response:
                    response.raise_for_status()
                    data = await _read_route_stream(response, on_prefix)
            else:
                response = await client.post(url, json=payload, headers=headers)
                # An 8k endpoint may reject the normal 4k curation allocation
                # before generation. Preserve all evidence and the 4k default
                # elsewhere. Never repeat a tool, pinned call or explicit limit.
                if (response.status_code == 400 and tool_request is None and not images
                        and reference_check is None and harness_pre_send is None
                        and (metadata or {}).get("task_type") == "knowledge_query"
                        and "max_tokens" not in metadata and max_tokens == 4096
                        and "maximum context length" in response.text.lower()):
                    response = await client.post(url, json={**payload, "max_tokens": 2048}, headers=headers)
                response.raise_for_status()
                data = tool_request.decode_http_body(response, model=model) if tool_request is not None else response.json()

        usage = data.get("usage") or {}
        if tool_request is not None and not isinstance(usage, dict):
            usage = {}
        LOG.info("LLM usage task=%s model=%s prompt_tokens=%s completion_tokens=%s total_tokens=%s",
                 (metadata or {}).get("task_type", "unknown"), model,
                 usage.get("prompt_tokens"), usage.get("completion_tokens"), usage.get("total_tokens"))

        if tool_request is not None:
            text, calls = tool_request.parse_response(data, model=model)
            return LLMResponse(text=text, model=model, raw=data, tool_calls=calls)
        content = ""
        choices = data.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message") if isinstance(choices[0], dict) else None
            if isinstance(message, dict):
                content = str(message.get("content", ""))
        return LLMResponse(text=content, model=model, raw=data)
