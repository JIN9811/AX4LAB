---
{"topic_id":"closed-loop","owner":"documentation","source_refs":["system/agents/agent_api_connection_matrix.md","system/agents/equipment_agent.md","system/agents/bo_agent.md","system/agents/orchestrator_agent.md"],"source_revision":{"system/agents/agent_api_connection_matrix.md":"29e848c111077ff78a7de5ba5e437821e17d1843265ab1c1c1ae217437537c39","system/agents/equipment_agent.md":"bd3f0aa3a8aaccb5f763b48feaeb3b85b921e875c8f4006e63d784dc5d646361","system/agents/bo_agent.md":"1fde7bb6d52c0fe5fa1a08b89b15dfd43926afdee53998e86c4674b7a36fdf04","system/agents/orchestrator_agent.md":"57540321bba3cd1f779276351aa1f5001bdaef09e4c61f7962142cf10528cd03"},"verified_at":"2026-12-16T00:00:00+09:00","applicability":"Public AX4LAB reference: closed-loop","status":"reviewed"}
---

# Closed Loop — From Specimen to Next Design

The experiment cycle turns agreed conditions into a specimen and measurements, then feeds the results into the next design. Actual graph transitions and owner gates govern execution, not a simplified sequence diagram.

## Why a cycle count can differ from an observation count

One cycle can contain a recovery attempt, several owner calls and many artifacts. Only measurements accepted against the objective enter the eligible observation set. On the last approved cycle, BO assesses that set without scheduling an extra specimen; Guardian and run completion still have their own outcomes.

## One cycle

1. Orchestrator collects goals and conditions, defining the run contract and task scope.
2. Design preserves requested coordinates while checking candidates and manufacturing constraints.
3. Specimen Making executes fabrication and supplies evidence.
4. Vision and Manipulation perform the required observation, transfer and placement checks.
5. Lab Equipment runs the approved test Flow and exports measurements.
6. Required post-test removal involves Manipulation and a separate Vision check.
7. Analysis processes original data and validates objective metrics.
8. Knowledge curates evidence and BO computes the next coordinates.
9. The plan and existing supervisory/safety conditions lead to the next Design, completion or a hold.

## Beyond the arrows

Even an Equipment-to-Analysis summary may contain removal, home-return and visual-clearance gates. Guardian is not merely a final review step; equipment interlocks and approvals remain active at the relevant boundaries.

The first LHS request can precede measurement. This applies BO initialization policy without fabricating observations. Subsequent points follow initial-design progress or the active optimization policy.

## Completion and repetition

Each success belongs to its owner's task. Design acceptance, print completion, a valid measurement and achievement of the research goal are different states. Passing results to another cycle does not waive fixed conditions or safety checks.

[Handoff contracts](agent-contracts.md), [test modes](test-modes.md), [Equipment reference](../../agents/equipment_agent.md), [BO reference](../../agents/bo_agent.md).
