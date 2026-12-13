# Runtime endpoint priority implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Select local inference when ready, otherwise an enabled API, for every inherited route.
**Architecture:** One upper-level route function consumes the task, operator overrides and shared readiness. The GUI and all consumers reuse the resulting ordered attempts without their own policy.
**Tech Stack:** Python, FastAPI, httpx, vanilla JS, pytest.
**Spec:** [Runtime endpoint priority](../specs/2026-12-13-runtime-endpoint-priority-design.md)

## Global Constraints

No model-name rules, key changes, hardware, experiment changes or mid-turn provider switching. Respect configured endpoint and explicit agent pins. Preserve unrelated edits in both installations.

## Review Focus

- A ready worker does not prove the orchestrator is ready.
- Loading and stale model evidence must not count as serving.
- Local-only data stays on the selected destination.
- A pin cannot be superseded by global priority.
- Loading another endpoint under the same ID invalidates the old observation.

### Task 1: Runtime selection

**Files:** runtime/backends/endpoint_routes.py, runtime/backends/vllm_client.py, runtime/agents/base_agent.py, runtime/tests/unit/test_model_router.py

- [ ] Add ready/offline, role separation, replacement and explicit pin cases. Assert the provider receiving a request, not just labels.
- [ ] Run `pytest tests/unit/test_model_router.py` from runtime; expect ready-local assertions to fail.
- [ ] Implement `inference_routes(ctx, task, *, active=None, llm=None)` returning ordered provider/backend/reference/role tuples. Read bounded shared serving evidence without starting models. Route ordinary agent requests through it.
- [ ] Run the same tests, expect passing. Review the scoped diff.

### Task 2: Bind consumers and present selection

**Files:** runtime/{app/{chat_attachment_routes,controller,main},agents/harness/integration,orchestrator/langgraph_runtime,knowledge/source_runtime}.py, runtime/web/static/{app,llm_connections}.js, docs/gui/gui.md

- [ ] Exercise the Live destination, pinned and inherited harness decisions, API-only and local-only cases with fake providers. Run `pytest tests/unit/test_model_router.py tests/unit/test_source_runtime.py tests/unit/test_owner_native_decisions.py` to reproduce mismatches.
- [ ] Use the same route function for Live, native tools, module overrides, Module Designer, EQP demonstration analysis and curation. Bind each admission to its chosen destination. Report provider and model from the runtime and use that in the GUI, without exposing credentials.
- [ ] Rerun the focused checks and disconnected suite; distinguish existing failures. Verify the idle server against the already running local model and confirm the API setting is unchanged. Review only the intended files.
