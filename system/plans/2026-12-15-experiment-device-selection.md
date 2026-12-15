# Experiment Device Selection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Set experiment equipment centrally without disabling workspace diagnostics or transferring motion authority.

**Architecture:** Project registered devices into one role-based snapshot. Apply reviewed changes through the existing device owners, read that snapshot for conversation and route review, and verify it again at experiment dispatch.

**Tech Stack:** Python, FastAPI, Pydantic, existing file-backed registries, vanilla JS, pytest.

**Spec:** [Experiment device selection](../specs/2026-12-15-experiment-device-selection-design.md)

## Global Constraints

- Stable IDs, no private endpoints or credentials in conversation or responses. No real equipment actions or service starts in tests.
- OFF excludes experiment allocation only. No active or suspended run retargeting; preserve manual inspection and stops.
- Local target only: RS + QM100T; no new fleet policy, no invented task or automatic fallback.
- Work in main, keep unrelated edits untouched. Paths below are relative to runtime.

## Review Focus

1. Missing selection vs explicit OFF: a restart cannot turn OFF into a legacy default.
2. Browsing Quest vs leader must not switch the physical experiment robot.
3. A stale tab, planning handoff or paused run must not change the bound equipment.
4. A saved OMX clearance recording must not run on RS after transfer.
5. External/public conversation and ambiguous commands must not leak inventory or perform changes.

### Task 1: Selection and operator API

**Files:** create `experiments/device_selection.py`, `app/device_selection.py`, `tests/unit/test_device_selection.py`; modify `app/main.py`, `utils/equipment_profiles.py` as needed.
**Interfaces:** `selection(root: Path) -> dict`, `snapshot(owner) -> dict` of revision and roles, GET /api/experiment/devices, POST /api/experiment/devices/apply with role, profile_id, revision, confirmed.

- [ ] Test `test_disabled_survives_reload`, `test_rs_variants`, `test_stale_or_busy`: assert unassigned persists, RS variants use one role, stale revision and busy changes return 409.
- [ ] Run `pytest -q tests/unit/test_device_selection.py`; expect missing selection module.
- [ ] Implement scoped selection under memory_root with atomic locked writes. Join LeRobot config, EquipmentProfileStore and fleet payload through allowlisted fields; reuse UTM worker validation and printer restrictions. Guard writes locally and during active work.
- [ ] Repeat tests; expect pass. Check diff and commit only scoped changes.

### Task 2: Planning and agent dispatch

**Files:** modify `app/route_authoring.py`, `app/route_equipment.py`, `app/controller.py`, `agents/manipulation/agent.py`, `agents/equipment/agent.py`; test `tests/unit/test_device_binding.py`.
**Interfaces:** consume selection; `bind_spec(spec: dict, root: Path) -> dict` and phase checks before transfer, clearance and UTM execution.

- [ ] Test `test_planner_uses_applied_utm`, `test_no_omx_fallback`, `test_rs_clearance`, `test_review_changed`: assert correct ID, zero old tool calls and invalidated stale review.
- [ ] Run `pytest -q tests/unit/test_device_binding.py`; expect new binding unavailable.
- [ ] Include selection in review fingerprint, replace legacy planning defaults, pin selection and reject incompatible bindings before affected physical work. Preserve test simulations and explicit per-phase saved-task validation.
- [ ] Run `pytest -q tests/unit/test_device_binding.py tests/unit/test_device_assignment.py tests/unit/test_route_equipment.py tests/unit/test_equipment_profiles.py tests/unit/test_utm_clear_cycle.py`; expect all pass, including the 27 existing assignment, projection and profile tests. Check diff and commit scoped changes.

### Task 3: Main, Chat and System

**Files:** modify `web/templates/index.html`, `web/static/live_conversation.js`, `app/live_conversation.py`; create `web/static/experiment_devices.js`, `tests/unit/test_device_conversation.py`.
**Interfaces:** consume Task 1 API; return a local read-only inventory or System review, not an executable model instruction.

- [ ] Test `test_chat_only_hands_off`, `test_system_needs_confirmation`, `test_public_no_inventory`: assert no writes before local approval and no private metadata in public answers.
- [ ] Run `pytest -q tests/unit/test_device_conversation.py`; expect missing review path.
- [ ] Add Device Workspaces selector, separate readiness from inclusion, bind Chat handoff and System review to the same selection and revision. Keep code-diff approval separate.
- [ ] Run `pytest -q tests/unit/test_device_conversation.py tests/unit/test_live_conversation.py`; expect all pass. Check main and conversation UI against isolated data, including reload, cancellation and stale review. Verify intended deployment and selection only on idle, without dispatching hardware. Commit scoped changes.
