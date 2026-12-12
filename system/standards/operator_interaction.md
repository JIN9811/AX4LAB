---
doc_type: standard
subtype: contract
status: active
authority: normative
audience: [developer, maintainer, reviewer]
scope: [operator_interaction, main_gui, live_gui, runtime_ide, device_workspaces]
summary: Distinguish selection, evidence, readiness and action targets across AX4LAB operator interfaces.
related_docs:
  - system/runtime/gui/visual_structure.md
  - docs/gui/gui.md
  - docs/superpowers/specs/2026-12-12-operator-ux-design.md
supersedes: []
---

# Operator interaction contract

## Summary

Before acting, an operator should know **what will change, which session it affects and why the action is available**. Afterward they should know whether the server accepted it. Short labels and one contextual message are preferable to permanent instructions.

## Normative Scope

Applies to Main, Live, Replay, Runtime IDE and every installed workspace. This governs presentation, not device authorization, graph transitions or experiment policy.

## Source of Truth

Use the owning controller's snapshot, applied setup, saved revision and device preflight. An open browser, a selected mode, a successful HTTP response or a rendered card is not execution evidence.

## Rules

1. **State.** Distinguish selected mode, connection, work in progress and readiness. A badge MUST name its subject. Use Idle for no current work; reserve Ready for an evaluated prerequisite. Unknown, unavailable, paused, failed and disconnected MUST NOT be inferred as success. A nonterminal event alone does not prove a running task.
2. **Actions.** Name verbs by effect (open a view, run a test, replay a trace). Show only inputs consumed by that path. Disable actions with known missing prerequisites and show the next possible step beside them. If clicking performs a check, label it as a check. Recheck at execution. Prevent duplicate in-flight submissions without blocking stop or recovery.
3. **Scope.** Separate recorded review from runtime controls. No archive selection may trigger a control request. Identify saved vs current settings and real vs simulated effects before execution. Do not equate Test with simulation. Never route recorded evidence into live control.
4. **Feedback.** Check transport status and application results. A rejection MUST expose a short reason and a next step using safe text. Clear transient progress on failure. If the outcome is unknown, refresh evidence, do not repeat the action. Use a status region for changes, not color alone. Do not render raw exceptions, credentials or HTML from responses.
5. **Drafts.** An edit MUST remain visibly unsaved while retained. Restoring an edited draft restores its dirty state. A failed save must not mark it saved. Do not silently transfer a draft or saved revision to an unrelated module, device or run.
6. **Access.** Primary navigation, approval, stop and recovery MUST remain reachable with chat and dock open or closed. Compact labels need accessible names. Support keyboard navigation, visible focus and status text. Keep scroll local where necessary; do not clip controls.

## Required Checks

- Run the affected UI tests and `node --test tests/js/operator_interaction.test.cjs` from `runtime`. Check empty, blocked, busy, failure, pending, paused and successful transitions.
- In an isolated, device-free environment check 1280×720 and 1920×1080. Verify tab selection, keyboard reachability, empty Replay, disabled actions and restored drafts. Use test doubles for control requests; never send hardware commands as an acceptance test.
- Verify that status refreshes send no control requests, that a rejected action can be corrected and that review does not acquire execution rights.

## Exceptions

Emergency and recovery controls follow their existing safety contract. Do not disable them solely because a status is stale, a different operation is pending or a panel is compact. Separate global controls explicitly from the selected view.

## Compliance Examples

- Correct: “Worker disconnected” and “Last check: successful” refer to different subjects. Incorrect: an unqualified green “ok” beside a blocked execution.
- Correct: “Open recording” requires a selected archive. Incorrect: a read-only selector with unlabeled controls for the current experiment.

## Change Process

Update the owner UI, its regression checks and its operator guide together. Contract changes require review against both the command owner and read-only consumers. A frontend check MUST NOT replace a server-side interlock.
