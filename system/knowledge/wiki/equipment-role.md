---
{"topic_id":"equipment-role","owner":"equipment_agent","source_refs":["system/agents/equipment_agent.md","docs/gui/run_resume.md"],"source_revision":{"system/agents/equipment_agent.md":"f10c462d7895eff1157739cc567d1eefa289082ca9e18f93071aabcf764e6886","docs/gui/run_resume.md":"c41246759ecf3507ae6e98faf09fd06d241c88259899704aac6093d4637dc309"},"verified_at":"2026-12-22T22:33:00+09:00","applicability":"Public AX4LAB reference: equipment-role","status":"reviewed"}
---

# Lab Equipment Agent — Testing and Measurement Handoff

## Runtime decision reference

Equipment reviews the supplied approved Flow, scoped task results and measurement export. Current Flow definitions and code-owned gates determine required steps. Documentation is not an instruction to reorder or repeat Skills. A file or a previous success alone does not prove this execution completed.

## Overview

Lab Equipment (EQP) executes configured Skills and Flows in an approved order, then reviews test completion and measurement export. Arbitrary model text is not executed as an equipment command.

## When the export exists but the run paused

Compare the ordered completed blocks with the saved decision scope. Revalidation can reuse a completed workflow only when the run, specimen and export still match, including the CSV digest. A fresh screenshot supports the review; it cannot establish an unrecorded physical action. An uncertain partial run is not a completed test.

## Profile, Skill and Flow

A Profile defines the equipment and execution environment. A Skill is a configured task; a Flow combines tasks with ordering and conditions. The agent selects and reviews supplied Flow candidates. Existing Windows/Local workers and bridges perform the physical work.

## From input to Analysis

1. Receive specimen identity, test conditions and approved scope.
2. Check readiness and manage configured Skills.
3. Collect test state, screens, observations and exported CSV for terminal review.
4. Follow Manipulation removal and Vision confirmation paths where required.
5. Hand verified measurements and provenance to Analysis.

CSV existence alone does not satisfy completion. Run/specimen identity, integrity and completed task order must also agree.

## Choosing a recovery action

If the hold offers **Review completed test**, match the original test number and export before reviewing the saved result. A subsequent **Review disposal** is a separate decision. Starting pickup and disposal can move the robot. Follow the [saved step](../../../docs/gui/run_resume.md#saved-runs) for the original run.

## Handling errors

If a physical test completed but terminal review failed, recovery can revalidate the same run scope and original CSV hash. It does not repeat Skills or substitute another specimen. Partial execution or uncertain external effects remain blocked.

Read Flow progress, actual block results, terminal review and handoff status together. Previous failures remain in the audit history and are distinct from the current decision.

[Equipment reference](../../agents/equipment_agent.md), [Analysis role](analysis-role.md), [recovery](recovery.md).
