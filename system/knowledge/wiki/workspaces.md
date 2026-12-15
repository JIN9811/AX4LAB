---
{"topic_id":"workspaces","owner":"documentation","source_refs":["system/runtime/runtime_ide.md","system/device_bridges/README.md","system/knowledge/wiki_memory.md","system/agents/orchestrator_agent.md"],"source_revision":{"system/runtime/runtime_ide.md":"4777d01615ae4b7871088b98023e8428c80a537946b9f612ba047c829f638c2a","system/device_bridges/README.md":"e27b474967c6b46a6d5378e34550ac2673a1f3a0ba7c35a735488922b01d6421","system/knowledge/wiki_memory.md":"d295406dcd5e3e6152855faca5eece2fce11ceb36d805a3a1a09922a00ef7f1a","system/agents/orchestrator_agent.md":"6831b39660b4939324c3fe1854a3f50d6520c53a036cf9ea1f76dfa5f1b64725"},"verified_at":"2026-12-16T00:00:00+09:00","applicability":"Public AX4LAB reference: workspaces","status":"reviewed"}
---

# Workspaces — Where to Inspect the System

AX4LAB separates model/run control, experiment monitoring, configuration and device diagnostics. Opening a screen or selecting an item does not itself approve or execute an experiment.

| Screen | Primary purpose |
|---|---|
| Main GUI | Model/run controls and workspace entry points |
| Live GUI | Research conversation, Setup, agent Reports and evidence |
| Runtime IDE | Graph/module structure, connections, validation and versions |
| Device Workspace | Bridge connections, settings, state and manual diagnostics |
| Knowledge Workspace | Wiki, Memory, Source Library, Delivery and Ontology |

## Where to ask a question

Use Chat for platform explanations, ORC for the selected experiment and System for local source review. The destination label identifies the configured model, not proof that a request succeeded. For a missing handoff, compare the selected run, owner report, Timeline and Artifacts before inspecting the draft in Runtime IDE.

## Reading Live GUI

First check the run and selected agent. Report presents owner progress/results, Artifacts exposes related files, and Timeline shows event order. Conversation text and device telemetry are not themselves agent-completion decisions.

Experimental Setup shows conditions and setting state. Message expansion and Chat pin affect presentation, not the backend contract.

## Runtime IDE

Package configuration, graph attachment, module application and execution are different states. Structural edits pass existing validation, save and activation boundaries. Deleting a node does not automatically create an alternative path.

Read LLM, LLM call and CODE relationships using the [control-level guide](control-levels.md).

Approval of a generated adapter is tied to the reviewed source. A new or edited handler must be reviewed and registered before use. Registration does not isolate untrusted Python code.

## Device workspaces

Inspect printer providers, robot environments, camera observations and test-machine task connections in their owning bridge workspace. Manual controls may have real physical effects. Work performed outside the automatic experiment is not automatic handoff-success evidence.

[Runtime IDE reference](../../runtime/runtime_ide.md), [bridge index](../../device_bridges/README.md), [artifact explorer](artifacts.md).
