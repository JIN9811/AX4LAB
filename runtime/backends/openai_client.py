"""
File purpose:
- Async OpenAI Chat Completions client for API-key based AX4LAB deployments.

Key classes/functions:
- OpenAIBackend

Inputs/outputs:
- Input: model id and prompts
- Output: normalized LLMResponse containing chat completion text

Dependencies:
- httpx.AsyncClient
- backends.llm_backend.BaseLLMBackend

Modification guide:
- Safe places to edit: request payload parameters and response parsing
- Risky places to edit: OpenAI API endpoint contract
- Related files: app/bootstrap.py, configs/models.yaml, .env.example
"""

from __future__ import annotations

import os
import json
from copy import deepcopy
from typing import Any, Callable

import httpx

from backends.chat_cards import is_chat_request
from backends.llm_backend import routed_completion, BaseLLMBackend, LLMImageInput, LLMResponse, NativeToolRequest, openai_user_content
from backends.endpoint_routes import resolve_endpoint, endpoint_token
OPENAI_MAX_COMPLETION_TOKENS_BY_TASK = {
    "orchestrator_plan": 1800,
    "design_reasoning": 1200,
    "specimen_reasoning": 1200,
    "analysis_reasoning": 1000,
    "bo_policy": 1000,
    "knowledge_query": 4096,
    "guardian_reasoning": 1000,
    "tool_formatting": 512,
    "gui_helper": 512,
    "module_designer": 2200,
}


class OpenAIBackend(BaseLLMBackend):
    """LLM backend backed by OpenAI's API using an API key."""

    supports_native_tools = True

    def __init__(
        self,
        *,
        base_url: str = "https://api.openai.com/v1",
        timeout_s: float = 300.0,
        api_key: str | None = None,
        organization: str | None = None,
        project: str | None = None,
        reasoning_effort: str | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self._api_key_base_url = self._base_url
        self._metadata_base_url = self._base_url
        self._organization = organization or os.getenv("OPENAI_ORG_ID", "")
        self._project = project or os.getenv("OPENAI_PROJECT_ID", "")
        self._reasoning_effort = (reasoning_effort or os.getenv("OPENAI_REASONING_EFFORT", "")).strip()
        self._temperature = os.getenv("OPENAI_TEMPERATURE", "").strip()

    @staticmethod
    def _max_tokens_for_metadata(metadata: dict[str, Any] | None) -> int | None:
        if not isinstance(metadata, dict):
            return None
        explicit = metadata.get("max_completion_tokens", metadata.get("max_tokens"))
        if explicit is not None:
            try:
                return max(1, int(explicit))
            except (TypeError, ValueError):
                return None
        task_type = str(metadata.get("task_type", "")).strip()
        return OPENAI_MAX_COMPLETION_TOKENS_BY_TASK.get(task_type)

    @staticmethod
    def _response_format_for_metadata(metadata: dict[str, Any] | None) -> dict[str, Any] | None:
        if isinstance(metadata, dict):
            value = metadata.get("response_format")
            if isinstance(value, dict) and value.get("type") == "json_schema":
                spec = value.get("json_schema")
                planning_intent = (metadata.get("task_type") == "orchestrator_plan" and isinstance(spec, dict)
                                   and spec.get("name") == "experiment_behavior" and spec.get("strict") is True)
                if metadata.get("task_type") != "equipment_computer_use" and not planning_intent:
                    return None
                if len(json.dumps(value, allow_nan=False)) > 32768:
                    raise ValueError("Response schema exceeds metadata limit")
                return deepcopy(value)
        if isinstance(metadata, dict) and metadata.get("response_format") == "json_object":
            return {"type": "json_object"}
        return None

    @staticmethod
    def _message_text(value: Any) -> str:
        if isinstance(value, str):
            return value
        if isinstance(value, list):
            parts: list[str] = []
            for item in value:
                if isinstance(item, dict):
                    text = item.get("text") or item.get("content") or ""
                    if text:
                        parts.append(str(text))
            return "".join(parts)
        return str(value or "")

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
    ) -> LLMResponse:
        endpoint = resolve_endpoint(self, model)
        token = endpoint_token(self, endpoint)
        if not getattr(self, '_api_routing_enabled', True):
            raise RuntimeError('API routing is disabled.')
        if not token:
            raise RuntimeError("OPENAI_API_KEY is required for the openai backend.")
        if images and endpoint is not None and not endpoint.get('capabilities', {}).get('vision', False):
            raise ValueError('This endpoint is not configured for image input.')
        base_url = endpoint['base_url'].rstrip('/') if endpoint is not None else self._base_url

        payload: dict[str, Any] = {
            "model": endpoint['model'] if endpoint is not None else model,
            "stream": False,
            "messages": [
                {"role": "developer", "content": system_prompt},
                {"role": "user", "content": openai_user_content(user_prompt, images)},
            ],
        }
        max_tokens = self._max_tokens_for_metadata(metadata)
        if max_tokens is not None:
            payload["max_completion_tokens"] = max_tokens
        response_format = self._response_format_for_metadata(metadata)
        if response_format is not None:
            payload["response_format"] = response_format
        if tool_request is not None:
            if response_format is not None or (reference_check is not None and (
                    not is_chat_request(tool_request) or images or (metadata or {}).get("task_type") != "orchestrator_plan")):
                raise ValueError("Native calls cannot replace a fixed response contract")
            tool_request.apply(payload)
        if self._reasoning_effort:
            payload["reasoning_effort"] = self._reasoning_effort
        if self._temperature:
            try:
                payload["temperature"] = float(self._temperature)
            except ValueError:
                raise RuntimeError("OPENAI_TEMPERATURE must be a number when set.")

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        if self._organization and base_url == self._metadata_base_url:
            headers["OpenAI-Organization"] = self._organization
        if self._project and base_url == self._metadata_base_url:
            headers["OpenAI-Project"] = self._project

        async with httpx.AsyncClient(timeout=self._timeout_s, follow_redirects=False) as client:
            if reference_check is not None:
                reference_check()
            if harness_pre_send is not None:
                harness_pre_send()
            response = await client.post(
                f"{base_url}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            data = tool_request.decode_http_body(response, model=model) if tool_request is not None else response.json()

        if tool_request is not None:
            text, calls = tool_request.parse_response(data, model=model)
            return LLMResponse(text=text, model=model, raw=data, tool_calls=calls)
        content = ""
        choices = data.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message") if isinstance(choices[0], dict) else None
            if isinstance(message, dict):
                content = self._message_text(message.get("content", ""))
        return LLMResponse(text=content, model=model, raw=data)
