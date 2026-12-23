---
{"topic_id":"guardian-role","owner":"guardian_agent","source_refs":["system/agents/guardian_agent.md","system/device_bridges/plc_safety_bridge.md","system/runtime/test_mode.md"],"source_revision":{"system/agents/guardian_agent.md":"5ed3da37a270eb9be53787f8b4582c43313fa294f0a3c7428efee4f1ca8bc4d2","system/device_bridges/plc_safety_bridge.md":"1be2617c3324e3ed88230d023fba8eef8c04f8b2fda6186d817c0741f4bf4f4c","system/runtime/test_mode.md":"8e5cab5b7bb239a506a7cdc90b2bbd75dd2fdc10b06d16dd6377d6e3dd629143"},"verified_at":"2026-12-22T23:34:21+09:00","applicability":"Public AX4LAB reference: guardian-role","status":"reviewed"}
---

# Guardian Agent — Progression and Safety Boundaries

## Runtime decision reference

Guardian reviews current scoped safety, policy and execution evidence. Deterministic gates, active approvals and operator stops retain authority. Documentation and past incidents alone establish neither a current hazard nor current clearance. Do not add or remove thresholds, required checks or recovery permissions from reference prose.

## Overview

Guardian (GRD) evaluates policy, risk, health, evidence, approval and stop conditions to produce proceed, review, stop or error outcomes. It remains a core platform owner, distinct from ORC planning and bridges that perform physical stops.

## Reading a stop after recovery

Compare the current gate, owner report and run identity with the incident timeline. A previously resolved incident remains visible for audit. That history cannot replace a fresh check of a current blocker, and an empty incident list is not evidence that a physical stop has cleared.

## Two decision layers

Deterministic gates evaluate stop requests, valid state, policy, approvals and failures. Bounded LLM review considers policy and failure evidence; prose cannot authorize a state blocked by code. Unknown states do not become fallback success.

An approval request is not clearance. Independent blockers still apply after an operator responds. Check the current scope before resuming; an earlier approval is not a general permission to execute another action.

| Check | Question |
|---|---|
| Current state and health | Is the information valid for this decision? |
| Failures and uncertain effects | Is there evidence that repeating work is permissible? |
| Approvals and stops | Are owner and operator decisions respected? |
| Handoff evidence | Does it match the current run and support the next step? |

Past incidents are audit history, not necessarily current failures. Past success is not current safety clearance.

Unused transport diagnostics are not automatically current equipment faults. Runtime code classifies the actually selected transfer route and same-task evidence; this page does not grant a transport exception. Missing optional reports are not reported failures or passed checks. Current device alarms and required readiness evidence retain their own gates.

## When a test ends early

Compare **Total Cycles** with the admitted request, completed count and Guardian termination reason. A planned TEST run follows its admitted cycle contract. Guardian uses the configured fallback only for a run without that contract. Check the completed count before interpreting `termination_kind=cycle_budget`. See [test modes](test-modes.md).

## Owner plans and PLC

The Guardian owner plan supplies supported advisory evidence context for future runs. It cannot remove thresholds, deterministic checks, operator stops or equipment interlocks.

The PLC service latch is checked separately during start, recovery and Resume. Restoring a checkpoint does not clear the latch. A software stop request and the resulting physical stop are distinct facts.

Read the decision rationale, current blockers, required approvals, next action and incident history separately. Merely viewing the report does not resolve an approval.

[Guardian reference](../../agents/guardian_agent.md), [PLC bridge](../../device_bridges/plc_safety_bridge.md), [recovery boundaries](recovery.md).
