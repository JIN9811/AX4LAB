<!-- atr-doc
doc_type: plan
subtype: implementation
status: review
authority: execution
audience: [developer, maintainer, reviewer]
scope: [module_local_agent_runtime, design_handoff]
summary: Completed internal harness implementation; integration and deployment remain unapproved.
execution_status: completed
governing_design: system/specs/2026-12-07-module-local-agent-harness.md
related_docs:
  - system/specs/2026-12-07-module-local-agent-harness.md
  - system/runtime/agent_harness.md
  - system/runtime/evidence/agent_harness_validation.md
supersedes: []
-->

# AX4LAB Agent Harness Runtime Implementation Plan

Implementation and scoped review completed on 2026-12-07 at `fd4619f`.
This is an execution record, not instructions to restart the work. Main-branch
integration, module activation and deployment were not part of this plan and
remain pending. Retain it in review until acceptance; then archive it under the
repository's document-retirement rules.

**Goal:** Extend the Python runtime with a shared two-agent task coordinator and bounded reasoning sessions, integrated opt-in with Design and existing endpoint/contract paths.

**Architecture:** Keep experiment routing, Knowledge, module ownership and device execution unchanged. A single task coordinator is shared across contexts, independent of the existing two-slot LLM lease. Design reuses a shared decision-session driver while preserving its domain validation and result contracts.

**Tech Stack:** Python 3.12, asyncio, dataclasses/contextvars, Pydantic, existing JSONL run storage and pytest. No new package or model dependency.

**Spec:** `system/specs/2026-12-07-module-local-agent-harness.md`

## Global Constraints

- One shared coordinator admits at most **two runnable agent tasks** across contexts. Additional tasks queue.
- A parent awaiting children relinquishes its task permit and reacquires it before continuing.
- Independently, the existing LLM coordinator continues to admit at most two model requests.
- Disabled/absent harness settings preserve current prompts, calls, error/owner-review outcomes and experiment/device ordering.
- No server restart, real endpoint/model calls, physical actions, merge, or push in this implementation task. Tests isolate endpoints, devices, and storage.
- No native provider tool calls, public task HTTP API, auto-summary LLM calls, general shell, Qwen dependency or parallel outer experiment stages.
- Allowlisted operations and approval authority are server-owned; empty allowlists grant no actions in enabled harness sessions.
- Raw/private model context is not copied into task events or public status; artifacts remain on existing private paths.
- Decision deadlines stop new rounds and reject late results. Trusted Python callbacks must settle cooperatively before their owner returns; cleanup may extend wall-clock time. Do not detach an unfinished callback or claim operating-system preemption.
- Use `apply_patch` for edits, TDD for behavior, task-local commits, and keep unrelated changes intact.

## Review Focus

- Two parents waiting for their children must not deadlock at the two-task limit (Task 1).
- Cancellation while queued, working or reacquiring a parent permit cannot leak capacity or publish late results (Task 1).
- A child receives a detached input; invalid identifiers or truncated journals cannot escape run storage or auto-reexecute work (Task 1).
- An oversized immutable prompt must fail before endpoint I/O without weakening validation; disabled requests remain unchanged (Tasks 2–3).
- Different module/endpoint contexts share task capacity without sharing prompts, output state, Knowledge receipts, or fallback authority (Task 3).

## Execution scope

The user requested implementation after planning. Tasks 1–3 were executed in an
isolated checkout on `codex/agent-harness-runtime`; the operating checkout was
untouched. Test paths below are relative to the `runtime/` working directory.

Tests used Python 3.12 in a network/device-isolated namespace, private stores and
controlled endpoints. See the [verification record](../runtime/evidence/agent_harness_validation.md)
for the reproducible selections, observed results and full-suite environment gap.

### Task 1: Shared task coordinator and run journal

**Files:** Create `runtime/agents/harness/{__init__,tasks,journal}.py`; create `runtime/tests/unit/test_agent_harness_tasks.py`.

**Interfaces:**
- `TaskScope`: frozen dataclass with `run_id: str`, `loop_index: int`, `module_id: str`, `invocation_id: str`, `input_revision: str`, optional `graph_revision: str = ""`, `node_id: str = ""`.
- `TaskSpec`: frozen dataclass `name: str`, `payload: dict`, `handler: Callable[[TaskContext], Awaitable[dict]]`.
- `HarnessCoordinator(max_tasks: int = 2)`; `await run(scope, spec, *, journal_dir: Path | None = None, emit: Callable | None = None, idempotency_key: str | None = None) -> dict` returns detached handler result, propagates cancellation/errors, records status.
- `TaskContext`: trusted scope, task_id, detached payload; `await run_children(specs: list[TaskSpec]) -> list[dict]` yields/reacquires its parent permit; `await receive_message() -> dict` waits without consuming a runnable permit.
- `snapshot(task_id: str) -> dict`, `status() -> dict` (active_count, max_tasks, queued_count); `send_message(scope, task_id, message_id, payload) -> bool` deduplicates scoped messages; `cancel(scope, task_id) -> bool` requests cooperative cancellation.
- `journal.load_task_snapshots(directory: Path) -> list[dict]` provides inspectable persisted task summaries; unfinished statuses become interrupted, never automatically executed. No callbacks/model prompts are persisted.

- [x] Write failing barrier-based tests: two workers reach their model/tool boundary concurrently; third stays queued until a permit is released; result mutation cannot affect sibling/input; queued and active cancellation free only their permit.
- [x] Test two parent tasks each awaiting two children: bounded completion, peak runnable count 2, ordered child results, no parent permit during wait; nested direct coordinator runs fail with instruction to use `run_children` rather than deadlock.
- [x] Test mailbox duplicate IDs and wrong scope, waiting message permit release, terminal task rejection, cancellation of children on parent exit, scoped idempotency identical request vs changed payload conflict.
- [x] Test journal safe path/identifiers, monotonically increasing events, no input/secret text in status/events, completed/failed/cancelled terminal records, interrupted restore, incomplete final JSONL line handling, and callback failure isolation from result/permit cleanup.
- [x] Run RED: `python -m pytest -q tests/unit/test_agent_harness_tasks.py`; confirm the missing behavior fails.
- [x] Implement focused scheduler and metadata-only per-invocation journal. Strict JSON-safe bounded input/message copies (1 MiB input, 64 KiB message), maximum depth 4, 32 queued messages per task, 128 admitted unfinished tasks; bound retained terminal in-memory records to 256 and keep journal inspection separate. Reject unsupported loop reuse with live tasks; idle test-loop reuse must not leak old asyncio waiters. Handler actions are trusted in-process code, not a sandbox.
- [x] Run GREEN and existing `tests/unit/test_llm_lease.py`; self-review cancellation/child settlement and commit only this task.

### Task 2: Bounded reasoning sessions and opt-in request budgets

**Files:** Create `runtime/agents/harness/{session,context}.py`; create `runtime/tests/unit/test_agent_harness_session.py`.

**Interfaces:**
- `RoundBudget`: frozen dataclass `index: int`, `timeout_s: float`.
- `StepResult`: frozen dataclass `done: bool`, `value: Any = None`.
- `DecisionSession(max_rounds: int, timeout_s: float, total_timeout_s: float)`; `await run(step: Callable[[RoundBudget], Awaitable[StepResult]]) -> StepResult`. Raises `DecisionBudgetExhausted` after nonterminal max_rounds, propagates cancellation and TimeoutError. Domain validator/tool selection remains in the step.
- Deadlines govern admission and result acceptance. On cancellation/timeout, await cooperative callback cleanup, including repeated supervisor cancellation, before releasing the owner. Delayed cleanup cannot produce success or start another round. Arbitrary non-cooperative Python is not forcibly terminated by this in-process runtime.
- `ContextBudget(context_window_tokens: int, reserved_output_tokens: int = 2048, overhead_tokens: int = 1024)` immutable validated policy. Require positive integers and remaining input capacity.
- `harness_request_budget(budget)` context manager using ContextVar; async siblings do not share it.
- `prepare_harness_request(system_prompt: str, user_prompt: str, *, images: list | None, metadata: dict | None) -> dict | None`: no active policy returns original metadata unchanged; enabled returns copied metadata with output cap (`max_tokens`, and `max_completion_tokens` when present) and bounded non-sensitive budget receipt. Count complete rendered system+user text conservatively using UTF-8 byte length plus explicit overhead; name the accounting method, never describe it as an actual tokenizer count. Reject enabled image requests until calibrated image budgets are supplied; current Design integration is text-only. Do not truncate immutable input or mutate caller objects. No new model calls.

- [x] Write RED tests: exact round/timeout counts, terminal early result, malformed settings (bool, NaN, nonpositive), cancellation including a step trying to swallow cancellation, no extra final call after budget; independent sessions don't share observations/results.
- [x] Write RED request-budget tests: no-policy identity/parity; system plus Korean/JSON text counted; output reservation and explicit smaller provider caps respected; oversized input and image request rejected without an invoked backend; sibling policy and nested ContextVar restoration.
- [x] Run tests and confirm failures, then implement only bounded orchestration/accounting (not a new JSON tool parser or generic LLM transport).
- [x] Run GREEN: `python -m pytest -q tests/unit/test_agent_harness_session.py tests/unit/test_agent_harness_tasks.py`; commit only this task.

### Task 3: Typed module integration, Design adoption and endpoint-backed regression

**Files:** Modify `runtime/graphs/schema.py`, `runtime/agents/base_agent.py`, `runtime/app/bootstrap.py`, `runtime/orchestrator/langgraph_runtime.py`, `runtime/agents/execution_graph.py`, `runtime/agents/design/{decision,execution}.py`, `runtime/backends/{vllm_client,openai_client}.py`; create `runtime/agents/harness/integration.py`; create `runtime/tests/unit/test_agent_harness_integration.py`; update docs `docs/concepts/agent_harness.{en,ko}.md` and add `system/runtime/agent_harness.md` with manifest entry.

**Interfaces:**
- `ModuleHarnessConfig`: strict nested Pydantic model, `enabled: StrictBool = False`, `allowed_tools: list[str] = []`, optional explicit `context_window_tokens`, `reserved_output_tokens=2048`, `overhead_tokens=1024`. Enabling requires a valid ContextBudget. `ModuleConfig.harness` optional/default disabled; no installed module is silently enabled.
- Append optional `harness_coordinator` field to AgentContext; bootstrap injects one `HarnessCoordinator(max_tasks=2)`; ModuleRuntimeContext validates/copies harness config and forwards the same base coordinator, not a new pool.
- `current_execution_identity()` ContextVar helper (in execution_graph or integration) exposes detached run/module/loop/invocation/graph_revision/node identity around operation execution, resets finally. Reuse existing invocation IDs.
- `integration.run_module_decision(ctx, *, scope: TaskScope, payload: dict, worker: Callable[[TaskContext], Awaitable[dict]]) -> dict` uses shared coordinator, sanitized existing execution-event emitter and journal under existing run storage; applies the session request budget. Enabled execution refuses missing coordinator/settings or inconsistent run/cycle/invocation. No mutable OrchestratorState passed to child handlers.

- [x] Write RED strict schema/package tests for absent/false settings, malformed booleans/limits/unknown fields, enabled budget, package draft/import/export roundtrip; direct raw ModuleRuntimeContext must validate too.
- [x] Write RED Design integration tests using existing controlled model fixtures: disabled parity; enabled inspect→accept and inspect→return with same prompts/call count/trace and domain validation; unknown/empty harness allowlist prevents calls; locked parameters, mock refusal, timeout, cancellation, budget exhaustion and Knowledge evidence remain intact. Deterministic test mode still bypasses model calls.
- [x] Factor the existing Design round body into a callback used by DecisionSession on the enabled path. Keep one owner validation/dispatch implementation; the disabled path must retain its legacy loop policy. Preserve response/evidence archival and original error codes. The module task wraps only decision execution, never stage finalization/device handlers. Verify scope again before accepting the result.
- [x] Insert `prepare_harness_request` at actual resolved system+user request construction immediately before backend invocation in BOTH completion paths, outside fallback-catching that would silently retry budget errors. Existing provider routing must remain intact when disabled. For enabled sensitive/session requests pin the configured route and revalidate a secret-free endpoint identity/revision; do not silently cross provider fallback boundaries or include credentials in traces. Initial enabled sessions may explicitly prohibit fallback rather than invent consent.
- [x] Revalidate the registered binding after managed-endpoint waits and before HTTP send through an optional generic transport guard. A trusted managed vLLM resolver may legitimately return a different runtime address; pin its manager/target rather than applying the attachment-specific literal URL equality rule. Keep existing attachment checks and disabled transports unchanged. Test this with fake HTTP, including mutation rejection before send.
- [x] Prove real two-agent capacity with two independent model-backed decision sessions through actual AgentContext and ModuleRuntimeContext with barrier-controlled fake backend endpoints; third queued; different endpoint refs/prompt/result buffers; one cancellation doesn't corrupt the other; outer graph remains sequential. Do not pass one shared mutable experiment state to concurrent DesignAgent.run calls. No automatic extra child LLM calls in normal Design.
- [x] Emit distinct `execution.task.*` lifecycle events with run/module/loop/invocation IDs through existing event sink; never forge graph/node completion events. Verify existing IDE projection accepts normal execution events unchanged and reports carry task summary/journal reference for enabled decisions. No new frontend controls/API routes in this milestone.
- [x] Update factual EN/KO docs and runtime reference with exact enabling YAML and inspection APIs, native-tool/HTTP/summary limits, two task vs two inference semantics, offline evidence. Do not label operating server as updated. Validate docs metadata/local links; known global ledger failures remain separately reported.
- [x] Run focused tests, relevant package/execution-graph/model-router regressions, the repository's Basic Tests list and execution-editor JS tests. Also run the full pytest command only within the existing disconnected verification environment; if unavailable, use an explicit read-only test guard and report collection/runtime environmental failures by name rather than contacting devices.
- [x] Commit the task, then whole-branch review before any integration or deployment.

## Deferred milestones

Authenticated public task APIs/SSE replay, provider-native tool calling, model-assisted
compression, cross-cycle background agents and broader module adoption remain
the later phases in the spec. This plan delivers the initial executable runtime,
not those future interfaces.

## Completion and verification

| Work item | Recorded completion |
|---|---|
| Shared task coordinator and journal | `93088f7`; later journal resource fixes at `630b935` |
| Bounded sessions and context budgets | `9298b4e` |
| Module, Design and endpoint integration | `31a2183`; references at `fd4619f` |
| Independent review | Task reviews and final scoped review accepted the default-off implementation |

The [verification record](../runtime/evidence/agent_harness_validation.md)
separates passing selections from the incomplete full suite. Completion here
means the scoped implementation and review, not production readiness or a
global test pass. User-facing and system references now own the current behavior;
future milestones remain in the governing Design.

## Related documents

- [Approved target design](../specs/2026-12-07-module-local-agent-harness.md)
- [Current harness reference](../runtime/agent_harness.md)
- [Verification evidence](../runtime/evidence/agent_harness_validation.md)
- [Documentation standard](../standards/documentation_standard.md)
