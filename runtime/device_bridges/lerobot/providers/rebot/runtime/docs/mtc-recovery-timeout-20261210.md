# MTC recovery reply timeout — 2026-12-10

At approximately 16:30 KST, motor owner 1306645 had both arms enabled,
no motor/feedback faults, and no active tracking. All three cameras streamed.
The MTC API nevertheless reported `busy=true`, no active run, and
`복구 응답을 기다리고 있습니다.` for an unfinished recovery service future.
The planning/search processes had restarted around 16:29; the API and native
task process were still the older processes. The retained future did not expose
its step, so the exact lost response cannot be established from the old state.

`RosRuntime._recovery_trigger` waited 10 seconds and raised on timeout, but left
the unfinished future in `_mtc_recovery_pending`. Health and every later recovery
attempt treated it as perpetually busy. Reconnect also did nothing because
health claimed connected while awaiting that response.

The repair retires the local pending request on completion/timeout, cancels its
local future if unfinished, and clears that pending slot. A timeout leaves an
explicit step-specific recovery error, blocks ordinary execution, and allows a
new recovery attempt with fresh hardware/worker checks. It does not assume the
remote operation was canceled or succeeded. The error clears only after the
existing recovery sequence and status response succeed. Motor recovery/start
semantics, task algorithms, poses, speeds and gripper control are unchanged.

Regression reproduced permanent busy before the fix. Recovery, status polling,
server and MTC API tests: **44 passed**. Runtime source was copied into the task
container and persisted in `rebot-tasks:jazzy`; the task container was restarted
while idle. Motor owner, torque, MoveGroup, RViz and host camera/search processes
were retained. The task-container restart also expires its native pick-planner
cache; the existing `PickPlannerWorker.warm` reloads it before the next task.
GraspNet weights remain in the host worker.

After application: API `ready`, `plan_ready`, `native_plan_ready` true;
`busy`, `recovery_required` false. Saved task definitions are identical. Motor
owner PID and enabled state are unchanged, with no faults. All cameras have fresh
frames. No trajectory, gripper or torque command was sent.

Evidence: `.runtime/mtc-recovery-timeout-20261210/`.
