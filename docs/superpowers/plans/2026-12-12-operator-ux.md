<!-- atr-doc
doc_type: plan
subtype: implementation
status: active
authority: execution
audience: [developer, maintainer]
scope: [operator_interaction, main_gui, live_gui, runtime_ide, device_workspaces]
summary: Check operator actions, readiness and draft behavior against the operator interaction contract.
execution_status: completed
governing_design: docs/superpowers/specs/2026-12-12-operator-ux-design.md
related_docs: [system/standards/operator_interaction.md]
supersedes: []
-->

# Operator interaction Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Match action scope and displayed state to actual behavior across the audited surfaces.

**Architecture:** Keep controls in their existing owners. Share presentation rules, not control authority. Use browser fixtures for clicks and isolated tests for request outcomes.

**Tech Stack:** Plain JavaScript, Jinja templates, CSS, node:test, Playwright.

**Spec:** [Operator interaction](../specs/2026-12-12-operator-ux-design.md)

## Global Constraints

- Work directly on main. Paths below are relative to runtime. Do not touch the running server, experiment logic, device controls or theme.
- Follow the [interaction contract](../../../system/standards/operator_interaction.md). No new dependencies or live device tests.

## Review Focus

1. A slow archive response after mode switch must not reactivate a stale selection.
2. A paused task is still alive; the badge must not read RUNNING.
3. A rejected or interrupted request must not remain pending or silently retry.
4. Tabs must be usable with both panels open at 1280×720.
5. A module switch must preserve the edited value and its unsaved mark.

### Task 1: Main, model status and archive

**Files:** web/templates/index.html, web/static/{app,run_review_picker,llm_connections,operator_interaction}.js, tests/js/operator_interaction.test.cjs.
**Interfaces:** runState(snapshot) returns a label; actionError(response, result) returns a safe reason or empty string.

- [x] Test `assert.equal(runState({is_running:true,state:{is_paused:true}}),"PAUSED")`, HTTP failure, blocked JSON, failed network and stale picker response.
- [x] Run `node --test tests/js/operator_interaction.test.cjs` and confirm missing behavior.
- [x] Integrate status and response handling; isolate recorded review, name each mode action, expose saved test boundaries and separate model activity.
- [x] Re-run the focused test; verify no runtime requests from the picker.

### Task 2: Navigation and drafts

**Files:** web/static/{styles.css,runtime_ide.js,design_workspace.js}, web/templates/{planning,runtime_ide,design}.html, tests/js/{design_workspace,operator_interaction}.test.cjs.
**Interfaces:** existing Live view buttons, IDE run-mode selector and per-module editor state.

- [x] Reproduce clipping at 1280×720, test empty selection and a 146 mm edited value after module switching. Confirm the missing dirty marker.
- [x] Make tab layout fit the actual panel width, distinguish trace replay and retain draft status. Leave report ownership and saved revision checks intact.
- [x] Run `node --test tests/js/{design_workspace,operator_interaction,runtime_ide_alignment}.test.cjs`; verify five tabs with chat open and closed.

### Task 3: Workspace states and acceptance

**Files:** web/static/{windows_equipment,printer,bo,vision_utm_device_bridge,lerobot,serial_workspace,plc}.js and corresponding templates including knowledge.html; tests/js/operator_interaction.test.cjs; ../docs/gui/gui.md.
**Interfaces:** existing connection, session, activity and readiness evidence; no new actions.

- [x] Test offline, blocked and available states with fixtures; distinguish a successful last request from readiness.
- [x] Correct scope labels, next steps and availability in affected views. Check already-working PLC and Serial controls for regressions.
- [x] Run `node --test tests/js/*.test.cjs`, `python scripts/validate_documentation.py` and `git diff --check`. Report unrelated failures separately.
- [x] Check all nine entry pages and main flows offline at 1280×720 and 1920×1080; review only the intended changes on main.
