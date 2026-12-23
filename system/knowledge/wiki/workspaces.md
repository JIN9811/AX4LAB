---
{"topic_id":"workspaces","owner":"documentation","source_refs":["system/runtime/runtime_ide.md","system/device_bridges/README.md","system/knowledge/wiki_memory.md","system/agents/orchestrator_agent.md","docs/gui/gui.md","docs/gui/run_resume.md"],"source_revision":{"system/runtime/runtime_ide.md":"1348d8c1a5a27d9f43869567caf2afc548ddb37526f1cffbe232f305816d15c6","system/device_bridges/README.md":"cedf28cf967ecb82cd8bd6ccef46bd7c9ff1ccc65bdbb9c074dc06955eee5a8d","system/knowledge/wiki_memory.md":"f510dfe2b5d8fd63ad99c17a1e3713c521e91935b9461903c89c456464377981","system/agents/orchestrator_agent.md":"2b95b3b81bb817c09b4d77bdeed4048752d442a922417f71a8a51d6073c98f1a","docs/gui/gui.md":"57704da36802c3397df2e668ef6a5c9d467fdcb209849586416a412ff6943955","docs/gui/run_resume.md":"c41246759ecf3507ae6e98faf09fd06d241c88259899704aac6093d4637dc309"},"verified_at":"2026-12-22T23:17:41+09:00","applicability":"Public AX4LAB reference: workspaces","status":"reviewed"}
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

## Returning to an experiment

**Setups** reopens conditions for a new draft. **Saved runs** lists eligible checkpoints. **Replay** inspects a recording. In [Virtual Lab](../../../docs/gui/gui.md#virtual-lab), select the run and specimen before comparing a design, simulation and BO observation. A repeated simulated curve cannot establish a performance difference between geometries.

## Reading Live GUI

First check the run and selected agent. Report presents owner progress/results, Artifacts exposes related files, and Timeline shows event order. Conversation text and device telemetry are not themselves agent-completion decisions.

Experimental Setup shows conditions and setting state. Message expansion and Chat pin affect presentation, not the backend contract.

## Runtime IDE

Package configuration, graph attachment, module application and execution are different states. Structural edits pass existing validation, save and activation boundaries. Deleting a node does not automatically create an alternative path.

Use **Runtime IDE → Modules → Live Canvas** to edit report presentation. Inspect a card's data contract before changing its title, size or visibility. Use **Graph** for execution links and validation. Compare the saved graph version with the version bound to the experiment. See the [control-level guide](control-levels.md) for LLM, LLM call and CODE relationships.

Approval of a generated adapter is tied to the reviewed source. A new or edited handler must be reviewed and registered before use. Registration does not isolate untrusted Python code.

## Device workspaces

Inspect printer providers, robot environments, camera observations and test-machine task connections in their owning bridge workspace. Manual controls may have real physical effects. Work performed outside the automatic experiment is not automatic handoff-success evidence.

[Runtime IDE reference](../../runtime/runtime_ide.md), [bridge index](../../device_bridges/README.md), [artifact explorer](artifacts.md).
