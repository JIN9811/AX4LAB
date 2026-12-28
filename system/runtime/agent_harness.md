<!-- atr-doc
doc_type: reference
subtype: runtime
status: active
authority: descriptive
audience: [developer, operator, reviewer]
scope: [module_execution, owner_decisions, inference]
summary: Two runnable graph-owner tasks and two inference leases track independent resources without changing experiment or device authority.
source_of_truth:
  - runtime/agents/harness/context.py
  - runtime/agents/harness/integration.py
  - runtime/agents/harness/owner_decision.py
  - runtime/agents/harness/owner_lifecycle.py
  - runtime/agents/harness/projection.py
  - runtime/deploy/nemoclaw-vllm.yaml
  - runtime/agents/harness/journal.py
  - runtime/agents/harness/session.py
  - runtime/agents/harness/tasks.py
  - runtime/graphs/schema.py
  - runtime/graphs/configs/atr_closed_loop.yaml
  - runtime/graphs/modules/design/module.yaml
  - runtime/agents/base_agent.py
  - runtime/agents/design/agent.py
  - runtime/agents/design/execution.py
  - runtime/agents/design/decision.py
  - runtime/agents/specimen/agent.py
  - runtime/agents/equipment/workflow.py
  - runtime/orchestrator/langgraph_runtime.py
  - runtime/agents/execution_graph.py
  - runtime/app/bootstrap.py
  - runtime/app/controller.py
  - runtime/app/main.py
  - runtime/app/routes/run_control.py
  - runtime/app/control/contracts.py
  - runtime/app/control/safety.py
  - runtime/app/safe_hot_reload.py
  - runtime/app/run_recovery.py
  - runtime/orchestrator/stage_admission.py
  - runtime/policies/guardian_gate.py
  - runtime/backends/endpoint_routes.py
  - runtime/backends/llm_lease.py
  - runtime/backends/vllm_client.py
  - runtime/backends/openai_client.py
  - runtime/backends/tool_calling.py
  - runtime/backends/prompt_registry.py
  - runtime/web/static/module_execution_editor.js
last_verified: 2026-12-08
verified_against: f2abea52e2e7dafc4352e6926ec09b382606eeb0
related_docs:
  - docs/concepts/agent_harness.en.md
  - docs/concepts/agent_harness.ko.md
  - system/runtime/evidence/agent_harness_validation.md
  - system/runtime/evidence/owner_task_lifecycle_validation.md
  - system/runtime/evidence/native_design_tools_validation.md
  - system/runtime/langgraph_runtime.md
  - system/runtime/llm_concurrency.md
  - system/runtime/runtime_ide.md
  - system/specs/2026-12-07-module-local-agent-harness.md
supersedes: []
-->

# Agent decision runtime

## Summary

Run the [Jupyter workshop](../../docs/tutorials/harness_workshop.en.md) to inspect profile projection, MCP receipts and the Design handoff. [한국어 실습](../../docs/tutorials/harness_workshop.ko.md)

Lessons 10–12 share the installed graph bindings, design providers and report writer.
The workshop uses its own room for configuration and generated results. Lesson 11
generates synthetic responses locally. Lesson 12 reads the last completed ZIP or
the bundled example using the installed analysis code. The optional native review
in lesson 01 uses the selected model endpoint. The workshop never submits a Live run.

All ten installed graph owners opt into `module.owner_task_lifecycle`. Each
bound graph invocation is one `module.invocation` task. Its original coroutine
returns the owner's typed result. A tracked Design invocation can also contain
one detached `module.decision` child at `design.decide`. No extra graph node,
inference, endpoint, approval or device authority is implied by either record.

## Scope

The existing Design graph still prepares candidates, then either finalizes an
accepted decision or sends it for owner review. The harness does not add an
outer graph stage, a model call, equipment permissions, or a background
experiment.

## Source of Truth

| Change | Owner | Invariant |
|---|---|---|
| HTTP surface | [Composition](../../runtime/app/main.py) → [run routes](../../runtime/app/routes/run_control.py) | Mount handlers on the existing app in dispatch order. Route imports must not start a runtime or open a device. |
| Session | [Controller](../../runtime/app/controller.py) → [admission](../../runtime/app/control/contracts.py) and [stop/recovery](../../runtime/app/control/safety.py) | Controller capabilities share one session, locks and pending handoff. They do not own separate queues. |
| Stage execution | [Run loop](../../runtime/orchestrator/langgraph_runtime.py) → [stage admission](../../runtime/orchestrator/stage_admission.py), [module steps](../../runtime/orchestrator/module_steps.py), [artifacts](../../runtime/orchestrator/stage_artifacts.py) | Validate the current run and approval before execution. Artifact publication is not approval. |
| Safety decision | [Guardian gate](../../runtime/policies/guardian_gate.py) → [signals](../../runtime/policies/guardian_signals.py), [filters](../../runtime/policies/guardian_filters.py), [risk](../../runtime/policies/guardian_risk.py), [response](../../runtime/policies/guardian_response.py) | Collect and classify evidence separately from dispatch. Only the gate returns the final decision. |

For a structural release, restart the idle service. The restricted
[hot reload](../../runtime/app/safe_hot_reload.py) path stages individual methods
from [DesignHandoff](../../runtime/app/control/design.py) and
[PrinterCompletion](../../runtime/app/control/printer_wait.py); `resume` still belongs
to the controller. [Guardian recovery](../../runtime/app/run_recovery.py) checks
the policy files together with the gate before reloading them. Neither operation
grants an approval or restarts a device job.

- [Design module declaration](../../runtime/graphs/modules/design/module.yaml)
  and [configuration schema](../../runtime/graphs/schema.py) define the installed
  execution graph and the `module.harness` fields.
- [Design execution](../../runtime/agents/design/execution.py),
  [decision validation](../../runtime/agents/design/decision.py), and the
  [outer runtime](../../runtime/orchestrator/langgraph_runtime.py) own decision
  acceptance, review, and handoff publication.
- [Runtime bootstrap](../../runtime/app/bootstrap.py),
  [task coordinator](../../runtime/agents/harness/tasks.py), and
  [LLM lease](../../runtime/backends/llm_lease.py) define the separate task and
  inference limits.
- [Harness integration](../../runtime/agents/harness/integration.py) and the
  [vLLM](../../runtime/backends/vllm_client.py) and
  [OpenAI](../../runtime/backends/openai_client.py) adapters enforce the model
  request boundary. The [journal](../../runtime/agents/harness/journal.py)
  and [IDE trace filter](../../runtime/web/static/module_execution_editor.js)
  define which records persist and which are visible.

## Current Contracts

### Concurrency and deadlines

Bootstrap injects one coordinator shared across module contexts, with two runnable
task slots. Two independently submitted Design sessions can overlap; a third
waits. A trusted parent waiting for children relinquishes its slot. The existing
[inference lease](llm_concurrency.md) separately limits simultaneous model calls:
it admits two inference calls independently of the task slots. A running task
need not be making a call. One ordinary Design invocation does not spawn an
extra model worker, and the outer experiment graph remains sequential.

Design's existing round count, per-round timeout and session timeout bound admission
and result acceptance. The round timer starts inside an admitted task, not while
it waits for its task slot. Cancellation is cooperative. The owner waits for its
callback to settle and rejects a late result; cleanup may take longer than the
deadline. The scheduler does not forcibly terminate processes.

Only explicit joins and sanctioned waits release a runnable slot. Specimen
releases its slot while awaiting the once-dispatched evaluation callback;
Equipment releases its slot for a non-effect recovery timer. A normal
`await` is not a slot release. Cancellation is not a device stop receipt:
a late callback or unknown effect requires reconciliation, not automatic replay.
The single-writer guard protects the same mutable state in this process only.

The controller reserves admission before awaiting start, resume or planning
preflight. A competing request is rejected, not queued. Stop requests bypass
admission. A timed-out handoff review may be retried once for an unchanged
scope; this does not retry the device command. A saved manipulation task with
a known run ID is polled on resume. An ambiguous start without an ID requires
reconciliation. A late success receipt is retained but cannot override a stop.

Controller-owned Live loops that call `step()` directly also run the Guardian
preflight before their first dispatch. Waiting for a handoff never overrides
pause or stop. A terminal error has no next agent. Current-cycle retries are
archived under `run_metadata.completed_cycle_retries` on cycle advancement.

Specimen binds the typed spec that produced the evaluation command before it
notifies preparation observers. It checks that intent through callback return
and owner handoff. Equipment also binds the incoming specimen and UTM
verification evidence while queued; display-only verification previews are
not decision inputs. The manual Manipulation bridge owns its local state but
uses the controller's live provider selection: a later checkpoint resolves
the current route, and a changed in-flight native pin cannot accept a reply.
Direct graph traces bearing a retired run ID do not enter the replacement run.

### Decision and prompt boundaries

In enabled Design, an empty allowlist or an unknown proposal name fails before
inference. A valid subset narrows both the model-visible choices and the
validator. These are Design-owned proposals, **not** arbitrary ToolRegistry
calls. The default `json` protocol reads proposals from response text; the
opt-in `native` protocol reads normalized provider tool calls. Both use the
same owner validation and dispatch. Hard candidate checks, locked inputs, reference-only
Knowledge, mock rejection, and decision artifacts still belong to Design.

The fully rendered system and user prompts, native schemas and assistant/tool
history are measured in UTF-8 bytes. Input
bytes plus overhead plus the output reservation must fit the configured window.
This is conservative accounting, **not** a tokenizer measurement or provider
guarantee. Design's text-only budget rejects images. Image-capable owners must
declare a positive per-image reservation; at most two bounded images retain
their original order. The reservation is an admission allowance, not measured
image tokenization. The supported adapters send the output cap to
the provider; an explicit smaller cap is preserved. Enabled calls can therefore
differ from a provider's implicit default.

## Current Data Flow

### Design inputs and handoff

Design binds its authoritative experiment spec, run/cycle, goal, mode and
owner inputs during preparation. It rechecks them when a queued task starts,
before request delivery and when a response arrives. A request already sent
cannot be recalled; a superseded response cannot start another round or
authorize a selection. After finalization and graph observers, the owner checks
the same revision again. The outer LangGraph stage compares it synchronously at
state merge **after** artifact registration. Candidate readiness is published
only after that merge and when the post-stage gate does not block execution.
A changed spec is not overwritten, and provisional artifacts are not a handoff.

### Task records and graph traces

The run event bus receives `execution.task.*` lifecycle records tagged with
the actual graph revision, node ID, run, cycle and invocation. The Runtime IDE's
scoped node event list filters for graph traces and does **not** display these
task records. Its node statuses continue to come from real graph-node events.

## Interfaces and Schemas

### Installed extensions

1. Export an `AgentModule` from `agents/<id>/module.py`. Its `OwnerContract`
   selects metadata and state fields to fingerprint across queuing. Use
   `evidence` for derived inputs and a pure `validate_result` returning a
   boolean for additional result checks. Pre-steps and internal steps resolve
   the actual handler; top-level stages retain their built-in policy.
2. For a new native proposal, declare a flat Pydantic model with
   `extra="forbid"` in `native_inputs`. Offer its field names at the decision
   checkpoint and enable the tool in the installed module settings. The
   model receives the typed schema, not a permission to dispatch. Reserve
   `reason` and `evidence_refs` for the envelope.
3. A trusted `BridgeModule.install` returns bindings without opening devices.
   All names must match the declared tools and be unique. A read binding
   needs an explicit owner and graph allowlist. A device binding also needs
   canonical workcell resource keys, a trusted approval lookup returning a
   unique receipt ID bound to this request, and a verifier matching evidence
   to that receipt and request. Never derive a grant from a client flag.
4. The module proxy runs Guardian before dispatch. An intent consumes the
   receipt in the shared SQLite store. Only an affirmative terminal response
   verified by the installed adapter and accepted by the post-action gate
   releases resources. The executing agent must own the declared tool; an
   internal step never inherits a parent ID as authority. Resources borrowed
   from the matching running step return to that step. A timeout or failed
   verification requires reconciliation; there is no generic unlock. These
   bindings are for synchronous commands, not a background job submission.

See `tests/unit/test_installed_harness.py` and `test_installed_bridge.py`
for isolated examples. Restart after installing reviewed Python code.
Imported packages cannot supply a Python factory.

### Module configuration

Merge these fields into the existing Design module declaration; do not replace
its graph, owner, or other fields. The example endpoint must already be
registered.

```yaml
module:
  owner_task_lifecycle: true  # independent of inference; omitted means false
  llm:
    backend: vllm
    model: "endpoint:local-main"
  harness:
    enabled: true
    tool_protocol: native  # optional; omitted means json
    allowed_tools: [inspect_candidate, inspect_history, accept_candidate, return_to_owner]
    context_window_tokens: 32768
    reserved_output_tokens: 2048
    overhead_tokens: 1024
```

The schema rejects unknown fields and coerced booleans or numbers. A positive
input allowance must remain after the output and overhead reservations.
Set the window to the selected server's actual capacity; `32768` is an example,
not the capacity of every endpoint. Conservative byte accounting may reject
requests that would fit under a model's own tokenizer.

### Native tool protocol

`NativeToolRequest` carries OpenAI-compatible function schemas, an
assistant/tool history suffix, `tool_choice: auto`, and `parallel_tool_calls`.
Both context entry points preserve the existing inference lease, endpoint
checks and request budget. `LLMResponse.tool_calls` contains each call's ID,
name and JSON argument string. Null assistant content is valid with tool calls.
Malformed or truncated native calls fail explicitly; they do not fall back to
text parsing or another endpoint. Calls without a native request retain their
previous payload and response behavior.

Design exposes only `inspect_candidate`, `inspect_history`, `accept_candidate`
and `return_to_owner`. Arguments include a brief `reason`, supplied
`evidence_refs`, and a `candidate_id` for candidate operations. The entire
response is checked before any proposal is dispatched. Independent reads may
share a response; a terminal proposal must be alone. Mixed read/terminal
batches, duplicate IDs and invented evidence are rejected. Each read result
is paired with its original call ID. The prompt stays stable rather than
repeating the full trace, and the existing budget still counts model rounds.

The serving endpoint must support the protocol. The tested Gemma4 parser
supports `auto`, not forced `required` or named selection; host validation
still requires a valid proposal. No strict-grammar guarantee is assumed.

### Owner-native checkpoints

`OwnerDecision` centralizes schema construction, native-name aliases, endpoint
pinning, context admission and translation back to the owner's existing JSON
contract. It accepts one call from the intersection of currently offered tools
and the module allowlist. Existing owner validation still checks exact proposal
values, evidence, scope and acceptance before dispatch.

| Owner | Native decision boundary |
|---|---|
| Orchestrator | Inspect availability, propose setup and workcell scheduling, request owner review, hand off or defer |
| Specimen | Inspect fabrication evidence, execute the existing fabrication path, or return |
| Vision | Select verification; separately accept current visual evidence or return |
| Manipulation | Propose preparation of reviewed RS services or a saved task, configured rollout, replay or pick-place action; review results separately |
| Equipment | Select the configured program or a frozen workflow, review outcomes, or propose eligible screen actions and recovery |
| Analysis | Choose existing processing, acceptance or hold options; no model-authored metrics |
| Knowledge | Scoped evidence/retrieval/note/context choices; separately scoped source curation |
| BO | Inspect diagnostics, retrieve context, run the configured optimizer, accept or return |

Bound invocations of these owners use the same scheduler and journal. Their
individual model calls use the separate two-call inference lease without
creating Design-style child tasks. The pin/budget boundary covers inference only:
fabrication, robot and equipment execution stay outside it. Existing owner
artifacts retain their decision records. Manipulation's dotted execution IDs
use explicit native aliases; the aliases do not expose arbitrary drivers.

For a standalone workcell proposal, `propose_workcell_schedule` offers only
the reviewed pickup stations and the permitted printer counts (one or two).
The server checks the revision again after inference and validates the queue.
The result is not a reservation, startup permission or a print request.
The equipment program chooser accepts a preconfigured program, not arbitrary
instructions. Screen actions still require current observations and worker
verification. An invalid native response is not retried as a text command.

Module contexts require matching owner configuration. Standalone setup,
source-curation and recovery contexts load the installed owner's declaration
from the bound runtime path. Cross-owner reviews bind the destination module;
they do not inherit the caller's allowlist. Standalone setup/repair, Knowledge
curation/intake/queries, operator memory and chat are not graph invocations.
Guardian's scheduled graph tick does not wrap inline interlocks, stop or approval.

Knowledge binds live analysis/applicability before intake and checks them
before note publication; BO binds live objective, settings and observations
before optimizer dispatch; Analysis binds equipment/source, geometry and
objective inputs across both decisions and rechecks an original file's hash
before metric acceptance. Progress messages do not invalidate these scopes.
Orchestrator admits optional Wiki references only after reserving the rendered
system prompt, module prefix and native tool schemas. Mandatory evidence is
never shortened to make an optional reference fit.

Guardian advisory prose, pinned fixed-schema planning/authoring, legacy
Equipment text plans, numerical calculations and report rendering remain
unchanged. A native adapter is not a replacement for those contracts.

### Local KV reservation

The checked-in local deployment keeps 32768 tokens per request and sets
`--kv-cache-memory-bytes 8589934592` (8 GiB). Model weights, MTP and parser flags
are unchanged. This bounds KV reservation independently of automatic sizing;
the utilization flag remains a startup free-memory guard. The app's two-call
lease and the server's cache capacity are separate controls. See the
[measured evidence](evidence/all_agent_native_kv_validation.md) before reusing
the size on different models or hardware.

### Python inspection and journal

For a returned Design decision with an admitted task, inspect
`result.data["design_report"]["design_decision"]["harness_task"]`.
`status: completed` there means the **task returned**; consult the Design
decision status and handoff report to distinguish acceptance, owner review
and domain failure.

```python
from pathlib import Path
from agents.harness.journal import load_task_snapshots

counts = ctx.harness_coordinator.status()
last = ctx.harness_coordinator.snapshot(task_id)  # live or recently finished
records = load_task_snapshots(Path(ctx.artifact_run_root) / run_id / "harness")
```

Read the journal after settlement/restart: an unfinished last record is reported
as interrupted, never resumed. It contains metadata, not model prompts, responses,
credentials or URLs. The Design report carries a run-root-relative journal
reference, not access permission. A terminal journal failure is unconfirmed
(`sequence=None` on its notification); it is not a persisted acknowledgement.
Journal reads and writes use a verified directory descriptor. Rotating or
replacing an active journal directory invalidates its reference; later events
are not redirected into the replacement.
Detailed decision evidence stays in existing owner artifacts.

`GET /api/runs/{run_id}` adds read-only `task_snapshots` for a verified active
or saved run. Live records overlay durable records of the same task. Allowed
fields are schema version, task/parent/run/module/invocation/node identifiers,
input and graph revisions, name, loop/depth, sequence, status, event type and
unconfirmed journal status where present. No effect state, prompt, inputs,
result, credential or endpoint destination is projected. Stale run events are
discarded before persistence. A read cannot resume, cancel, or dispatch work;
recent-event history and live SSE are not durable cursor replay. Only a
newline-terminated journal row survives as committed metadata. A returned
owner result can coexist with an unconfirmed post-admission journal write.

The task receipt's `endpoint_revision` is an opaque stamp of selected routing
coordinates (provider, registration, configured destination, wire model and
management target). Equivalent coordinates produce the same stamp **within
one runtime process**. The key is not persisted across restarts. Credential
values are never included in this stamp; a credential rotation still invalidates
a pending task through a separate, private comparison.

## Compatibility Boundaries

An omitted declaration or `enabled: false` retains the previous decision loop
and routing policy. Deterministic test mode without forced inference still
bypasses the inference harness; owner tracking remains independent.

The first configured route is pinned at admission. An explicit module pin wins;
otherwise the normal route's first destination can be the configured OpenAI
backend. Enabled sessions require a registered `endpoint:<id>` with a vLLM or
OpenAI adapter. They check the selected backend, endpoint registration
and private binding again before sending; a managed vLLM target may resolve its
address dynamically. The pin is reconciled again when the worker settles and
before its result is returned. A superseded binding cannot authorize a handoff.
Failed requests and binding changes do not retry on a different endpoint.
Model names alone do not identify registrations. If the initial registered
route is missing or invalid, Design returns its normal invalid decision for
owner review: no model call or decision-child receipt; the graph invocation can still be tracked.

## Registered inference and Live

[Native sessions and the control plane](../specs/2026-12-24-agent-workbench.md#native-sessions-and-the-control-plane)
describes how Chat, ORC, System and LangGraph share the registered model
adapters. The installed engine handles each model call and delivers tool
proposals. Text-only calls use the same adapter without a proposal. Graph
snapshots report session counts, elapsed inference time, errors, proposal
receipts and the actual inference owners. Completion of a session does
not establish that an owner accepted a proposal or that equipment moved.

The web service prewarms the Live and recorded-review engine processes in
parallel without loading a model. Each assignment gets a new ACP session,
its own tool catalog and a request-scoped inference binding. The worker
reuses its process after a confirmed close. Session counts measure
assignments. The native loop test also measures process starts so that a
return to launching one process per decision is visible.

### Recovery and reuse

Live and Test share the same Guardian policy for interrupted reads. A failed
native session gets one replacement. A provider connection failure before
request transmission can retry once at the same pinned endpoint. A response
already received can be delivered to the replacement session without calling
the model again. The owner still checks the exact proposal before dispatch.
A health observation that raises a transport error can repeat once for the
same active specimen. Reported device faults, invalid proposals, cancellations
and uncertain device commands retain their existing handling.

The task journal records the last Guardian recovery cause, tool and outcome
alongside `native_recovery_attempts`, `native_recoveries` and
`native_worker_reuses`. Guardian reports recent recovery evidence for the
same run and cycle. The report grants no authority to resume a held command.

Overlapping sessions can retain two owner workers. The coordinator reuses a
public role excerpt within an invocation for the same service, principal,
consumer and destination class. Each request keeps its own delivery receipt.
`context_reuses` counts those hits. Recorded review shares an evidence
projection between a card and its read tool only within the same snapshot.

## Limitations and Known Gaps

The scheduler does not add task-control routes, durable SSE, automatic summarization, an
additional LLM pass, or a general shell. Deterministic replies, connection probes and direct registry calls
remain outside generation. Typed proposals require provider support for native tools.

When a run goes idle its journal writer closes. The next task scans the journal
for its last sequence number before appending. Repeated idle periods in a long
run increase cumulative read time. A directory-identity-aware checkpoint or
bounded cache is deferred until measured run sizes or loop latency warrant it.

## Verification

See the [isolated lifecycle validation](evidence/owner_task_lifecycle_validation.md)
for the initial software boundary at `81c4755` and the final intent, input
and routing checks at `f2abea5`. The
[owner-native and cache record](evidence/all_agent_native_kv_validation.md)
distinguishes offline regressions, real-model probes and operating application.

[Harness validation at `fd4619f`](evidence/agent_harness_validation.md) records
the test conditions, commands, and results for the original Design graph and state-merge
path with controlled model endpoints. These tests do not establish deployment,
live model access, an operating experiment run, or device motion.

[Native-tool evidence](evidence/native_design_tools_validation.md) separately
records the implementation and real Gemma4 checks through both adapters and
the Design decision loop at `6766812`. It also records the response-validation
fixes and real default-prompt recheck at `2fc94c8`. It does not establish operating-server deployment or
physical execution.

## Related Documents

- [Agent Harness in AX4LAB](../../docs/concepts/agent_harness.en.md) ([한국어](../../docs/concepts/agent_harness.ko.md)) — roles and interfaces.
- [LangGraph Runtime](langgraph_runtime.md) — the outer graph and handoff contract.
- [LLM Concurrency](llm_concurrency.md) — the shared inference lease.
- [Runtime IDE](runtime_ide.md) — graph traces and operator-visible evidence.
- [Module-local harness design](../specs/2026-12-07-module-local-agent-harness.md) — design decisions and later milestones, not implementation evidence.
