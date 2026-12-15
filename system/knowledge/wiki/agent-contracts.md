---
{"topic_id":"agent-contracts","owner":"agent-architecture","source_refs":["system/agents/agent_api_connection_matrix.md","system/runtime/three_level_control_model.md","system/modularity.md"],"source_revision":{"system/agents/agent_api_connection_matrix.md":"29e848c111077ff78a7de5ba5e437821e17d1843265ab1c1c1ae217437537c39","system/runtime/three_level_control_model.md":"4bd05dcc64417d56dc9f9d0a9e414a71774e96912720cd8a1777984116a7331d","system/modularity.md":"3cb179483250d0e252b02f2c4424ce95491cceeaa18566147fdf65f5a26cac1f"},"verified_at":"2026-12-16T00:00:00+09:00","applicability":"Public AX4LAB reference: agent-contracts","status":"reviewed"}
---

# Agent Contracts — Roles and Handoffs

A handoff identifies the run, specimen, conditions, outputs and evidence—not just completion. Each downstream owner validates the result against its own contract.

## Follow one specimen

Trace the candidate ID from Design to the specimen and its manufacturing receipt. During transfer, check the selected robot task revision and corresponding robot run. Then match the measurement export and objective to that same specimen. A successful step in one owner is input to the next review, not a substitute for its result.

## What each owner provides

| Owner | Responsibility | Handoff |
|---|---|---|
| [Orchestrator](orchestrator-role.md) | Coordinate intent and execution | Scoped task and run contract |
| [Design](design-role.md) | Review candidate suitability | Accepted specification and rationale |
| [Specimen Making](specimen-role.md) | Execute fabrication workflow | Fabrication result and printer evidence |
| [Vision](vision-role.md) | Observe and inspect | Same-capture images and findings |
| [Manipulation](manipulation-role.md) | Supervise configured robot tasks | Execution, observation and return evidence |
| [Lab Equipment](equipment-role.md) | Run an approved test Flow | Measurement CSV and completion evidence |
| [Analysis](analysis-role.md) | Process measurements and objectives | Validated metrics and BO observation |
| [Knowledge](knowledge-role.md) | Curate and supply evidence | Source-backed context |
| [BO](bo-role.md) | Compute initial and subsequent designs | Exact coordinates and parameter space |
| [Guardian](guardian-role.md) | Review policy, safety and approval | Proceed, review or stop decision |

## Success is owner-specific

Design acceptance is not print completion. Printer telemetry reporting done does not establish completion of the current fabrication task. Valid numerical analysis may still lack the objective, coverage or provenance needed for a BO observation. None alone proves research success.

## Modular ownership

Agent packages describe owned modules and bridge dependencies. Experimental packages compose them with graph references. Importing a package does not operate equipment. ORC, KNW and GRD remain core owners.

[System guide](platform-overview.md), [agent documentation](../../agents/README.md), [experiment cycle](closed-loop.md).
