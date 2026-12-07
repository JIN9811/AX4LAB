<!-- atr-doc
doc_type: reference
subtype: runtime
status: active
authority: descriptive
audience: [developer, operator, reviewer]
scope: [module_execution, design_decision, inference]
summary: Opt-in Design decision tasks share two runnable slots without changing experiment-stage or device authority.
source_of_truth:
  - runtime/agents/harness
  - runtime/graphs/schema.py
  - runtime/agents/design/agent.py
  - runtime/agents/design/execution.py
  - runtime/agents/design/decision.py
  - runtime/orchestrator/langgraph_runtime.py
  - runtime/agents/execution_graph.py
  - runtime/app/bootstrap.py
  - runtime/backends/vllm_client.py
  - runtime/backends/openai_client.py
  - runtime/web/static/module_execution_editor.js
  - runtime/tests/unit/test_agent_harness_integration.py
last_verified: 2026-12-07
verified_against: 31a2183
related_docs:
  - docs/concepts/agent_harness.en.md
  - docs/concepts/agent_harness.ko.md
  - system/runtime/llm_concurrency.md
  - system/specs/2026-12-07-module-local-agent-harness.md
supersedes: []
-->

# Design decision tasks

## Summary and scope

Design is the first owner to use the common task scheduler. When enabled, its
existing `design.decide` operation runs one decision session on a detached input
snapshot. The existing graph still prepares candidates, then either finalizes an
accepted decision or sends it for owner review. No new graph, model call, stage
transition, equipment permission or background experiment is created by enabling
the session. Deterministic test mode without forced inference still bypasses it.

## Opt in

Merge the following fields into the existing Design module declaration; do not
replace its graph, owner or other fields. The endpoint in this example must
already be registered. No installed module enables the harness by default.

```yaml
module:
  llm:
    backend: vllm
    model: "endpoint:local-main"
  harness:
    enabled: true
    allowed_tools: [inspect_candidate, inspect_history, accept_candidate, return_to_owner]
    context_window_tokens: 32768
    reserved_output_tokens: 2048
    overhead_tokens: 1024
```

An omitted declaration or `enabled: false` retains the previous decision loop
and routing policy. The nested declaration rejects unknown fields and coerced
booleans or numbers. A positive input allowance must remain after the output
and overhead reservations. In enabled Design, an empty list or an unknown
proposal fails before inference. A valid subset narrows both the model-visible
choices and the validator. These are Design's JSON proposals, **not** the module
ToolRegistry or provider-native tool calls. Hard candidate checks, locked inputs,
reference-only Knowledge, mock rejection and existing evidence artifacts still
belong to Design.

## Concurrency and deadlines

Bootstrap injects one coordinator shared across module contexts, with two runnable
task slots. Two independently submitted Design sessions can overlap; a third
waits. A trusted parent waiting for children relinquishes its slot. The existing
[inference lease](llm_concurrency.md) separately limits simultaneous model calls:
a running task need not be making a call. One ordinary Design invocation does
not spawn an extra model worker, and the outer experiment graph remains sequential.

Design's existing round count, per-round timeout and session timeout bound admission
and result acceptance. The round timer starts inside an admitted task, not while
it waits for its task slot. Cancellation is cooperative. The owner waits for its
callback to settle and rejects a late result; cleanup may take longer than the
deadline. The scheduler does not forcibly terminate processes.

## Model boundary

The first configured route is pinned at admission. An explicit module pin wins;
otherwise the normal route's first destination can be the configured OpenAI
backend. Enabled sessions require a registered `endpoint:<id>` with a vLLM or
OpenAI text adapter. They check the selected backend, endpoint registration
and private binding again before sending; a managed vLLM target may resolve its
address dynamically. The pin is reconciled again when the worker settles and
before its result is returned. A superseded binding cannot authorize a handoff.
Failed requests and binding changes do not retry on a different endpoint.
Model names alone do not identify registrations. If the initial registered
route is missing or invalid, Design returns its normal invalid decision for
owner review: no model call, no submitted task and no task receipt.

The task receipt's `endpoint_revision` is an opaque stamp of selected routing
coordinates (provider, registration, configured destination, wire model and
management target). Equivalent coordinates produce the same stamp **within
one runtime process**. The key is not persisted across restarts. Credential
values are never included in this stamp; a credential rotation still invalidates
a pending task through a separate, private comparison.

Design also binds its authoritative experiment spec, run/cycle, goal, mode and
owner inputs during preparation. It rechecks them when a queued task starts,
before request delivery and when a response arrives. A request already sent
cannot be recalled; a superseded response cannot start another round or
authorize a selection. After finalization and graph observers, the owner checks
the same revision again. The outer LangGraph stage compares it synchronously at
state merge **after** artifact registration, then publishes candidate readiness.
A changed spec is not overwritten, and provisional artifacts are not a handoff.

The fully rendered system and user prompts are measured in UTF-8 bytes. Input
bytes plus overhead plus the output reservation must fit the configured window.
This is conservative accounting, **not** a tokenizer measurement or provider
guarantee. Images are rejected. The supported adapters send the output cap to
the provider; an explicit smaller cap is preserved. Enabled calls can therefore
differ from a provider's implicit default. There is no automatic summarization,
additional LLM pass, general shell or new task HTTP/SSE API.

## Inspect a decision

The run event bus receives `execution.task.*` lifecycle records tagged with
the actual graph revision, node ID, run, cycle and invocation. The Runtime IDE's
scoped node event list filters for graph traces and does **not** display these
task records. Its node statuses continue to come from real graph-node events.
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

When a run goes idle its journal writer closes. The next task scans the journal
for its last sequence number before appending. Repeated idle periods in a long
run increase cumulative read time. A directory-identity-aware checkpoint or
bounded cache is deferred until measured run sizes or loop latency warrant it.

## Verification and limits

[Integration tests](../../runtime/tests/unit/test_agent_harness_integration.py)
use the installed graph definition and a renamed decision node, independent
experiment states, the real coordinator and inference lease, controlled model
outputs, and intercepted HTTP for local/API adapters. They cover acceptance,
review, cancellation, queueing, scoped Knowledge, budget rejection and changed
destination guards. These are disconnected tests of the checkout, not evidence
that an operating server was updated, a live model was reachable or a device moved.
