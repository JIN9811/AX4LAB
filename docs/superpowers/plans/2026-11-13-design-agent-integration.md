# Design Agent Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Execute continuously from the user's go-ahead; no additional design-choice round is needed for the diagnosed integration defects.

**Goal:** Connect installed geometry inputs and exact specimen dimensions to ordinary DesignAgent execution.

**Architecture:** Normalize ordinary inputs through one catalog-backed adapter into the existing geometry request path. Preserve the legacy Gyroid BO path, manufacturing checks and physical execution boundaries.

**Tech Stack:** Python, existing FastAPI/runtime modules, pytest.

**Spec:** `docs/superpowers/specs/2026-11-13-design-agent-integration-design.md`

## Global Constraints

- No device calls, production restart, merge or push.
- All 14 installed shapes use existing providers and final-STL checks.
- Preserve legacy Gyroid BO parameter ownership.
- No invented performance evidence or automatic manufacturing approval.
- Exact XYZ request dimensions are separate from permitted envelope dimensions.

## Review Focus

- Stale Gyroid BO values leaking into a new geometry family.
- Profile deletion/revision changes or module disablement after selection.
- Invalid or oversized dimensions silently falling back to defaults.
- Planning adaptation changing a verified geometry/fingerprint.
- Dialogue validators accepting unknown fields or claiming unsupported optimization.

### Task 1: Shared ordinary-input admission

**Files:** New `runtime/workspaces/design/agent_inputs.py`; modify DesignAgent and geometry_adapter; add `runtime/tests/unit/test_design_agent_inputs.py`.

**Interfaces:** `resolve_agent_inputs(source, *, memory_root=None, catalog=None)` returns an existing-style geometry contract or None for legacy Gyroid. `catalog_input_fields` exposes installed geometry/representation-specific contracts.

- [x] Add tests for exact XYZ, all installed IDs, explicit request/profile resolution, invalid inputs and stale BO isolation; run and observe failure.
- [x] Implement normalization, explicit profile selection and direct-agent routing; retain legacy Gyroid path and correct its XYZ handling.
- [x] Run focused admission and existing design regressions; new scoped tests pass; broader baseline failures are recorded separately.

### Task 2: Ordinary conversation and controller integration

**Files:** `runtime/app/planning_dialogue.py`, `runtime/app/controller.py`, `runtime/orchestrator/supervisor.py`; new controller integration tests.

**Interfaces:** Consume Task 1 normalized contracts before the legacy two-variable publisher; preserve geometry requests/evidence through planning and publish catalog fields to the dialogue model.

- [x] Add failing tests for conversation intake, controller publication, stale BO isolation, planning preservation and generic field validation.
- [x] Implement the existing-path adapters and representation-aware required fields; no new stage or execution route.
- [x] Run focused regressions and representative generation tests with device access denied.

### Task 3: Verification and documentation

**Files:** Existing Design workspace/agent user documentation and tests.

- [x] Document ordinary request/profile examples, exact dimensions and remaining manufacturing/BO boundaries.
- [x] Run relevant Design + controller suites and attempt project test command; report unrelated failures explicitly.
- [x] Obtain one independent code review; fix important findings with regression tests.
- [x] Leave verified changes on the isolated branch, report exact test evidence and application status.
