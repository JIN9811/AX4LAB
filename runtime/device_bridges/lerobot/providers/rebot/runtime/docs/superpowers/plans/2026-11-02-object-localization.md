# Object localization implementation plan

**Goal:** Accept a structured update_object_pose request from an upper agent, select a reachable wrist camera dynamically, observe and update the existing MoveIt scale scene.
**Architecture:** Local JSON job API → bounded scan worker → existing MoveIt planning/execution and RGB-D detector → acknowledged scene update. Text interpretation stays in AX4LAB. No arbitrary shell, joints or torque commands in API.
**Tech stack:** Python stdlib HTTP/SQLite, ROS 2 Jazzy, existing MoveIt OMPL and D405 capture.
**Spec / approved conversation:** Dynamic arm allocation, fallback when perception or planning fails, shared world coordinates, object pose with timestamp and evidence; scale first. Printer has no model/detector and must report unsupported.

## Constraints
- Existing physical planning graph/domain 73 and single motor owner. No auto-start/reset/torque changes.
- One job and one arm movement at a time. Stop on execution/feedback failures; only planning and perception failures permit fallback.
- Fresh measured state before plans and execution; never execute an old candidate trajectory after another movement.
- Last pose is a search prior, never fresh evidence. Commit scene only after repeatable detection and acknowledgment.
- Camera extrinsics are nominal, not calibrated. Do not claim placement accuracy or hide multi-view inconsistency.
- REST binds loopback; remote SDL connects through a tunnel. Job requests are bounded and idempotent.
- Existing RViz, VR and grasp search code remain intact. The scan API requires exclusive use of the planning UI during a running job.

## Tasks
- [x] Pure request validation, candidate ranking and workflow; tests for right-first selection, fallback, execution abort and unsupported objects.
- [x] ROS adapter: both-arm planning, sequential execution, camera capture, evidence and scene ack; plan-only live verification.
- [x] Persistent job API, duplicate/conflicting requests, cancellation, restart interruption, CLI.
- [x] Documentation, smoke tests, mirror scoped files to live and distribution paths.

## Choices
- First version uses bounded views around the last scale position; no unrestricted whole-room search.
- Three stationary frames validate each view. Multiple viewpoints are compared when requested; raw captures are retained. Point cloud fusion is not a substitute for pose consistency.
- No real automatic motion during development verification. End-to-end physical scan is reported separately from plan-only results.
- No commits requested in this turn; preserve prior uncommitted work.

## User refinement
- Mapping/SLAM-style accumulation is a future internal perception/collision layer.
- RViz displays registered object models only; no raw cloud/map publication by this job.
- Refresh replaces the existing model pose; does not create duplicate objects.

## Verification and limitations
22 tests passed; HTTP replay/cancel/idempotency passed; TSDF 155498 points. Isolated MoveIt final probe: right 3/8, left 0/8. Virtual MoveIt teardown segfault remains environment limitation. No physical action/reset/torque changes. Global cross-client lease not implemented: operator-exclusive hardware session required. Existing motor owner remains HOLD due prior stale gravity feedforward. Code review findings fixed; no commit or push requested.

## 2026-11-03 continuation: prepare physical execution without movement
- [x] Render genuinely different RGB-D views at FK poses reached along real MoveIt plans; run actual detector + TSDF + isolated scene acknowledgment.
- [x] Reserve both arm/gripper action proxies for a scan; stale lease aborts only the scan trajectory through existing cancellation, never torque OFF.
- [x] Read-only dependency/runtime preflight, reproducible commands, upper-agent client and ready report.
- [x] Review and tests; mirror scoped code to the installed workspace. Physical execution/calibration remains untested by explicit user constraint.
Ruling: A virtual kinematic trajectory replay validates coordinate/planning/perception interfaces, not motor dynamics. Do not label it physical validation.
Ruling: Current physical HOLD is not reset; software readiness and current hardware readiness are reported separately.

Continuation results: right and left virtual regions each completed two genuine CAD RGB-D viewpoints through actual MoveIt planning and scene acknowledgment. Pose errors 1.84/2.76 mm synthetic only. Hardware preflight explicitly false: pre-existing HOLD and unloaded new proxy. Physical scan not run. Shared MoveIt/proxy teardown exceptions remain reported limitations. AX4LAB copyable registry adapter added and HTTP exercised, full AX4LAB deployment not claimed.
