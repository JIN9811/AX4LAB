---
doc_type: design
subtype: feature
status: active
authority: proposal
audience: [developer, operator]
scope: [operator_interaction, main_gui, live_gui, runtime_ide, device_workspaces]
summary: Make action targets, status evidence and preserved drafts unambiguous in the existing AX4LAB screens.
decision_status: approved
related_docs: [system/standards/operator_interaction.md, docs/gui/gui.md]
supersedes: []
---

# Operator interaction across AX4LAB

## Summary

Apply the [six interaction rules](../../../system/standards/operator_interaction.md) to existing pages. The audit found ambiguous main control targets, invisible rejection reasons, clipped Live tabs and retained edits without a dirty indicator.

## Approaches and decision

Isolated copy fixes are small but leave request handling and state inference inconsistent. Replacing the shell would disturb module ownership and working controls. The target is a common contract and small, tested presentation helpers, with each existing workspace responsible for interpreting its prerequisites. No new framework, backend command, graph change, automatic device action, theme or parallel control path.

## Target behavior

- Separate the main recorded-session picker from runtime operations. Show valid actions, short rejection reasons and the known test execution boundary. Distinguish a Runtime IDE trace replay from opening an archive.
- Keep the five Live tabs and emergency controls accessible at desktop and compact sizes. Do not change the active owner, attention policy or report content.
- Preserve Design values and their unsaved indication. Distinguish model activity, device connectivity, last check, agent work and run readiness in the nine workspaces. Preserve valid offline operations and safety controls.
- Verify with isolated fixtures and real rendered layouts. A successful UI check is not equipment validation.
