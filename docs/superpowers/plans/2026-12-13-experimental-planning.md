<!-- atr-doc
doc_type: plan
subtype: implementation
status: active
authority: execution
audience: [developer, maintainer]
scope: [runtime, live_gui, module_contracts]
summary: Connect an explicitly selected research brief to the current ORC author, read-only validation and IDE.
execution_status: completed
governing_design: docs/superpowers/specs/2026-12-13-experimental-planning-design.md
related_docs: [system/runtime/runtime_ide.md, system/standards/operator_interaction.md]
supersedes: []
-->

# ORC experimental planning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn one confirmed Chat question into an editable ORC experiment proposal with inspectable, reproducible checks.

**Architecture:** Use the current controller lock, destination, route author, Setup owners, signed review inputs and checkpoint. Add a narrow handoff and read-only recheck to the existing Live router and render the results on the existing ORC graph, not a new planner.

**Tech Stack:** Python, FastAPI, Pydantic, LangGraph, browser JavaScript, pytest and Playwright.

**Spec:** [Experimental planning in ORC](../specs/2026-12-13-experimental-planning-design.md)

## Global Constraints

- Work on main; isolate unrelated edits and compare serving sources without deploying over them. Paths below are relative to runtime unless prefixed with ../.
- No implicit history, private memory, System context, credentials, attachments, or model-chosen tools. No change to the v5 evidence format.
- No Setup writes, execution approval, physical dispatch or Replay mutation from either endpoint. Existing operator controls are separate.
- Use mock model endpoints and disconnected fixtures. Do not start devices or change the running service.

## Review Focus

1. A goal containing "start" or "stop" is only a research question.
2. A second browser or pending clarification must not lose a draft.
3. A stale endpoint or session must not receive a late reply or a previous user's text.
4. A graph can compile while the required operation remains unbound.
5. Reopening a previously valid review after Setup changes must not show a current validation.

---

## Complete delivery scope

1. Audit serving/main capability differences without overwriting either.
2. Transfer an explicitly confirmed, structured research brief.
3. Discover current owners, capabilities and binding gaps.
4. Use the current ORC author, clarification, graph and scientific checks.
5. Compare requested, proposed and actual Setup values with provenance.
6. Link the same revision in Live and IDE, with a next action.
7. Recheck without inheriting approval or allowing device dispatch.
8. Preserve pending work, handle reload and show observed timings.
9. Save and compare named alternatives; reuse only explicitly confirmed brief inputs.
10. Produce a comparative offline RPT with observed metrics and regression evidence.

### Task 1: Explicit authoring intake

**Files:** Create app/experimental_planning.py and tests/unit/test_experimental_planning.py; register in app/main.py before app.include_router(live_messages).

**Interfaces:** POST /api/planning/route-design/brief accepts BriefRequest(Scope) with setup_revision, goal, conditions, references, unknowns and confirmed. It returns the existing route_design status and session. No selector for intent or backend.

- [x] Write test_handoff_is_never_a_command: assert calls == ["infer_experiment_route"] for "start" and "stop"; check invalid confirmation and extra history return 422, concurrent pending or stale Setup returns 409 with original pending intact. Simulate an endpoint switch during authoring.
- [x] Run pytest -q tests/unit/test_experimental_planning.py; expect missing route.
- [x] Implement register(router, get_controller). Validate bounded credential-free text and strict confirmation, recheck scope and idle state inside the planning lock, pin live_destination and call route_conversation.turn directly. Label typed references as unverified. Preserve quantities and the sealed initial_request + clarifications structure.
- [x] Run the new tests plus tests/unit/test_live_route_authoring.py and tests/unit/test_live_conversation.py; expect pass without calling a real endpoint.
- [x] Commit only the intake files and tests by path.

### Task 2: Recheck the selected review

**Files:** Extend app/experimental_planning.py and tests/unit/test_experimental_planning.py.

**Interfaces:** POST /api/planning/route-design/validate takes session_id, run_id, pending_id and review_digest. Return a non-authorizing summary with revision, checks, holds, owner differences, capability bindings and elapsed time. No raw reference text in the export.

- [x] Write test_review_is_not_authority: assert no changes to pending, Setup or run; distinguish unbound operations, held science and invalid graph. In test_old_digest_is_not_rebased assert a revised pending or foreign session returns 409 and changed Setup requires re-review.
- [x] Run pytest -q tests/unit/test_experimental_planning.py -k review; expect missing validation.
- [x] Use reviewed_run.reviewed_route(..., draft_only=True), current pending and the module catalog. Check identity before returning. Preserve all existing admission checks; do not mint approval, copy old flags, or rewrite stale evidence. Compare only quantities with declared units and owner readback. Return bounded reason codes and next steps.
- [x] Run pytest -q tests/unit/test_experimental_planning.py tests/unit/test_planning_recovery.py tests/unit/test_native_reviewed_cycle.py; require original recovery and admission behavior.
- [x] Exercise matched and unmatched comparison exports without using old approvals or executing imported input.
- [x] Commit only recheck code and tests by path.

### Task 3: Chat handoff and ORC review

**Files:** web/templates/planning.html, web/static/{live_conversation.js,live_conversation.css,planning.js,experimental_route_planning.js}, tests/ui/live_conversation.cjs.

**Interfaces:** Chat action → Task 1; acceptedRouteSession → existing Graph and IDE → Task 2. No separate approval state.

- [x] Test explicit confirmation, cancel, failure retaining edits, role filtering, invalidation on destination change, one request on double click, stale validation disappearance, and no Replay controls. Assert no request to /api/planning/message from the handoff.
- [x] Run node tests/ui/live_conversation.cjs with an isolated output directory; expect missing Plan with ORC action.
- [x] Add Plan with ORC on user text, editable fields, visible destination and Create draft. On success open ORC review; show revision, next step, user/author/owner sources, lineage, manual recheck and a bounded JSON export. Reuse existing Setup and IDE links. Discard late responses for different scopes.
- [x] Verify the mock browser flow at desktop and phone widths and run pytest -q tests/unit/test_scientific_review_display.py tests/integration/test_live_gui_runtime_layout.py.
- [x] Add and test explicit alternative capture, export/import and brief reuse. Show matched comparisons and download an offline RPT. No uncontrolled background storage.
- [x] Commit the Live changes and browser coverage by path.

### Task 4: Release evidence

**Files:** distribution-files.json, ../system/document_manifest.yaml, ../system/maintenance/repository_layout_manifest.json, ../docs/tutorials/user_manual.{en,ko}.md.

- [x] Verify new modules and user guidance are listed and tracked in a clean export. Run pytest -q tests/unit/test_distribution_layout.py tests/unit/test_document_relocation.py before updating; identify missing entries.
- [x] Document the handoff, stale or blocked review, recovery, and separate execution consent. Register new files; update only the affected identities.
- [x] Repeat the checks on an isolated export. Compare main and serving versions, report actual tests and remaining differences. Do not publish results as physical validation.
- [x] Commit the scoped documentation and manifests after diff review. No replacement of a divergent operator checkout.
