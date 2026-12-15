---
{"topic_id":"experimental-setup","owner":"documentation","source_refs":["system/agents/orchestrator_agent.md","system/modularity.md","docs/superpowers/specs/2026-12-13-experimental-planning-design.md"],"source_revision":{"system/agents/orchestrator_agent.md":"57540321bba3cd1f779276351aa1f5001bdaef09e4c61f7962142cf10528cd03","system/modularity.md":"3cb179483250d0e252b02f2c4424ce95491cceeaa18566147fdf65f5a26cac1f","docs/superpowers/specs/2026-12-13-experimental-planning-design.md":"f7f0e57f821fe9044b803a095b316d1ce4e20db44ab198c51da1a274cf3858b3"},"verified_at":"2026-12-16T00:00:00+09:00","applicability":"Public AX4LAB reference: experimental-setup","status":"reviewed"}
---

# Experimental Setup — Agreeing on a Run Contract

An experimental package describes a reusable configuration. The run contract specifies the researcher's agreed objective, conditions and scope. Experimental Setup shows those values and their proposed/applied state.

## What changed after a chat message?

A question explains the current configuration. A proposal describes a possible change. An applied setting belongs to its stated scope; it is not an execution approval. When comparing two runs, inspect the bound package, objective, fixed conditions, device modes and cycle contract rather than the most recent draft.

## Reviewing a proposed route

Choose **Plan with ORC** on your own Chat message. Read the destination and confirm the goal, conditions, references and open questions. This creates a proposal, not a command. Continue clarifications on the same endpoint. Typed references are not independently verified evidence.

In **ORC → Graph**, recheck the current revision against installed capabilities and Setup. A compiled graph may still lack the required handler. Compare named reviews before changing the active plan. Exported evidence is for comparison only; it cannot restore approval.

## A conversation

Researcher: What experiments are currently available?

Orchestrator: Explains the active configuration and any readiness checks still needed.

Researcher: Let's plan that experiment.

Orchestrator: Asks for the required objective, material, specimen conditions and parameter space.

Researcher: Supplies conditions or revises earlier values.

Orchestrator: Summarizes the agreement and requests execution review.

This illustrates interaction, not a fixed script. The LLM generates responses from current information. The initial greeting is bilingual; subsequent conversation follows the researcher's language.

## Updating values

Agreed inputs are saved to the same canonical Setup fields. Revised answers update their revisions and the display. Edit opens a conversation about the selected item.

Click a one-line item to open its card; click again to close it. Up to three cards can be open. Raw values and revisions belong in Technical details.

## Saving is not execution

Saving conversational inputs does not start equipment. Owner-setting proposals require separate validation and Confirm/Discard, with next-run application boundaries. Active snapshots remain unchanged; new runs read validated settings.

System questions do not reset the existing plan. Ambiguous agreement, questions, quoted examples and instructions not to execute must not become start approval. Execution requires explicit approval and existing admission checks.

[Orchestrator reference](../../agents/orchestrator_agent.md), [packages and plans](packages-and-plans.md), [test conversations](test-modes.md).
