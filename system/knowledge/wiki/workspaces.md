---
{"topic_id":"workspaces","owner":"documentation","source_refs":["system/runtime/runtime_ide.md","system/device_bridges/README.md","system/knowledge/wiki_memory.md","system/agents/orchestrator_agent.md"],"source_revision":{"system/runtime/runtime_ide.md":"e1667acb4cdb9afe53f73c132ad50922374e73fb6b3cf1c5b511da2f99085b93","system/device_bridges/README.md":"dc1b0f2b6bbe9df7e6b3f807493ff5c083569ee8a255b7a49f288c08deb534b3","system/knowledge/wiki_memory.md":"da12ded5a60dd545948fd689fa52cc8c2ba8d0940351c9d402883eccbf376c20","system/agents/orchestrator_agent.md":"57540321bba3cd1f779276351aa1f5001bdaef09e4c61f7962142cf10528cd03"},"verified_at":"2026-12-16T00:00:00+09:00","applicability":"Public AX4LAB reference: workspaces","status":"reviewed"}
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
