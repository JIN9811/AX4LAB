<!-- atr-doc
doc_type: plan
subtype: implementation
status: active
authority: execution
audience: [developer, maintainer]
scope: [runtime, live_gui, module_contracts]
summary: Validate portable experiment recipes and System on a clean installation.
execution_status: completed
governing_design: docs/superpowers/specs/2026-12-14-experiment-recipes-design.md
related_docs: [system/standards/operator_interaction.md]
supersedes: []
-->

# Portable Experiment Recipes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reproduce an experiment rehearsal with no local settings.

**Architecture:** Use the installed graph and existing owner contracts. Keep physical approval outside portable data.

**Tech Stack:** Python, FastAPI, LangGraph, native JS, pytest.

**Spec:** [Portable recipes](../specs/2026-12-14-experiment-recipes-design.md)

## Global Constraints

Work directly on main as requested. No deployment, physical actions, approval shortcuts, or staging existing user edits. All paths below relative to runtime.

## Review Focus

- Stale measurements block admission.
- An equipment label cannot select an adapter.
- Missing owners and incompatible routes stay visible.
- Imports cannot confer approval or substitute a unit.
- System must reject stale edits and untrusted origins.

### Task 1: Approval and System checks

**Files:** tests/unit/{test_approved_run_binding,virtual_cycle_fixture,test_approved_virtual_cycle,test_live_conversation}.py, app/system_changes.py.
**Interfaces:** inventory(include_measurement_plan=True) returns private evidence in execution_measurement_plan; System takes only allowlisted source.
- [x] Reproduce HTTP 409 on approved fixtures. Test System edit on installed targets.
- [x] Repair fixture inputs, rerun approval and System tests in an isolated snapshot.

### Task 2: Portable equipment identity

**Files:** utils/equipment_profiles.py, device_bridges/lab_equipment, agents/equipment, app/main.py, web/static/windows_equipment.js, tests/unit/test_equipment_module_binding.py.
**Interfaces:** profile_id maps to an explicit installed adapter; profile_id remains the identity of every action.
- [x] Exercise a new random profile, unknown profile and legacy profile. Verify missing adapter first.
- [x] Resolve the local module through the profile registry across preflight and bridge. Test equipment suites.

### Task 3: Registry, rehearsal and delivery

**Files:** app/experiment_recipes.py, agents/analysis/research_protocols.py, app/experimental_planning.py, web/static/experiment_recipes.js, tests/unit/test_experiment_recipes.py, ../docs/tutorials, ../system/runtime.
**Interfaces:** typed versioned recipe and sealed evidence-free export, read-only capability and validation API, offline runner, ORC entry.
- [x] Reproduce missing recipe support. Exercise unknown units, missing module, changed digest, invalid curve and partial evidence.
- [x] Implement installed graph resolution and deterministic measurement, profile-aware checklist and ORC UI.
- [x] Verify isolated tests, portable round trip, browser, English/Korean walkthrough and links. Review final diff.
