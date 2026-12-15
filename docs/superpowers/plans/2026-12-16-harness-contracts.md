# Installed harness contracts and core extraction implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extend installed agent and bridge behavior without hardcoding a new specialist in Core.
**Architecture:** Installed declarations own behavior. LangGraph, Guardian and the persistent workcell keep execution authority. Keep a single HTTP app and controller.
**Tech Stack:** Python, pytest, FastAPI, SQLite, vanilla JS.
**Spec:** [Contract and rollout constraints](../specs/2026-12-16-harness-contracts-design.md)

## Global Constraints

No physical actions, new instruments, user-data edits, remote package execution or automatic unlocking. Keep current APIs, graph order and emergency stop. Use main. Test in isolation.

## Review Focus

Unknown owners must not inherit another module's permissions. Duplicate tools cannot shadow trusted ones. Queued input changes invalidate stale decisions. Unverified completion retains ownership. Paths must not depend on CWD.

### Task 1: Core UI and CI

**Files:** runtime/app/main.py, controller.py and extracted app services, tests/unit/test_agent_artifact_archive.py, .github/workflows/basic-tests.yml, system/knowledge/publication_allowlist.json.
- [ ] Reproduce the artifact test from both roots. Resolve via the test file, verify both roots. Review the image and verify the commit range.
- [ ] Compare pre/post OpenAPI routes, imports and controller projections. Move contiguous domain responsibilities into focused modules, preserving dependency injection and route order. Run affected suite and commit by path.

### Task 2: Installed agent contract

**Files:** runtime/agents/{module_contract,base_agent}.py, harness/{owner_lifecycle,owner_decision}.py, installed declarations, policies/validation_policy.py, orchestrator/langgraph_runtime.py, tests/unit/test_installed_harness.py.
- [ ] Test a synthetic specialist with changed inputs, novel typed arguments, invalid output and unknown owner.
- [ ] Bind admission fields, validation and native schemas from trusted declarations. Recheck stale state, route identity and output at dispatch. Run pytest on new and owner/contract suites before commit.

### Task 3: Bridge and workcell authority

**Files:** runtime/device_bridges/module_contract.py, app/bootstrap.py, mcp_tools/tool_registry.py, policies/guardian_gate.py, experiments/resource_claims.py, app/main.py and bridge tests.
- [ ] Test duplicate names, undeclared effects, failed approval, evidence mismatch, conflicting owners and restart.
- [ ] Register installed factories without executing package instructions. Require explicit capabilities, owner checks and persistent claims for side effects. Preserve the existing experiment execution path and allow stop requests. Run isolated tests and commit.

### Task 4: Verify, release

- [ ] Update docs, distribution selection and maintenance identities. Run the Python suite, targeted CI, JS tests and offline integration. Record pre-existing failures separately.
- [ ] Check the idle service and deployment differences. Back up replaced files, apply reviewed files only, restart the AX4LAB service and verify HTTP readiness, resource identity and no experiment start. Commit by path, validate the publication range, push main and verify its SHA.
