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
  - runtime/graphs/modules/design/module.yaml
  - runtime/orchestrator/langgraph_runtime.py
  - runtime/app/routes/run_control.py
  - runtime/app/control/contracts.py
  - runtime/agents/design/decision.py
  - runtime/agents/design/execution.py
  - runtime/agents/harness/integration.py
  - runtime/agents/harness/owner_decision.py
  - runtime/agents/harness/owner_lifecycle.py
  - runtime/agents/harness/projection.py
  - runtime/deploy/nemoclaw-vllm.yaml
  - runtime/agents/harness/tasks.py
  - runtime/agents/core/knowledge/context.py
  - runtime/mcp_tools/tool_registry.py
  - runtime/app/bootstrap.py
  - runtime/backends/llm_backend.py
  - runtime/backends/endpoint_routes.py
  - runtime/backends/llm_lease.py
  - runtime/app/llm_connections.py
  - runtime/app/main.py
  - runtime/web/static/module_execution_editor.js
  - runtime/app/tool_evidence.py
  - runtime/web/static/tool_evidence.js
  - runtime/app/virtual_lab_progress.py
last_verified: 2026-12-22
verified_against: d6df050
related_docs:
  - docs/gui/gui.md
  - docs/gui/artifact_preservation.md
  - docs/concepts/agent_harness.ko.md
  - system/runtime/agent_harness.md
  - docs/tutorials/user_manual.en.md
  - system/modularity.md
  - system/runtime/evidence/agent_harness_validation.md
  - system/runtime/evidence/owner_task_lifecycle_validation.md
  - system/runtime/evidence/native_design_tools_validation.md
  - system/runtime/llm_concurrency.md
  - system/runtime/runtime_ide.md
  - system/runtime/three_level_control_model.md
  - system/runtime/api_keys.md
  - system/specs/2026-12-07-module-local-agent-harness.md
supersedes: []
-->

# Agent Harness in AX4LAB

[한국어](agent_harness.ko.md) · [Jupyter workshop](../tutorials/harness_workshop.en.md)

## Summary

An agent harness is the software around a model that makes its output usable in
a task. AX4LAB distributes this work across the experiment runtime, agent
modules, and shared services.

| Term | What it does |
|---|---|
| **Model** | Generates an inference response from supplied inputs. Its output is not itself a validated decision, permission, or observed result. |
| **Agent** | Owns a role in the experiment, such as Design or Vision. It receives a task, may consult a model, and returns a result under its own contract. |
| **Harness** | Prepares the task context, calls the model, checks the response, and dispatches permitted actions or returns evidence. It can be implemented across several components. |

## Scope

This reference explains the shared runtime and owner-native decisions.
The installed modules explicitly select their protocol; older configurations
without an enabled declaration retain text-JSON behavior. Native calls do not
change experiment-stage order or grant device authority.

## Source of Truth

- The [closed-loop graph](../../runtime/graphs/configs/atr_closed_loop.yaml),
  [Design module declaration](../../runtime/graphs/modules/design/module.yaml),
  and [LangGraph runtime](../../runtime/orchestrator/langgraph_runtime.py)
  define what runs and when an agent result becomes a handoff.
- [Design execution](../../runtime/agents/design/execution.py),
  [harness integration](../../runtime/agents/harness/integration.py), and the
  [task coordinator](../../runtime/agents/harness/tasks.py) define task scope,
  endpoint pinning, and lifecycle records.
- [Runtime bootstrap](../../runtime/app/bootstrap.py),
  [LLM lease](../../runtime/backends/llm_lease.py), and
  [endpoint routing](../../runtime/backends/endpoint_routes.py) define shared
  capacity and model routing. [API registration](../../runtime/app/main.py),
  [run controls](../../runtime/app/routes/run_control.py) and the
  [IDE trace filter](../../runtime/web/static/module_execution_editor.js)
  define which surfaces expose which records.

## Current Contracts

The [Orchestration Plan](../../system/runtime/langgraph_runtime.md) controls
experiment-stage order, transitions, and handoffs. Within an invoked stage,
the agent's own code handles decisions and validation. A module-local decision
does not change the graph or grant another stage or device authority.

All ten installed graph owners (Orchestrator, Design, Specimen, Vision,
Manipulation, Equipment, Analysis, Knowledge, BO and Guardian) track each bound
invocation as one task, whether or not it calls a model. Standalone chat,
curation, approvals and inline safety gates are not graph invocations.

| Responsibility | Current AX4LAB boundary |
|---|---|
| Task and decision | The graph invokes the relevant agent contract. Owner-specific code prepares inputs, calls the model where applicable, validates the decision, and returns a result. [Design](../../runtime/agents/design/decision.py) accepts either text-JSON proposals or explicitly enabled native tool calls through the same owner checks. |
| Module tools and effects | Module configuration and owner code determine eligible actions; the registered [ToolRegistry](../../runtime/mcp_tools/tool_registry.py) dispatches tool requests. Device effects stay behind the existing [Device Bridges](../../system/device_bridges/README.md) and their gates. |
| Context and evidence | Current run inputs and owner-scoped [Knowledge references](../../system/knowledge/runtime_reference_safety.md) can inform a decision. A retrieved passage is neither present-run evidence nor authority to change acceptance criteria. |
| Model calls | Shared [backend adapters](../../runtime/backends/llm_backend.py) expose `text`, `model`, provider `raw` data and normalized `tool_calls`. Native requests carry schemas and assistant/tool history through the existing API or vLLM route. A proposed call is still subject to owner validation, not direct device dispatch. |

There are two independent limits. The task coordinator admits two runnable agent
tasks across module contexts; the shared [LLM lease](../../system/runtime/llm_concurrency.md)
admits two inference calls. Two independently submitted Design sessions can
overlap; a third queues. One Design run does not create an extra model worker
or advance a second experiment stage.

## Current Data Flow

Design still follows `prepare → decide → finalize / owner_review`. With the
harness enabled, its existing decision processes a detached snapshot inside
one child task of the tracked Design invocation. The live Design inputs are checked through the actual
experiment-state merge; an obsolete result cannot become a handoff.

With `module.harness.tool_protocol: native`, the model may request candidate
and history inspections together. Their results return with matching call IDs;
acceptance or owner review must be a separate, single proposal. This can reduce
model round trips for independent reads. It does not make dependent steps run
in parallel or guarantee faster inference. The schema default remains `json`;
installed native declarations select it explicitly.

Task lifecycle records go to the run event bus. The Design report links the
decision to its task journal when a task was admitted. The Runtime IDE's
scoped node list shows graph traces, not task records. A completed task returned
a decision; it did not necessarily select a candidate.

### Other owners

Orchestrator, Specimen, Vision, Manipulation, Equipment, Analysis, Knowledge
and BO use the shared owner-decision adapter for their actual action choices.
It sends only the current owner-approved tools and converts a valid native
response into the existing decision contract. Existing evidence checks and
dispatch remain in charge; a proposed device action is not executed by the
adapter.

For example, ORC can suggest a first pickup station and a printer count from
the [reviewed workcell](workcell.md). Manipulation can request the saved RS
setup and task; Equipment can choose a configured program. Each owner checks
the proposal against the current configuration. A model response alone cannot
reserve a printer, approve a run or certify that a task succeeded.

These checkpoints run inside their graph owner's task; each inference call
does not create a child task. They share the two-call inference limit,
endpoint pinning and request-local context admission. Existing read loops remain loops; an
approval checkpoint still makes one selection. Guardian advisory text and
fixed-schema authoring keep their original formats rather than fake tools.

### Read a model response and a runtime request

In **Live → Backend**, select ORC for the run or a specialist for that agent's scope. **Virtual Lab → Progress** shows evidence for one recorded cycle. Check the scope above **도구 기록** before comparing totals.

| Counter | Recorded event | Interpretation |
|---|---|---|
| Native 응답 | `native_model_response`, or older function and provider receipts | Counts a grouped model response once, even when it names multiple independent reads. Older receipts can identify a function or only a `tool_calls` finish reason. |
| 도구 실행 요청 | `tool_started` | Counts requests made by the runtime, including deterministic code. A request may be refused or fail. |
| 그중 상태 조회 | `tool_started` with a tool ending in `.status` | A subset of runtime requests. Repeated status checks can concern one printer job. |

When grouped receipts are present for an execution, they take precedence over legacy entries to prevent double counting. **미확인** means that the archive cannot establish a direct model call. A partial read can omit events. [The summary endpoint](../../runtime/app/tool_evidence.py) returns aggregate counts for `GET /api/runs/{run_id}/tool-evidence` without exposing argument bodies or confirming commands.

In the [450 trial](../gui/gui.md#physical-and-virtual-evidence), Design recorded `inspect_candidate` and `accept_candidate`. Equipment recorded native finish reasons for selection and terminal review. Its 15 runtime starts accompanied **one compression**. To establish the actual effect, follow the execution receipt, test number and CSV through [the artifact archive](../gui/artifact_preservation.md).

## Interfaces and Schemas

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

## Compatibility Boundaries

An installed agent defines the inputs it depends on and the checks its result
must pass. A plan can narrow its tools, but cannot install a tool or waive a
stage check. A change to a tracked input invalidates a queued decision.

If a device stops responding, an action may already have started. Check
[workcell ownership](workcell.md) before intervening. Do not submit the same
approval again. Restarting the server does not clear a claim.

When the inference harness is off, the owner keeps its previous decision and routing policy.
When enabled, it pins the first configured registered vLLM or OpenAI
endpoint and does not fall back to another one. See
[Agent decision runtime](../../system/runtime/agent_harness.md) for the exact
`module.harness` YAML, endpoint checks, and journal inspection calls.

## Limitations and Known Gaps

Decision and validation paths remain owner-specific. The scheduler does not
provide task-control endpoints or model-assisted summarization. Read
`task_snapshots` on the existing `GET /api/runs/{run_id}` after a refresh.
After restart an unfinished durable record is interrupted, not resumed.
Cancellation is not confirmation that equipment stopped. Native calls
cover the documented owner choices, not arbitrary ToolRegistry operations or
every prose/authoring call. The selected endpoint must support native tools.

Equipment receives current test conditions, scoped specimen/placement and stop
evidence; terminal review adds the actual execution, CSV checks and screen.
Unchanged fabrication history can be referenced within the same live workflow.
The original audit remains available, and oversized evidence is held for review.

## Model memory

Two calls share one model's weights. Each active request needs its own token
cache; two calls therefore do not mean two model copies. The local deployment
sets an explicit 8 GiB KV reservation while retaining the 32K request window.
This is deployment configuration, not a GUI quality level. Other models and
hardware require their own capacity check. The
[validation record](../../system/runtime/evidence/all_agent_native_kv_validation.md)
separates cache reservation, measured usage and unified host memory.

## Verification

The [isolated lifecycle validation](../../system/runtime/evidence/owner_task_lifecycle_validation.md)
describes the graph and API contracts at `81c4755`, not a deployed run.
See the [owner-native and cache validation record](../../system/runtime/evidence/all_agent_native_kv_validation.md)
for current coverage, measured results and deployment status.

[Harness validation at `fd4619f`](../../system/runtime/evidence/agent_harness_validation.md)
records the original disconnected Design graph and endpoint tests, their conditions
and reproduction commands. They do not establish deployment, live model access, an
operating experiment run, or device motion.

The [native-tool evidence](../../system/runtime/evidence/native_design_tools_validation.md)
records the implementation and real Gemma4 comparison at `6766812`, then the
response-validation fixes and default-prompt recheck at `2fc94c8`. Both protocols
accepted the same candidate; native combined two independent reads into one
response. This was a small read-only check, not a deployed experiment or a
general performance benchmark.

## Related Documents

- [Agent decision runtime](../../system/runtime/agent_harness.md) — configuration, owner checkpoints, and Design task receipts.
- [Runtime IDE](../../system/runtime/runtime_ide.md) — graph traces and operator-visible evidence.
- [Three-Level Control Model](../../system/runtime/three_level_control_model.md) and [Modularity Reference](../../system/modularity.md) — responsibility boundaries.
- [Module-local harness design](../../system/specs/2026-12-07-module-local-agent-harness.md) — design decisions and later milestones, not implementation evidence.
