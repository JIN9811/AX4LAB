<!-- atr-doc
doc_type: design
subtype: architecture
status: review
authority: proposal
decision_status: approved
audience:
  - developer
  - maintainer
scope:
  - module_local_agent_runtime
  - model_endpoint_binding
  - task_lifecycle
summary: Proposed shared agent harness within AX4LAB module and experiment contracts.
related_docs:
  - docs/concepts/agent_harness.en.md
  - docs/concepts/agent_harness.ko.md
  - system/runtime/agent_harness.md
  - system/runtime/evidence/agent_harness_validation.md
  - system/plans/2026-12-07-agent-harness-runtime.md
  - system/modularity.md
  - system/runtime/langgraph_runtime.md
  - system/runtime/api_keys.md
  - system/runtime/llm_concurrency.md
  - runtime/packages/README.md
supersedes: []
-->

# Module-local agent harness

## Summary

The proposed harness gives each Agent Module a consistent way to reason, call
tools, delegate bounded tasks, exchange messages, and preserve its working
history. AX4LAB remains responsible for experiment order, module contracts,
handoffs, Knowledge access, and device execution. A model endpoint supplies
inference; it does not become the experiment controller.

The owner approved extension of the existing Python runtime on 2026-12-07 and
explicitly requested implementation with two concurrent agent tasks. This is
an approved target design, not an implemented API reference. Deployment and
physical execution remain separate from implementation.

The initial internal, opt-in milestone was implemented and reviewed at
`fd4619f` on 2026-12-07. Current contracts belong to the
[runtime reference](../runtime/agent_harness.md); completion and test scope are
recorded in the [implementation plan](../plans/2026-12-07-agent-harness-runtime.md)
and [verification evidence](../runtime/evidence/agent_harness_validation.md).
The [native Design tools extension](2026-12-07-native-design-tools.md) specifies
the next scoped milestone. Other later capabilities below remain proposals,
not delivered interfaces; consult the current reference for implementation status.

## Problem

AX4LAB already has bounded decision loops and executable module graphs, but
task identity, conversation budgeting, delegation, and recovery are not one
shared runtime contract. Simply allowing two model requests does not provide
independent agent tasks. Running existing stage agents concurrently against the
same mutable experiment state would introduce ownership conflicts.

## Goals and non-goals

- Give modules a reusable decision/tool/observation loop with typed results.
- Support independent tasks without sharing mutable experiment state.
- Reuse registered local and external model endpoints, Knowledge services,
  package bindings, runtime events, and existing device paths.
- Preserve task evidence and make refresh, reconnect, and restart distinguishable.
- Keep disabled modules on their existing execution path.

This work does not replace the Orchestration Plan, make physical stages
concurrent, install another model, add a general shell for agents, change
experiment retry policy, or automatically resume physical actions. It does not
turn an inference-server connection test into model capability verification.

## Current context

Inspected AX4LAB baseline: `18ec530eb78b9a4e9187a3c3f04efbb60045eb2c`.

| Existing owner | Verified behavior | Integration boundary |
|---|---|---|
| [Execution graph](../../runtime/agents/execution_graph.py) | Registered operations, typed inputs/results, compiled transitions and execution events | Harness work belongs inside a module operation |
| [Design decisions](../../runtime/agents/design/decision.py) | Bounded inspect/decide/accept/return loop | First candidate for shared decision execution |
| [Agent context](../../runtime/agents/base_agent.py) and [module context](../../runtime/orchestrator/langgraph_runtime.py) | Distinct completion entry points, module routing and shared inference lease | Both must use the common context/budget layer |
| [Endpoint routing](../../runtime/backends/endpoint_routes.py) and [connections](../../runtime/app/llm_connections.py) | Stable endpoint IDs, credentials, roles, fallbacks and optional managed-server identity | Keep one endpoint registry |
| [LLM lease](../../runtime/backends/llm_lease.py) | Two admitted requests with priorities and exclusive connection/lifecycle operations | Lease only an actual model call |
| [Knowledge context](../../runtime/knowledge/context_service.py) | Principal, scope, consent and revision-aware reference packs | Keep manuals and memory on this route |
| [Package contracts](../../runtime/packages/contracts.py) | Typed, versioned module composition | New settings require schema, validation and round-trip support |

Current model adapters normalize text and raw responses, not a shared native
`tool_calls` interface. Existing JSON decisions are distinct from provider-native
tool calling. The endpoint catalog currently declares text/vision, not verified
tool-calling or context-window capabilities.

## Options considered

1. **Extend the existing Python runtime — recommended.** Reuse Qwen's runtime
   patterns and selectively adapt applicable algorithms behind AX4LAB contracts.
   This avoids a second provider/task configuration authority, but AX4LAB owns
   maintenance and regression coverage of adapted code.
2. **Embed Qwen Core in a separate Node worker.** Reuse the original engine behind
   a narrow host protocol. This adds process/version lifecycle, provider admission
   coordination, and host-guard integration. The public SDK approval callback is
   not a substitute for a guard on every executable invocation.
3. **Let the Qwen CLI control the experiment.** Rejected: its workspace tools,
   approval modes, and conversation lifecycle are not AX4LAB's module/package
   or equipment contracts.

The owner selected option 1: extend the existing Python runtime. Qwen source is
an architectural reference, not a new runtime dependency.

## Proposed architecture and contracts

### Initial delivery boundary

The following staging decisions are the author's proposal for preserving the
current experiment path. They are not a claim that rollout has been approved.

- First implement and test the common contracts with fake endpoints, then expose
  an explicitly enabled, internal Design decision session. Existing and disabled
  callers retain their behavior, prompts, budgets and model-call count. Both
  completion entry points support the seam, but only enabled sessions opt in.
- Initial tasks are the active Design invocation and its declared read-only
  children, not arbitrary operator-submitted jobs. Runtime IDE receives truthful
  existing-event projections; new interactive task controls and public HTTP task
  routes are a later milestone, not an initial launch dependency.
- Initial context handling uses deterministic budgeting and evidence selection.
  Model-assisted summarization, recall and extraction come later. Their calls
  must fit an explicitly declared owner budget and total deadline; they cannot
  silently add time or calls to the existing Design decision budget.
- The initial deployment remains single-operator/internal. Before enabling the
  proposed HTTP task API, choose and test server-owned caller/run authorization
  for every read, event, artifact and mutation route. Do not infer that authority
  from model API keys, a browser field or a Knowledge principal hook.

### Ownership

```text
Orchestration Plan -> Agent Module -> harness decision/task runtime
                                       |           |
                               context/model     typed tool proposal
                                       |           |
                              endpoint registry  existing module/Guardian gate
                                       |           |
                                inference lease  existing tool/device owner
                                       |           |
                                       +-- observations and artifacts --+
                                                        |
                                          owner-validated module result
```

These are responsibilities, not additional top-level experiment stages.

### Task runtime

Each task has a run ID, cycle ID, module ID, invocation ID, task ID, optional
parent task ID, input revision, endpoint-binding revision, and result schema.
Children receive detached, bounded inputs and evidence references; only the
owning module may commit results to shared experiment state after validating
the run/cycle/input revision. An old or cancelled task cannot overwrite a
new invocation's result.

Initially tasks cannot outlive their owner invocation. Returning to the owner,
finishing the stage or replacing its input ends the decision session and cancels
remaining children. Waiting for input yields the existing owner-review outcome;
it does not suspend the graph on a new private approval mechanism. After restart,
interrupted task records remain inspectable. Existing owner recovery may create
a new invocation referencing those records; old task IDs and commands do not
restart automatically. Detached cross-cycle agents are outside initial scope.

Task status distinguishes queued, running, waiting for input/tool/children,
completed, failed, cancel requested, cancelled, and interrupted. Waiting or
idle is not completion. Task count, inference slots, and device ownership are
separate limits. Parent tasks release inference capacity before waiting.

One shared coordinator admits at most **two runnable agent tasks** across
contexts. Additional tasks queue. A parent awaiting children relinquishes its
task permit and reacquires it before continuing; waiting parents do not prevent
two children from making progress. Independently, the existing LLM coordinator
continues to admit at most two model requests. Neither limit parallelizes the
outer experiment graph or device motion.

Use existing run storage for an append-only task/event journal and versioned
snapshots. A per-run serialized writer owns event sequence allocation and
terminal transitions. A mailbox records message IDs and acknowledgements;
duplicate deliveries cannot apply a result twice. Bound messages and task depth;
store large outputs as existing artifact references. Exact limits are builder
settings, not permission to silently discard required experiment evidence.

### Decision session and tool execution

The initial Python integration uses the existing pattern: model-produced JSON
is validated as a decision proposal, then mapped to a declared operation. Tool
names, arguments, outcomes and final results have schemas. A final prose answer
does not by itself satisfy the module's completion contract.

The model-facing adapter has an explicit allowlist: missing configuration and
an empty list grant no executable tools. This is stricter than the legacy
generic proxy's empty-list compatibility semantics, without changing those
semantics for existing callers. Expose no arbitrary registry attributes or
handler names. Approval fields and run/device bindings come from trusted server
state, never from model-authored booleans.

Native provider tool calling is a later adapter capability, not inferred from
a model name. It requires normalized call IDs, complete arguments, tool-result
pairing and the same host-side validation. Repaired or truncated physical-action
arguments cannot authorize execution. No tool or model retry creates an
additional experiment-stage retry policy.

### Context plan

Resolve endpoint, prompt, allowed tools, schema, Knowledge permissions and input
revision before budgeting. A shared context plan serves both completion entry
points. Preserve immutable experiment constraints, current request, output
schema and authorization references outside lossy summarization. Reduce optional
evidence first; keep raw records and model-visible projections separately.

Use the selected endpoint's configured context limit, actual template/tokenizer
when available, and measured provider usage. Unknown limits require an explicit
operator-supplied budget rather than a model-name guess. Validate summary size,
structure and evidence revisions before committing; failure preserves original
history. Rewind/restore invalidates stale summaries and pending memory proposals.

Summarization and any model-assisted retrieval use the same inference coordinator
and explicit route/consent policy as ordinary decisions. Never recursively
acquire a second slot while holding the first. Deterministic preparation happens
before admission; side queries acquire and release their own slots. Knowledge
remains the owner of manual retrieval and memory publication.

### Model endpoints

Keep `endpoint:<id>` as the routing reference. The endpoint resolves base URL,
wire model ID, provider, credentials and optional server-management target.
Modules and portable packages do not embed URLs, tokens or machine-specific
model paths. The same model name may identify different endpoint registrations.

For each task, capture the route revision and the approved fallback policy.
Do not silently cross a local/cloud or consent boundary after an error. The
existing explicit module pin is not itself proof that all fallback is disabled.
Any permitted fallback must satisfy the task's protocol and capability needs
and be recorded. Endpoint changes during a task require revision reconciliation,
not reusing a credential with a new address.

Existing endpoint selection/enablement is not new consent to export Knowledge
or attachments. Ordinary configured fallback remains subject to existing data
classification and routing rules; consent-bound content must pass the existing
principal/destination/revision checks for the actual selected route. If it cannot,
return the current owner error/review outcome rather than ask the model to waive
the boundary or introduce a new experiment-wide pause. No additional per-run
consent UI is required for content already authorized by the existing policy.

Later capability metadata can distinguish decision JSON, native tool calls,
vision, context limit and wire protocol. Configuration and observed probe results
must be separate; a successful text probe does not establish these capabilities.
Initial work does not add automatic model discovery, Responses transport, or
provider-specific model-name rules.

### Task API and Runtime IDE

Inference egress and harness task control are separate APIs. The first calls an
LLM; the second controls a module-owned task. Reuse AX4LAB's run identity, artifact
access and events rather than introducing an unrelated conversation store.

The following routes are **proposed, not implemented**. Final names are builder
choices subject to existing route conventions:

| Operation | Proposed interface | Meaning |
|---|---|---|
| Submit | `POST /api/runs/{run_id}/agent-tasks` | Validate a declared module task and admit it; return 202, task ID and cursor |
| Inspect | `GET /api/runs/{run_id}/agent-tasks/{task_id}` | Snapshot, current status, revision and artifact references |
| Follow | `GET /api/runs/{run_id}/agent-tasks/{task_id}/events` | Snapshot/replay boundary and scoped live events |
| Message | `POST /api/runs/{run_id}/agent-tasks/{task_id}/messages` | Deduplicated follow-up to a permitted waiting task |
| Cancel | `POST /api/runs/{run_id}/agent-tasks/{task_id}/cancel` | Request cancellation, not assert physical stop |

Submission must not independently start a stage, select arbitrary tools, or
skip the current owner's handoff contract. An idempotency key is scoped to run,
module and input revision: identical retries return the original task; a different
payload using the same key conflicts. Admission idempotency is not exactly-once
physical execution.

Task event IDs need a persisted sequence and journal epoch. A reconnect cursor
replays available events; an invalid/expired cursor returns a fresh snapshot with
an explicit gap. Do not advertise existing GUI SSE as already durable/replayable.
Reopening a GUI attaches to the task; it does not resubmit it. Results remain
queryable when an SSE connection drops.

New task-control routes require authenticated caller/run ownership, scoped
mutation authority and bounded admission before any external exposure. The
existing app is not claimed to provide these protections globally. Initial
integration stays internal/disabled until the new boundary is tested; it does
not change unrelated GUI endpoints. Log identifiers and redacted route metadata,
not tokens, unrestricted prompts, arbitrary filesystem paths or private manuals.

Runtime IDE consumes task/decision/tool events through existing graph/module
identity. Package schemas must round-trip harness settings, endpoint references
and tool policies. Import remains draft; activation remains explicit. Do not
add `.qwen/agents` as a second module source of truth.

## Failure and recovery design

- Cancelling reasoning releases its inference request, not a device lock whose
  physical operation is still unsettled. Late results cannot commit.
- Decision deadlines prevent new rounds and acceptance of late results. Python
  handlers and model adapters settle cooperatively before their owner returns;
  cleanup can extend elapsed time beyond that deadline. Detaching unfinished
  callbacks would break ownership. Hard wall-clock preemption requires a separate
  process boundary and is not provided by this initial in-process runtime.
- A transport failure after a possible effect is an unknown outcome. Reconcile
  the existing device receipt/state before considering another invocation.
- After restart, interrupted tasks restore evidence and conversation state,
  then use existing owner recovery contracts. They do not blindly replay tools.
- For model/validation failures, retain current module error/owner-review
  outcomes. Do not introduce an automatic whole-cycle stop or one-cycle limit.
- Reasoning tasks receive no device credentials or general shell authority.
  A separate worker process alone is not an operating-system sandbox.

## Acceptance criteria and rollout

These are staged acceptance criteria. The initial delivery boundary above takes
precedence; later context/API features are not required for the internal pilot.

1. **Contract first:** fake endpoints and read-only tools exercise task IDs,
   proposal validation, result ownership and event round-tripping. Disabled mode
   uses the existing path without extra model calls.
2. **Bounded decision integration:** exercise Design's existing inspect/accept/
   return behavior through the common session; locked parameters, output schemas,
   iteration accounting and handoff evidence remain unchanged. Model quality is
   evaluated separately from control-flow equivalence.
3. **Concurrency and context:** two agent/module calls can overlap, a third waits,
   and parent/summary work cannot deadlock. Test Korean, JSON, images and small
   context windows; consent changes and cancellation preserve evidence and release
   only the correct slot. Summary failure and summary-slot scheduling are later
   acceptance checks when model-assisted context handling is introduced.
4. **Persistence, then API:** the initial internal journal, duplicate messages,
   out-of-order completion, IDE refresh and process restart cannot duplicate a
   result or silently restart physical work. The later HTTP milestone additionally
   tests repeated API submission, reconnect cursor gaps, and rejection of
   unauthenticated/wrong-run access and arbitrary artifact paths.
5. **Package and IDE:** import/export/save/load preserve typed harness settings;
   drafts do not activate; displayed task states derive from real runtime events.
6. **Deployment:** only after contract tests and owner review, enable selected
   modules deliberately. Current experiments are not restarted or migrated by
   this documentation change. Physical validation requires a separate scoped run.

## Qwen source basis

Source inspection used commit `0307549986728337bfdfbd7f960123d121b51ab7`:

- [AgentCore](https://github.com/QwenLM/qwen-code/blob/0307549986728337bfdfbd7f960123d121b51ab7/packages/core/src/agents/runtime/agent-core.ts): reusable model/tool execution loop.
- [TeamManager](https://github.com/QwenLM/qwen-code/blob/0307549986728337bfdfbd7f960123d121b51ab7/packages/core/src/agents/team/TeamManager.ts): task/agent/message lifecycle distinctions.
- [Compression](https://github.com/QwenLM/qwen-code/blob/0307549986728337bfdfbd7f960123d121b51ab7/packages/core/src/services/chatCompressionService.ts): prepared summaries, validation and history reconstruction; numeric budgets are not adopted unchanged.
- [Invocation guard](https://github.com/QwenLM/qwen-code/blob/0307549986728337bfdfbd7f960123d121b51ab7/packages/core/src/core/tool-invocation-guard.ts): host-owned execution checks, distinct from SDK approval callbacks.
- [Model providers](https://github.com/QwenLM/qwen-code/blob/0307549986728337bfdfbd7f960123d121b51ab7/docs/users/configuration/model-providers.md): explicit endpoint and wire-protocol configuration.
- [Daemon session client](https://github.com/QwenLM/qwen-code/blob/0307549986728337bfdfbd7f960123d121b51ab7/packages/sdk-typescript/README.md#experimental-daemon-session-client) and [session routes](https://github.com/QwenLM/qwen-code/blob/0307549986728337bfdfbd7f960123d121b51ab7/packages/cli/src/serve/routes/session.ts): HTTP admission/status/cancellation and SSE reconnect patterns. The daemon SDK is explicitly experimental.

The reviewed `packages/core` and separate Harness-based next CLI are not one
interchangeable API. Any original-code reuse needs pinned versions, dependency
review and preservation of applicable license/notice attribution.

## Implementation decisions

The approved engine is the existing Python runtime. Initial implementation is
internal and opt-in, with no new public task API, automatic model-assisted
summary calls, native provider tool-calling transport or physical-stage
parallelism. Resource limits, storage helpers and later route names remain
builder decisions within these contracts, not changes to experiment policy.

## Verification and limitations

The source basis was inspected on 2026-12-07. This document is not an inference
benchmark, a current API reference, or hardware validation. Endpoint reachability alone does
not prove reasoning quality, native tool-call support or safe recovery. The
proposed harness can change model-visible context and therefore decisions;
preserving control boundaries does not guarantee identical model answers.

## Related documents

- [Current harness reference](../runtime/agent_harness.md) · [Verification evidence](../runtime/evidence/agent_harness_validation.md)
- [Implementation record](../plans/2026-12-07-agent-harness-runtime.md)
- [Harness explanation](../../docs/concepts/agent_harness.en.md) · [한국어](../../docs/concepts/agent_harness.ko.md)
- [Modularity](../modularity.md) · [Runtime IDE](../runtime/runtime_ide.md)
- [Model connections](../runtime/api_keys.md) · [Shared inference capacity](../runtime/llm_concurrency.md)
- [Knowledge reference boundary](../knowledge/runtime_reference_safety.md)
- [Agent and Experimental Packages](../../runtime/packages/README.md)
