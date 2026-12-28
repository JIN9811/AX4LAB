"""Controlled model I/O and a passive tap on the installed task coordinator."""
import json
from dataclasses import asdict

from agents.harness.tasks import HarnessCoordinator
from backends.llm_backend import LLMResponse
from backends.tool_calling import LLMToolCall


class TeachingEndpoint:
    """Only the model reply is scripted. The owner validates and dispatches it."""
    supports_native_tools = True
    _endpoint_routes = {
        "classroom": {"provider": "vllm", "model": "controlled", "base_url": "https://classroom.invalid/v1"}
    }

    def __init__(self, proposals):
        self.proposals = iter(proposals)
        self.sent = []

    async def complete(self, *, tool_request, harness_pre_send=None, **kwargs):
        if harness_pre_send:
            harness_pre_send()
        name, arguments = next(self.proposals)
        self.sent.append({
            "proposal": name,
            "available": [entry["function"]["name"] for entry in tool_request.tools],
        })
        call = LLMToolCall(f"step-{len(self.sent)}", name, json.dumps(arguments))
        return LLMResponse(text="", model="controlled", tool_calls=(call,))


class ObservedCoordinator(HarnessCoordinator):
    """Read the same scope and ordered inputs that the graph gives the worker."""
    async def run(self, scope, spec, **kwargs):
        self.binding = asdict(scope)
        self.payload = json.loads(spec.payload["ordered_inputs"])
        return await super().run(scope, spec, **kwargs)
