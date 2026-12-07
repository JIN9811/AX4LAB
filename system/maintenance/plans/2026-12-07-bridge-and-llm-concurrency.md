# Canonical Windows Bridge and Two-Request LLM Capacity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans. Follow the test-first checks below.

**Goal:** Maintain one Windows worker implementation and permit two concurrent ordinary LLM calls without changing experiment order or device ownership.

**Architecture:** The packaged Windows worker is the sole source of execution logic; the old installation path forwards to it. A bounded priority-aware inference coordinator admits two requests, while model lifecycle operations retain exclusive access. No model replicas are introduced.

**Tech Stack:** Python, asyncio, pytest, existing FastAPI and Windows packaging.

**Spec:** User-approved conversation on 2026-12-07: retain legacy-call compatibility, unify the bridge implementation, allow two shared-model calls, then commit and push all pending changes in the agreed repository scope.

## Global Constraints

- Preserve existing uncommitted equipment, serial, GUI, and runtime changes.
- No real equipment, desktop input, LLM inference, or production process restart during validation.
- Keep device command serialization, experiment sequencing, endpoints, and credentials unchanged.
- Default inference capacity is two requests; lifecycle/probe operations remain exclusive.
- Preserve existing lease status fields; expose additional concurrent-call status without changing old field types.
- Never retain a second independently maintained worker implementation. Standalone export, if retained, derives from the canonical source.
- No remote force-push. The user subsequently authorized integration of all AX4LAB branches and pending worktree changes into main.

## Review Focus

1. Legacy imports, monkeypatches, direct script execution, and isolated single-file distributions must execute canonical logic or provide an explicit package-required error.
2. Cancellation and backend exceptions must release only the owning lease and never strand waiters.
3. Model load/unload must not overlap either active inference slot; queued exclusive work must not be bypassed indefinitely.
4. Status must remain active while either call runs, including repeated owner labels and out-of-order completion.
5. Public commits must not contain credentials, private recordings, runtime outputs, or accidental generated binaries.

## Task 1: Canonical Windows worker

**Files:** `runtime/install/windows_pyautogui_bridge_server.py`, relevant worker tests, `runtime/device_bridges/windows_pyautogui/module.py`, installation and bridge documentation. Add a source-derived standalone exporter only if needed to preserve the documented distribution contract.

**Interfaces:** Existing installed-path imports and CLI forward to `runtime/Pyautogui_server_for_window/bridge/windows_pyautogui_bridge_server.py`. Keep the existing packaged worker, release builder, and native launcher paths authoritative.

- [x] Add failing tests proving legacy and canonical entry points expose current capabilities and one implementation, with no device action on import.
- [x] Run focused tests and record the expected failures.
- [x] Replace the obsolete implementation with a compatibility entry point; migrate behavioral tests to canonical source and retain dedicated compatibility tests.
- [x] Verify CLI help, canonical helper tests, release/install contracts, and standalone behavior without hardware.
- [x] Update owned-reference metadata and documentation to explain the single-source boundary.

## Task 2: Two concurrent LLM requests

**Files:** `runtime/backends/llm_lease.py`, `runtime/app/llm_connections.py`, `runtime/tests/unit/test_llm_lease.py`, `runtime/tests/unit/test_llm_connections.py`, relevant model-context tests and runtime documentation.

**Interfaces:** `LLMLeaseCoordinator(max_concurrency=2)` and `acquire(priority, owner, *, wait=True, exclusive=False)`. Ordinary callers retain their signatures. Model lifecycle and connection probe explicitly request exclusive access. Keep `active`, `active_owner`, `active_priority`, `last_owner`, `last_priority`, and `waiting`; add capacity and per-active-request reporting.

- [x] Add event-driven tests: two calls overlap; third queues; priority orders queued work; wait=False succeeds only with room and no queued predecessor; cancellation and exceptions clean up; duplicate owner labels remain independent.
- [x] Add exclusive lease tests against one and two ordinary calls, including cancellation of a queued exclusive request.
- [x] Run the tests before implementation and record expected failures.
- [x] Implement bounded active leases, priority admission, compatible status, and explicit lifecycle/probe exclusivity.
- [x] Verify actual AgentContext and ModuleRuntimeContext calls with a controlled backend, without model/network access. Run existing module-context and connection tests.

## Task 3: Full pending-change verification and publication

**Files:** All existing pending AX4LAB source/test/documentation changes across branches and worktrees, as explicitly confirmed by the user.

- [ ] Review pending-file inventory and publication/secret boundaries without printing credentials.
- [ ] Run safe unit/integration/JS suites for the pending equipment/serial/GUI work, then the repository's lightweight CI and publication checks. Report any remaining failures by name.
- [ ] Obtain independent code review of the bridge and concurrency changes; fix important findings and rerun affected tests.
- [ ] Stage the full agreed pending-change scope, commit, integrate into main, push main, and verify remote SHA. Report whether running services still require restart/deployment.

## Execution Notes

- Baseline: operational checkout, branch `ops/serving-pre-unit-cell`, HEAD `d738514`.
- Ruling: preserve this checkout's dirty working state in place because it is the requested publication scope; the old detached design worktree is not the current runtime source.
- Pre-flight: Task 1 and Task 2 have no shared implementation files. Task 3 consumes both plus pre-existing changes; only the primary agent stages/commits/pushes.
- Ruling: after clarification, consolidate all AX4LAB branches/worktree changes in main without modifying the running server checkout's branch or restarting it.
