---
{"topic_id":"manipulation-role","owner":"manipulation_agent","source_refs":["system/agents/manipulation_agent.md"],"source_revision":{"system/agents/manipulation_agent.md":"bbe70cd5b90de6487d354a519cbb95d401eb1c887b9a744da1339210387e7991"},"verified_at":"2026-12-22T22:33:00+09:00","applicability":"Public AX4LAB reference: manipulation-role","status":"reviewed"}
---

# Manipulation Agent — Robot Tasks and Result Review

## Runtime decision reference

Manipulation supervises only the supplied robot task and registered executor. The current task contract determines required observations and completion checks. Commands, telemetry and visual confirmation are distinct evidence. Descriptions of other task phases do not authorize extra motion, replay or home checks.

## Overview

Manipulation (MAN) supervises configured policies, Skills and replay tasks within delegated scope. The LLM does not generate arbitrary joint commands or new robot policies.

## A saved transfer is not a new plan

For a saved MTC task, the task ID, revision, target and backend mode identify the plan. Its dispatch is associated with one robot run and the research run, loop and specimen. If the acknowledgement is missing, the owner status for that robot run matters. A planned trajectory, completed execution and verified placement answer different questions.

## Execution sequence

1. Check specimen/run scope, configured Skills and valid Vision evidence.
2. Use bounded model review to assess task/executor suitability.
3. Pass bridge preflight, approval and safety gates.
4. Collect logs, measured joints, target telemetry and terminal state.
5. Review the result after Vision confirmation, then hand off or hold.

Use the latest execution evidence from the same session. An initial action count of zero does not invalidate later motion; a missing terminal counter does not prove that no motion occurred.

## Before and after testing

Initial tasks transfer and place the specimen. On the recorded removal route, post-test work runs the configured replay, checks home return against the last recorded observation state, and obtains a separate Vision clearance check. If dispatch acknowledgement is missing, reconcile the existing robot run with its owner before considering any further action.

Command completion, measured home return and an observed empty platen are distinct evidence requirements.

## Reading the report

Live Robot Pose distinguishes measured posture from the policy-target ghost. Policy Tracking shows measured and target values for selected joints. Visual alignment in the 3D environment does not prove collision safety or successful placement.

Failure, stop or uncertain external effects must not trigger automatic replay. Revalidating preserved completion evidence is different from initiating new physical work.

[Manipulation reference](../../agents/manipulation_agent.md), [Vision role](vision-role.md), [recovery boundaries](recovery.md).
