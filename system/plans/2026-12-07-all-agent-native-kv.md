<!-- atr-doc
doc_type: plan
subtype: implementation
status: active
authority: execution
audience: [developer, maintainer]
scope: [agent_decisions, llm_memory]
summary: Implement owner-native decisions and validate a smaller cache on the existing Gemma deployment.
execution_status: completed
governing_design: system/specs/2026-12-07-all-agent-native-decisions.md
related_docs: [system/runtime/agent_harness.md]
supersedes: []
-->

# All-Agent Native Decisions and KV Implementation Plan

**Goal:** Extend the existing native decision path and recover shared RAM without changing experiment behavior.

**Architecture:** Provider-native decisions, existing owner validators and dispatchers, shared two-request admission, one existing model deployment.

**Tech stack:** Existing Python/asyncio, native OpenAI-compatible transport, pytest and vLLM Kubernetes deployment.

## Global Constraints

- No physical device action, experiment launch, new model deployment, duplicate inference server or automatic provider-priority change.
- Preserve outer graph order, existing validations, approvals, evidence and exactly-once device dispatch.
- Code work occurs in the existing isolated checkout on `codex/all-agent-native-kv`.
- Operating checkout receives only reviewed scoped changes; do not merge unrelated newer modules into it.
- Follow TDD for executable changes, keep tests isolated, and distinguish offline from live-model validation.
- No push or main-branch merge is requested in this implementation turn.

### Task 1: Extend owner-native decision transport

Read the spec and `/tmp/ax4lab-operational-native-audit.md` and
`/tmp/ax4lab-cognitive-native-audit.md` for audited sites and pitfalls.

Files: shared `runtime/agents/harness/` helpers, existing decision modules,
`runtime/agents/base_agent.py`, `runtime/orchestrator/langgraph_runtime.py`,
installed module configuration only as needed, and focused tests.

1. Write failing behavior tests for native selection and existing-validator
   rejection in each owner. Test unsupported routes, malformed/multiple calls,
   wrong scope, tool names, evidence and default/virtual parity.
2. Implement a small shared native decision adapter rather than independent
   protocol parsers per owner. Explicitly map dotted legacy tool IDs to safe
   native names; preserve original owner result envelopes.
3. Integrate Orchestrator, Specimen, Vision, Manipulation, Equipment, Analysis,
   Knowledge runtime/source curation and BO actual tool decisions. Retain
   fixed authoring/Guardian prose and document exclusions, not fake tools.
4. Enable the supported installed owner configuration. Preserve explicit JSON
   mode, current API-vs-local routing, common two-request admission and
   request-local budgets. Never wrap hardware execution inside a model task.
5. Existing Design behavior must continue. Image decisions must retain images
   and existing checks; handle budget admission explicitly and safely.
6. Run focused owner/native/lease/graph regressions, plus one bounded full
   suite attempt. Report any environment or pre-existing failures by name.

Do not modify deployment files, docs, receipt manifests or the operating
checkout. Root handles those independently. No commits until root gathers
the whole-task review; provide full test evidence and changed-file list.

### Task 2: Right-size the existing model cache

Files: `runtime/deploy/nemoclaw-vllm.yaml`, startup-contract tests and live
deployment args only. Root owns actual model restart and inference.

1. Recheck idle experiment state, deployment identity, args and baseline memory.
2. Preserve existing flags; add `--kv-cache-memory-bytes 8589934592`.
3. Restart the single deployment through its existing Recreate strategy.
4. Verify load, exact model ID and capacity; run two overlapping near-32K text
   requests with actual usage and server concurrency, then native smoke.
5. Record KV reservation, GPU allocation, host MemAvailable, swap and timing.
   Restore/increase cache if the acceptance workload fails.

### Task 3: Review, scoped application and documentation

1. Independently review executable changes and resolve important findings.
2. Run actual native owner fixtures with device/optimizer/publication effects
   disabled. Validate API compatibility offline without changing user routing.
3. Port only scoped reviewed changes to the operating checkout; verify idle
   before any application restart and recheck served code/config.
4. Update existing EN/KO harness docs, system reference, evidence and identity
   receipts; run focused tests and documentation checks.
5. Report exact coverage, measured cache result and any remaining gaps.

## Completion record

The reviewed changes are applied to the idle operating checkout. Source and
operating focused regressions each passed 273 tests, followed by all nine
real-model owner checks using operating imports. Two application decisions
overlapped on the shared lease; two near-32K text requests also passed with
the single deployment's 8 GiB cache. No device action or experiment was run.
See the [validation record](../runtime/evidence/all_agent_native_kv_validation.md)
for measured memory, exact scope and unrelated baseline test/documentation
failures. Changes remain uncommitted; no main merge or push was requested.
