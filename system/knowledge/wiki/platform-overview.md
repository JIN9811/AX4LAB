---
{"topic_id":"platform-overview","owner":"documentation","source_refs":["docs/README.md","system/modularity.md","system/runtime/three_level_control_model.md","system/knowledge/wiki_memory.md","docs/gui/gui.md","docs/gui/run_resume.md"],"source_revision":{"docs/README.md":"674e8fbbd012b465148d5b7448db53c36ce414dd0ed0c0b956940e83698a7d3b","system/modularity.md":"f966788a2e181401f347c2699b6b6dc8d4b2d0d96082824bfce6cbe56520eb01","system/runtime/three_level_control_model.md":"4bd05dcc64417d56dc9f9d0a9e414a71774e96912720cd8a1777984116a7331d","system/knowledge/wiki_memory.md":"f510dfe2b5d8fd63ad99c17a1e3713c521e91935b9461903c89c456464377981","docs/gui/gui.md":"57704da36802c3397df2e668ef6a5c9d467fdcb209849586416a412ff6943955","docs/gui/run_resume.md":"c41246759ecf3507ae6e98faf09fd06d241c88259899704aac6093d4637dc309"},"verified_at":"2026-12-22T23:17:41+09:00","applicability":"Public AX4LAB reference: platform-overview","status":"reviewed"}
---

# AX4LAB Platform — System Guide

AX4LAB connects experiment planning, design, fabrication, observation, transfer, testing, analysis and the next design. Agents make bounded decisions, code computes and validates, and device bridges perform permitted physical actions.

## Where a question goes

Use Chat to ask how AX4LAB works. Use ORC to discuss a specific run, check what is missing or review a proposed change. The selected experiment package and current owner evidence determine what is actually available. For example, a documented geometry can be generated successfully and still require a manufacturing review.

For experiment assignments, open **Device Workspaces → Experiment devices** or ask Chat which devices are selected. Review changes in System. Off excludes an instrument from experiment allocation, not workspace inspection. A selected robot still needs a compatible task for each phase; selecting a profile does not start a service or authorize motion.

For a new experiment from saved conditions, open **Setups → Load as draft**. For unfinished work, inspect the original run under **Saved runs**. **Restore paused** loads an eligible checkpoint. **Resume** can continue physical work. Check the [recovery guide](recovery.md) before acting.

## Start here

1. [Experiment cycle](closed-loop.md): from one specimen to the next candidate.
2. [Packages and plans](packages-and-plans.md): agents, bridges, reusable experiments and contracts.
3. [Conversation and Setup](experimental-setup.md): agreeing on experiment conditions.
4. [Test modes](test-modes.md): virtual bridges, installed printers and physical printing.
5. [GUIs and workspaces](workspaces.md): where to inspect each part of the system.
6. [Metrics](measurement-metrics.md), [BO plots](bo-visualization.md) and [artifacts](artifacts.md): interpreting results.
7. [Agent roles and handoffs](agent-contracts.md): responsibilities and detailed guides.

## Responsibility boundaries

| Area | Responsibility |
|---|---|
| High | Bounded LLM reasoning and decisions |
| Middle | APIs, internal processes, computation, validation and tool calls |
| Low | Physical execution through bridges and drivers |
| Guardian | Safety, approval and stop conditions across levels |
| Knowledge | Preserving and delivering source-backed information and evidence |

These are responsibility boundaries, not folder locations or file counts. See [control levels](control-levels.md).

## Using this Wiki

Operational LLM decisions receive only a reviewed, owner-specific Runtime decision reference excerpt. Full articles remain available for user-facing explanations and Wiki browsing. Examples, historical recovery paths, UI limits and described defaults are not executable rules, current observations or extra acceptance conditions. Missing Wiki material is not itself missing experimental evidence.

See the [runtime reference safety audit](../runtime_reference_safety.md) for the reviewed boundary and page-by-page disposition.

The Wiki is public reference material for readers and agents. Current device availability, the active graph and the run contract must be checked with runtime owners. A documented capability is not proof of readiness or permission to execute.

Each page records its sources and review date. Changed source documents can make a page stale and require review. Private conversations and past experimental results are not automatically published here.

[Documentation index](../../../docs/README.md), [modularity guide](../../modularity.md).
