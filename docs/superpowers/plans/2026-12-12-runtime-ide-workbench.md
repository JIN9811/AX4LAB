<!-- atr-doc
doc_type: plan
subtype: implementation
status: active
authority: execution
audience: [developer, maintainer]
scope: [operator_interaction, runtime_ide]
summary: Apply the approved operator interaction design to the IDE shell.
execution_status: in_progress
governing_design: docs/superpowers/specs/2026-12-12-operator-ux-design.md
related_docs: [system/standards/operator_interaction.md, system/runtime/runtime_ide.md]
supersedes: []
-->

# Runtime IDE workbench Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Inspect an agent and a run together without confusing draft, review, and live authority.

**Architecture:** Keep the canvas, graph state, handlers, server checks and commands. Use the existing operator helpers, document tabs, a narrow activity rail, an optional pinned inspector and an independent event dock.

**Tech Stack:** Existing browser JS, templates, CSS and node:test.

**Spec:** [Operator interaction](../specs/2026-12-12-operator-ux-design.md), [rules](../../../system/standards/operator_interaction.md) and the approved combined workbench mockup.

## Global Constraints

No backend, equipment, experiment policy or graph engine changes. No new dependencies. Use isolated fixtures only.

## Review Focus

1. Missing data must not be interpreted as ready or idle.
2. A read-only proposal never targets a run; global controls target only the controller snapshot.
3. Reject duplicate requests without delaying Stop; a stale result cannot confirm another run.
4. Retain edited tabs; switching panels must not drop navigation or commands at 1280×720.
5. Timeline inspection reads events without automatic submission or fabricated durations.

### Task 1: Bound status and actions

**Files:** runtime/web/static/runtime_ide.js, runtime/web/templates/runtime_ide.html, runtime/tests/js/runtime_ide_alignment.test.cjs

**Interfaces:** statusFromSnapshot(snapshot) returns a label; controlRuntimeRun(action) addresses the current run.

- [ ] Assert missing → UNKNOWN, emergency → E-STOP, inactive stop → STOPPED, duplicate pending submissions suppressed, review and run targets separated.
- [ ] Run `node --test runtime/tests/js/runtime_ide_alignment.test.cjs`; expect the old IDLE fallback to fail.
- [ ] Reuse AX4LABOperator and surface confirmed/rejected/unknown actions in a live region.
- [ ] Rerun the focused tests; expect zero failures. Commit by path.

### Task 2: Workbench and event navigation

**Files:** Task 1 files, runtime/web/static/runtime_workbench.{js,css}, docs/gui/gui.md and system/runtime/runtime_ide.md

**Interfaces:** Keep existing tab state and Task 1 controls. inspectTimelineEvent(index) selects evidence only.

- [ ] Test event selection without a request and time placement with missing timestamps.
- [ ] Run the focused tests; expect the old automatic dry run to fail.
- [ ] Implement the approved responsive shell, accessible disclosure and evidence controls. Document how to navigate.
- [ ] Check tabs, drawers, keyboard and dock with isolated fixtures at 1920×1080 and 1280×720, compare the JS suite with baseline and run the IDE page regression. Commit by path.

## Acceptance

Review the scoped diff and operator guide. Keep all checks offline.
