# Gripper feedback age fault — 2026-12-10

## Observed cause

At 15:37:15 KST the right gripper latched `Stale gripper feedback: age=107.6 ms`.
The recorded batch position read took 99.354943 ms and subsequent control took
8.2823 ms. Acquisition age includes both. Arm control accepted the batch just
inside its 100 ms budget; gripper control then rejected it without requesting a
fresh sample. Current feedback subsequently returned to normal, but the latched
fault continued blocking MTC.

The existing aggregate timing does not identify which motor transaction or
scheduling event caused the initial 99 ms delay. CAN error counters were zero.
The recorded idle memory trims occurred about 12 seconds after this fault, not
at the fault timestamp.

## Narrow repair

- After draining the arm and gripper velocity transactions, a stale batch
  triggers exactly one fresh calibrated reader call and a fresh velocity query.
- The new age starts **before** acquisition. The 100 ms limit is unchanged.
  Slow, missing, invalid, or faulted replacement feedback still stops control.
- Healthy cycles issue no additional queries. Arm control is not repeated.
- Calibration, multi-turn interpretation, opening endpoints, impedance gains,
  torque caps, paths, speeds, and task definitions are unchanged.
- Status includes `gripper_feedback_refreshes` per active gripper, with
  `attempted` and `recovered` counters. No continuous serial logging added.

## Verification and application

The regression reproduced the recorded 107.6 ms failure before the repair.
Targeted ROS-enabled gripper, hold, observation, coordinate, turn-reference,
endpoint, haptics, hardware-owner, torque and status tests: **190 passed**.
Tests cover successful fresh recovery and rejection of a slow, missing or
invalid replacement sample.

Only the motor owner was restarted, with both arms confirmed OFF. Its existing
startup reset checked fresh stopped/fault-free motor reports and retained OFF.
Owner PID changed from 2342188 to 1001606. Fresh feedback resumed without fault.
The existing `/api/mtc/recover` cleared the interrupted task latch without motion:
`plan_ready=true`, `native_plan_ready=true`, `recovery_required=false`. Execution
remains disabled while torque is OFF.

MoveGroup, task console, search, preloaded GraspNet, RViz, and all three camera
processes remained running. All three camera statuses reported streaming with
fresh frames. The three modified Python source/test files were mirrored to the
deployment repository. No physical motion or torque-ON test was performed.

Evidence: `.runtime/gripper-feedback-20261210/` (incident, test output, before/after
owner status, process continuity, MTC recovery, and camera status).
