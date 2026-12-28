---
{"topic_id":"experimental-setup","owner":"documentation","source_refs":["system/agents/orchestrator_agent.md","system/modularity.md","docs/superpowers/specs/2026-12-13-experimental-planning-design.md","docs/gui/gui.md","docs/gui/run_resume.md"],"source_revision":{"system/agents/orchestrator_agent.md":"2b95b3b81bb817c09b4d77bdeed4048752d442a922417f71a8a51d6073c98f1a","system/modularity.md":"f966788a2e181401f347c2699b6b6dc8d4b2d0d96082824bfce6cbe56520eb01","docs/superpowers/specs/2026-12-13-experimental-planning-design.md":"f7f0e57f821fe9044b803a095b316d1ce4e20db44ab198c51da1a274cf3858b3","docs/gui/gui.md":"aad09b45d3e01b45a2edcdb0fb34dbdb7b86d3392c92d650c8e1341efd63da1f","docs/gui/run_resume.md":"c41246759ecf3507ae6e98faf09fd06d241c88259899704aac6093d4637dc309"},"verified_at":"2026-12-28T14:49:55+09:00","applicability":"Public AX4LAB reference: experimental-setup","status":"reviewed"}
---

# Experimental Setup — Agreeing on a Run Contract

An experimental package describes a reusable configuration. The run contract specifies the researcher's agreed objective, conditions and scope. Experimental Setup shows those values and their proposed/applied state.

## What changed after a chat message?

A question reads the current state. A revision can update a planning input or create a proposal for an owner. Check the affected block, displayed units and revision. A follow-up question can leave the existing proposal pending.

## Reviewing a proposed route

Start from **Plan in Chat / ORC** on Main or **Live → Chat → ORC**. In **Research brief**, use **Use a chat message…** to copy a question from the current conversation. Review the destination, objective, conditions, references and open questions. Typed references still require verification.

Use **Review setup and route** when offered. Check the graph version, installed handlers, measurement source and missing inputs. In **Review workcell**, verify printer assignments, pickup stations, robot task revisions and equipment. Read each permission before confirming. Execution requires a separate decision and any outstanding approval.

## Reuse conditions or continue a run

In **Live → Chat → Setups**, check the graph version and digest under **All inputs**. Give the configuration a unique name and choose **Save setup**. **Load as draft** opens ORC in a new planning session. Inspect **Review separately** entries and reconfirm supported owner drafts. A graph mismatch requires the matching version. When the graph matches but equipment or settings have changed, review **Use current settings** before proceeding.

The earlier run retains its approvals, reservations, results and progress. To recover that run, inspect **Saved runs** and the eligible checkpoint instead. See [setup versions](../../../docs/gui/gui.md#save-and-load-an-experiment-setup) and [saved runs](../../../docs/gui/run_resume.md#saved-runs).

## A conversation

Researcher: What experiments are currently available?

Orchestrator: Explains the active configuration and any readiness checks still needed.

Researcher: Let's plan that experiment.

Orchestrator: Asks for the required objective, material, specimen conditions and parameter space.

Researcher: Supplies conditions or revises earlier values.

Orchestrator: Summarizes the agreement and requests execution review.

This illustrates interaction, not a fixed script. The LLM generates responses from current information. The initial greeting is bilingual; subsequent conversation follows the researcher's language.

## Updating values

Agreed inputs are saved to the same canonical Setup fields. Revised answers update the block and its revision. **Edit in Chat** selects that revision for discussion. Read back the accepted values before requesting execution.

Click a one-line item to open its card; click again to close it. Up to three cards can be open. Raw values and revisions belong in Technical details.

## Saving is not execution

Saving conversational inputs does not start equipment. Owner-setting proposals require separate validation and Confirm/Discard, with next-run application boundaries. Active snapshots remain unchanged; new runs read validated settings.

System questions do not reset the existing plan. Ambiguous agreement, questions, quoted examples and instructions not to execute must not become start approval. Execution requires explicit approval and existing admission checks.

[Orchestrator reference](../../agents/orchestrator_agent.md), [packages and plans](packages-and-plans.md), [test conversations](test-modes.md).
