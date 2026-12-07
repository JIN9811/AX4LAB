<!-- atr-doc
doc_type: plan
subtype: implementation
status: active
authority: execution
audience: [developer, maintainer]
scope: [task_lifecycle, model_api_compatibility, experiment_verification]
summary: Extend the approved harness to owner invocation lifecycle, safe inspection, provider compatibility and isolated experiment validation.
execution_status: completed
governing_design: system/specs/2026-12-07-module-local-agent-harness.md
related_docs: [system/runtime/agent_harness.md, docs/concepts/agent_harness.en.md, docs/concepts/agent_harness.ko.md]
supersedes: []
-->

# Owner Task Lifecycle Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkboxes for tracking.

**Goal:** Finish the next milestone of the approved Python harness: track full owner invocations, retain safe task inspection, validate local/external inference compatibility and the unchanged experiment route, and document actual coverage.

**Architecture:** One trusted, awaited owner task per executable module graph invocation, preserving its original coroutine and typed result. The shared coordinator manages two runnable tasks; detached children remain strict JSON. Native inference retains its separate two-request lease and endpoint pin. This implementation choice extends the approved module-local runtime, not the outer Orchestration Plan.

**Tech Stack:** Existing Python/asyncio, LangGraph/module execution graphs, FastAPI, pytest, registered OpenAI/vLLM adapters.

**Spec:** [Approved module-local harness](../specs/2026-12-07-module-local-agent-harness.md), with the user's 2026-12-08 request for complete task management, experiment/stability checks, API compatibility and documentation.

The user approved execution on 2026-12-08. This approval covers implementation
and isolated verification, not operating deployment or physical actions.

## Global Constraints

- Work only in the isolated `codex/all-agent-native-kv` source checkout. Preserve all prior native-owner/KV changes. No merge, push, live service restart, model lifecycle action or operating-checkout port in this increment without separate authorization.
- No printer, robot, PLC, UTM or remote desktop action. Offline validation must deny host devices and outbound network. Actual model checks, if authorized, use synthetic inputs on an existing endpoint only.
- Preserve the experiment graph order, approvals, Guardian gates, owner validators, original timeouts, domain retries and once-only effect dispatch. Do not add a cycle stop, retry or concurrent writer to the same mutable experiment state.
- Cover executable graphs for Orchestrator, Design, Specimen, Vision, Manipulation, Equipment, Analysis, Knowledge, BO and Guardian, including existing direct graph-backed entry points. Inline emergency/interlock/Guardian safety checks bypass scheduling.
- Runnable task capacity remains two, inference capacity remains two, and these are separate resources. A queued task is not permission for a physical operation.
- Task completion means an invocation returned, not stage acceptance or physical success. A pending owner tick stays pending. Cancellation of Python work is not a device-stop receipt; never silently replay an unsettled effect.
- The outer lifecycle holds no model pin and requires no model endpoint. Preserve existing enabled/disabled native behavior and provider priority. No extra model calls, context expansion or fallback on pinned native failure.
- No new public task submission, messaging or cancellation endpoint. Existing run-scoped read surfaces may expose redacted task metadata, not prompts, credentials, raw provider bodies, task inputs or device authority.
- Refresh can inspect active tasks; restart marks unfinished work interrupted and must not execute or resume effects. Historical task terminal status never overwrites graph-node/domain status.
- Follow TDD for executable changes. Test the actual owner/adapter/coordinator paths, replacing external I/O only. Separate offline, actual-model and physical validation claims.
- Keep public EN/KO docs concise and parallel; system references contain technical details. Retain historic evidence unchanged, append a dated validation record and update document registration/identity receipts only for changed files.

## Review Focus

1. Nested Design decisions and callback tasks must not deadlock, double-admit or lose typed handoff semantics (Task 1).
2. Cancellation during external-thread work must not become a successful task or a repeated physical dispatch (Task 1).
3. A late task event from an old run must not appear under the new run, and active journal entries must not be labelled interrupted (Task 2).
4. Native transport errors, token rotation, malformed output and two simultaneous providers must release only their own leases without fallback or credential leakage (Task 2).
5. An actual graph-loop test must exercise Context.complete and native adapter wiring, not mistake stubbed owner responses for complete integration (Task 3).

### Task 1: Full owner lifecycle in the existing execution path

**Files:** `runtime/agents/harness/tasks.py`, `integration.py`, new `owner_lifecycle.py` if needed, `runtime/agents/execution_graph.py`, context/bootstrap/config schema and installed module declarations only as necessary; small explicit wait adapters in existing owner code; focused `runtime/tests/unit/test_owner_task_lifecycle.py` and existing harness tests.

**Interfaces:**
- Add a trusted in-process `HarnessCoordinator.run_owner(scope, handler, *, journal=None, emit=None)` returning the handler's original typed result in the current asyncio task. Do not weaken `TaskSpec` JSON validation or expose this callable over an API.
- Add `current_task_context()` returning only a valid context owned by the current asyncio task, otherwise `None`.
- Add an owner-only `TaskContext.wait_for_tool(awaitable, *, effectful=False)` that marks a sanctioned wait, releases task capacity, reacquires before owner continuation, and records unknown effect settlement on cancelled effectful work without retry. Do not infer that every await or thread is safe to detach.
- Add `run_owner_invocation(compiled, state, ctx, runner, *, invocation, emit)` in `owner_lifecycle.py` to manage graph identity and lifecycle only. Retain typed results/state in the owner, not a JSON payload. Graph execution remains the existing runner.
- Expose a redacted `task_snapshots_for_run(run_id)` on the coordinator for Task 2, scoped to live/history records. Existing journal reader remains metadata-only.

- [x] Write RED tests proving graph invocation lifecycle for all ten owners, including no-LLM Guardian; task identity matches graph identity; a pending result remains pending and rich results are preserved.
- [x] Write RED tests for two runnable tasks and a third queued, queued cancellation without handler/effect start, sibling isolation, nested Design child decision without deadlock/double lease, callback-context ownership, and state/revision replacement before queued admission.
- [x] Implement the trusted owner entry point without changing detached task semantics. Guard production opt-in independently from native transport; installation-less and explicitly disabled contexts retain their compatibility path. Preserve current coroutine/archive ownership. Do not queue inline safety paths.
- [x] Connect existing Design decision scheduling as an explicit child under an owner parent, while retaining its endpoint pin, receipt and owner reconciliation. Other native decisions remain checkpoints of the current owner with the existing inference lease.
- [x] Add explicit cooperative waits only at verified owner boundaries. Keep device claims and original timeout/stop paths intact; prevent late output acceptance or automatic effect repetition when cancellation/journal failure follows an admitted effect. An observability failure must not turn a settled hardware operation into a retryable pre-effect failure.
- [x] Inventory standalone finite Knowledge curation/authoring calls outside execution graphs. Integrate a clearly module/run-bound finite job if it shares these contracts; otherwise document each explicit exclusion. Do not claim background chat, telemetry or ingestion daemons are scheduled experiment owners.
- [x] Run focused owner-lifecycle, harness task/integration/session, native decision and graph tests. Record commands, RED/GREEN outcomes, failure names and changed files in the task report. Run one bounded repository-suite attempt, not an endless repair of unrelated geometry/environment failures.
- [x] Self-review and commit only this task's changes after root confirms the pre-existing dirty baseline is preserved.

### Task 2: Safe inspection and local/API contract parity

**Files:** `runtime/app/controller.py`, existing run/report routes in `runtime/app/main.py` only if required, optional focused `runtime/agents/harness/projection.py`, provider adapters only for demonstrated bugs; `runtime/tests/unit/test_owner_task_projection.py`, provider tests and existing HTTP integration tests.

**Interfaces:** Consumes `HarnessCoordinator.task_snapshots_for_run(run_id)` and `journal.load_task_snapshots(directory)`. Provide `project_run_tasks(run_id, *, coordinator, journal_directory)` returning allowlisted metadata with live records overriding recovered interrupted records. Do not add a public task-control API.

- [x] Write RED tests through the actual event compactor/controller and existing HTTP read route: task/run/parent/invocation/node/revision/status/sequence survive; raw input, token, provider URL and body do not; old-run events are rejected before being re-stamped or logged into a new run.
- [x] Add run-scoped task snapshots to an existing run read/report response without changing its existing fields or recent-event/SSE semantics. Path validation must use an existing verified run root. Unknown/invalid runs do not traverse paths. Persisted reads never schedule work. Document that SSE is recent, not durable cursor replay.
- [x] Test live snapshots versus restart/interrupted recovery, terminal journal failure, torn tails and repeated refresh. Keep task terminal state distinct from node trace state. No frontend redesign or new buttons.
- [x] Parameterize real OpenAI/vLLM adapter + Context + owner fixtures over fake HTTP transport: native success, malformed/refused/truncated response, timeout, 429, wrong endpoint/revision and key rotation, cancellation and paired concurrent calls. Check adapter-specific token fields, served model, ordered images and exact destination pinning. Preserve legacy calls when native is disabled.
- [x] Fix demonstrated compatibility/privacy defects only; preserve routing priority, device behavior and request budgets. Do not add automatic provider retries, capability inference or private configuration to packages.
- [x] Run focused API/owner/task/package regressions; self-review and commit scoped changes. Record exact test evidence for task review.

### Task 3: Isolated experiment/stability validation and documentation

**Files:** New focused integration fixture/test alongside `runtime/tests/integration/test_orchestrator_setup_loop.py` and its fixtures; only proven stale fixture fixes; `docs/concepts/agent_harness.{en,ko}.md`, `system/runtime/{agent_harness,runtime_ide,llm_concurrency,api_keys}.md`, affected agent references, new `system/runtime/evidence/owner_task_lifecycle_validation.md`, document manifest and named distribution/maintenance identities.

**Interfaces:** Uses Tasks 1–2 through actual bootstrap/controller/module/adapter paths in an OS-isolated test environment. Replace final HTTP/device I/O, not `AgentContext.complete`, `ModuleRuntimeContext.complete` or owner validators.

- [x] Write a native fake-wire full-loop regression using confirmed Setup/LHS and existing simulated printer/robot/UTM callbacks. Use explicit isolated endpoint settings and `force_real_llm_in_test=True`; disable fallback. Assert route `design → specimen → vision → manipulation → vision → equipment → manipulation → vision → analysis → knowledge → bo → guardian → design`, once-only archive/effect receipts, artifacts/metrics and recommendation lineage.
- [x] Run repeated deterministic cycles and a bounded two-slot pressure/fault campaign with event barriers: third queued, cancellation, timeout, stale config, journal recovery, no leaked tasks/leases/FDs. Record elapsed time, journal size and warmed memory trend without claiming exact memory reset or benchmark speedup.
- [x] Repair the Equipment native request overflow observed by the actual loop (52,082 UTF-8 accounting units versus 29,696 available) through scoped native-only evidence presentation. Preserve current identity, stop/interlock and negative/missing evidence, exact tool schemas, frozen audit/scope validation and legacy prompts; do not increase context/KV/output budgets or change domain retries/gates. Add protected-evidence and budget regressions and record before/after sizes.
- [x] Deny host devices/outbound traffic and avoid ordinary FastAPI lifespan startup. Require sandbox attestation, an empty deny log and exact simulated I/O inventory. A `physical_call_count=0` placeholder alone is not evidence.
- [x] Repair the specifically audited legacy temp-root/registered-endpoint test fixtures without weakening domain assertions. If optional geometry dependencies are absent, report that separately rather than modify experiment logic or the live environment.
- [ ] Optional actual local/external model checks require current scope/authorization and synthetic inputs only. Reuse the existing model, do not start another or change KV settings. Record real-provider checks separately from mocked compatibility. Physical one-cycle validation is a separate supervised follow-up, not included by implication.
- [x] Update public and system docs from observed code/results: ten graph owners, standalone exclusions, two task slots versus two inference slots, cooperative waits, cancellation versus device settlement, refresh/restart, existing read API and provider limits. Remove obsolete claims that only Design has task lifecycle, but preserve historical evidence as historical.
- [x] Run documentation validation, named receipt/distribution checks, focused regression union and one bounded full-suite attempt. Record all failed/skipped/unrun areas. Complete the plan only after review and a truthful evidence summary; do not mark operating rollout or physical stability verified.
- [x] Commit only reviewed scoped work locally; root handles any later requested integration/deployment.

Implementation and bounded offline validation are complete. The final runtime
source is `f2abea5`; independent whole-increment review and its scoped fix review
were completed at `93743a8`, with no remaining Critical or Important findings
in the reviewed changes. Optional real-model and supervised physical checks
were not run. This is source acceptance, not operating rollout or a green
repository-wide suite. Recorded failures, skips, deferred boundaries and
reproducible commands are in the
[validation evidence](../runtime/evidence/owner_task_lifecycle_validation.md).
