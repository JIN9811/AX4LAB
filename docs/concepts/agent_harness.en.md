<!-- atr-doc
doc_type: reference
subtype: system
status: active
authority: descriptive
audience: [researcher, reviewer, operator, developer]
scope: [agent_execution, model_connections]
summary: Explains an agent harness and identifies where those responsibilities reside in the current AX4LAB runtime.
source_of_truth:
  - runtime/graphs/configs/atr_closed_loop.yaml
  - runtime/graphs/modules
  - runtime/orchestrator/langgraph_runtime.py
  - runtime/agents/base_agent.py
  - runtime/agents/design/decision.py
  - runtime/agents/core/knowledge/context.py
  - runtime/mcp_tools/tool_registry.py
  - runtime/backends/llm_backend.py
  - runtime/backends/endpoint_routes.py
  - runtime/backends/llm_lease.py
  - runtime/app/llm_connections.py
  - runtime/app/main.py
last_verified: 2026-12-07
verified_against: 18ec530
related_docs:
  - docs/concepts/agent_harness.ko.md
  - docs/tutorials/user_manual.en.md
  - system/runtime/three_level_control_model.md
  - system/runtime/api_keys.md
  - system/specs/2026-12-07-module-local-agent-harness.md
supersedes: []
-->

# Agent Harness in AX4LAB

[한국어](agent_harness.ko.md)

## Summary and scope

An agent harness is the software around a model that makes its output usable in
a task. AX4LAB already distributes this work across the experiment runtime,
agent modules, and shared services. This reference explains those existing
responsibilities; it does not describe a unified harness that has been deployed.

| Term | What it does |
|---|---|
| **Model** | Generates an inference response from supplied inputs. Its output is not itself a validated decision, permission, or observed result. |
| **Agent** | Owns a role in the experiment, such as Design or Vision. It receives a task, may consult a model, and returns a result under its own contract. |
| **Harness** | Prepares the task context, calls the model, checks the response, and dispatches permitted actions or returns evidence. It can be implemented across several components. |

## Where the work happens today

The [Orchestration Plan](../../system/runtime/langgraph_runtime.md) controls
experiment-stage order, transitions, and handoffs. Within an invoked stage,
the agent's own code handles decisions and validation. A module-local decision
does not change the graph or grant another stage or device authority.

| Responsibility | Current AX4LAB boundary |
|---|---|
| Task and decision | The graph invokes the relevant agent contract. Owner-specific code prepares inputs, calls the model where applicable, validates the decision, and returns a result. For example, [Design](../../runtime/agents/design/decision.py) parses and validates a JSON request from model response text. |
| Module tools and effects | Module configuration and owner code determine eligible actions; the registered [ToolRegistry](../../runtime/mcp_tools/tool_registry.py) dispatches tool requests. Device effects stay behind the existing [Device Bridges](../../system/device_bridges/README.md) and their gates. |
| Context and evidence | Current run inputs and owner-scoped [Knowledge references](../../system/knowledge/runtime_reference_safety.md) can inform a decision. A retrieved passage is neither present-run evidence nor authority to change acceptance criteria. |
| Model calls | Shared [backend adapters](../../runtime/backends/llm_backend.py) expose `LLMResponse` with `text`, `model`, and provider `raw` data. This interface does not expose a normalized provider-native `tool_calls` field; owner-specific JSON decisions and registered tool dispatch are separate. |

The shared [LLM lease](../../system/runtime/llm_concurrency.md) admits up to two
concurrent inference calls. That is a limit on leased calls, not a promise to
run two complete agent tasks, advance two experiment stages, or execute two
device actions at once.

## Model endpoints and task APIs

AX4LAB routes inference through registered local or external endpoints. The
orchestrator and worker roles select endpoint IDs and may have configured
fallbacks. AX4LAB passes `endpoint:<id>` internally; the backend resolves
the served model ID at the HTTP boundary.

| Identifier | What it identifies |
|---|---|
| **Endpoint ID** | A stable AX4LAB registration. Two endpoints may serve the same model while retaining separate URLs and credentials. |
| **Served model ID** | The model name the inference server expects in a request. It is not the identity of the registration or the managed server. |
| **Management ID** | An optional configured server-management target. An external endpoint without such a target can be registered without AX4LAB starting or stopping its server. |

A model endpoint receives an inference request. An AX4LAB task or run API, such
as `POST /api/run/start`, instead submits work to AX4LAB's own controller and
run contracts. The `/api/runtime/llm-connections` routes manage connection
settings; they do not submit experiment tasks. The
[operator manual](../tutorials/user_manual.en.md#before-using-model-backed-controls)
covers setup, and the [endpoint reference](../../system/runtime/api_keys.md#connection-editor-and-endpoint-binding)
covers registration, routing, and credential boundaries.

## Limits and further reading

The components above share some services, but their decision and validation
paths remain owner-specific. The separate [module-local harness design](../../system/specs/2026-12-07-module-local-agent-harness.md)
is a proposal for making that boundary more consistent, not evidence of an
implemented common task API, tool-call protocol, or scheduler. For current
responsibilities, see the [Three-Level Control Model](../../system/runtime/three_level_control_model.md)
and [Modularity Reference](../../system/modularity.md).

## Verification

Source inspection against AX4LAB `18ec530` on 2026-12-07. No service restart,
model endpoint call, experiment launch, or device motion was needed to inspect
these contracts. This document does not establish live endpoint or device readiness.
