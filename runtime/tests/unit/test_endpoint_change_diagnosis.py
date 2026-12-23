"""Offline tests for native orchestration endpoint changes. Never contact a model."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from agents.harness.integration import EndpointBindingChanged, OwnerEndpointPin
from backends.openai_client import OpenAIBackend
from test_orchestrator_decision import context, decision, state
from test_owner_native_decisions import route


@pytest.mark.parametrize("change,category", [
    ("reference", "endpoint_reference"), ("client", "backend_instance"),
    ("resolution", "route_unavailable"), ("removed", "registration_unavailable"),
    ("model", "endpoint_model"), ("access_token", "endpoint_credentials"),
    ("base_url", "endpoint_address"), ("capabilities", "endpoint_capabilities"),
    ("label", "registration"), ("_api_key", "backend_credentials"),
    ("_base_url", "backend_address"), ("_project", "account_scope"),
    ("_api_routing_enabled", "routing_policy"),
])
def test_only_controlled_binding_categories_escape(change, category):
    row = {"provider": "vllm", "model": "private-model", "base_url": "https://private-address.invalid"}
    backend = SimpleNamespace(_endpoint_routes={"private-endpoint": row})
    destination = ["vllm", backend, "endpoint:private-endpoint"]

    def resolve():
        if not destination:
            raise ValueError("private-lookup-error")
        return destination

    pin = OwnerEndpointPin(resolve, lambda: None)
    pin.check()
    if change == "reference":
        destination[-1] = "endpoint:private-new"
    elif change == "client":
        destination[1] = SimpleNamespace(**vars(backend))
    elif change == "resolution":
        destination.clear()
    elif change == "removed":
        backend._endpoint_routes.clear()
    elif change.startswith("_"):
        setattr(backend, change, "private-value")
    else:
        row[change] = "private-value"
    with pytest.raises(EndpointBindingChanged) as caught:
        pin.check()
    assert f"category={category}," in str(caught.value)
    assert "private-" not in str(caught.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("when,category,posts_expected", [
    ("before_http", "provider", 0), ("after_inference", "endpoint_credentials", 1),
    ("stable", None, 1),
])
async def test_planning_review_detects_route_changes_without_dispatch(tmp_path, monkeypatch, when, category, posts_expected):
    def choice(*_):
        return "prepare_handoff", {"candidate": "design", "reason": "checked", "evidence_refs": ["context:a"]}

    def on_reply(_):
        if when == "after_inference":
            row["access_token"] = "private-rotated"

    ctx, posts = route("orchestrator", tmp_path, monkeypatch, choice,
                       edit=lambda config: config.pop("llm"), mutate=on_reply)
    base = ctx._base
    backend = base.primary_backend
    row = backend._endpoint_routes["alpha"]
    row["id"] = "alpha"
    backend._serving["alpha"] = (dict(row), float("inf"))
    if when == "before_http":
        api = OpenAIBackend(api_key="private-key")
        api._endpoint_routes = {"alpha": {"provider": "openai", "model": "private-remote",
            "base_url": "https://private-remote.invalid", "access_token": "private-key"}}
        base.backend_fallbacks["vllm"] = "openai"
        base.fallback_backends["vllm"] = api
        init = httpx.AsyncClient.__init__

        def expire(self, *args, **kwargs):
            backend._serving.clear()
            init(self, *args, **kwargs)

        monkeypatch.setattr(httpx.AsyncClient, "__init__", expire)
    handoff = AsyncMock(return_value={"ok": True})
    result = await decision.decide_orchestration(
        state(), ctx, context=context(), handlers={"prepare_handoff": handoff})
    assert len(posts) == posts_expected
    if category is None:
        assert result["status"] == "prepared", result
        handoff.assert_awaited_once_with({"candidate": "design"})
    else:
        handoff.assert_not_awaited()
        assert result["status"] == "failed" and not result["trace"]
        assert f"category={category}, phase={when}" in result["reason"]
        assert not result.get("review_transient")
        assert "private-" not in json.dumps(result)
