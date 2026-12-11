# Control latency and conditional startup reset

> Execution: superpowers:executing-plans; inline implementation, existing live checkout with scoped before-copy. No unrelated checkout reset or automatic commit.

**Goal:** Remove telemetry from the motor-send critical path, remove the cross-arm read barrier before send, preserve first-fault phase evidence, and reset at planning startup only when fresh motor reports confirm torque OFF.

**Architecture:** Retain the single ROS executor and existing lifecycle serialization. Each of the existing two arm workers performs its own position read then its existing MIT/gripper step using its own acquisition start. Join before lifecycle callbacks as before. Move state/target/status delivery to a bounded latest-value worker. Do not introduce continuous asynchronous motor writers or weaken freshness/torque checks. This reduces cross-arm delay within a cycle; the next cycle still waits for completion of both arms.

**Tech:** Existing Python/rclpy, two simulated CAN workers, isolated Docker ROS domain 181.

## Constraints and alternatives

- User approved the preceding diagnosis and requested improvements plus automatic startup reset. Keep gains, axes, IK, interpolation, gripper torque settings and 100ms data-age checks unchanged.
- A fully independent continuous controller per arm would require redesigning lifecycle/lease synchronization. The scoped per-cycle change preserves existing service serialization and is selected here by implementation judgment.
- Existing `startup_reset()` and `reset_errors()` are the sole reset implementations. Never call disable as part of automatic reset; ON/unknown/unresponsive motors block reset.
- Source deployment is not runtime validation. Do not reset, enable or move hardware while its actual state is unknown. No new trajectory is needed for validation.

## Tasks

- [x] Capture baseline; failing regressions for blocked publish, asymmetric read, and first-fault timing retention.
- [x] Add bounded telemetry worker and restructure per-arm acquisition/send without changing control laws; verify simulated CAN lifecycle/hold/gripper regressions.
- [x] Add default-on conditional reset to planning start/restart and opt-out flag; test OFF, ON, unknown, live owner and cold startup paths.
- [x] Update command docs, review scoped changes, mirror live/distribution; report runtime limitations explicitly.

## Review focus

1. Telemetry must not transmit after shutdown or cause unbounded memory/threads.
2. Per-arm acquisition timestamps must precede reads, not relabel an old frame as fresh.
3. First-fault diagnostic survives later healthy ticks and later faults.
4. No automatically emitted torque OFF/clear on ON or missing mode response.
5. Existing-owner recovery and new-owner startup each use one owner and wait for fresh post-reset state.

## Verification and deployment boundary

- One fresh read-only reviewer found two shutdown races. Failing regressions reproduced delayed velocity neutralization and stale status overwriting final shutdown. CAN cleanup now precedes telemetry waiting; final status and ROS node destruction follow worker termination. After a two-second warning, a permanently blocked publication may keep shutdown waiting; no duplicate owner or automatic torque release is introduced.
- Final isolated simulated ROS/CAN suite: 148 passed. Host command/telemetry suite: 27 passed (includes the same two telemetry tests). Python syntax and CLI help checked. Logs: `work/restart-latency-20261111/` under the working root.
- Scoped LIVE and distribution files are mirrored; existing unrelated dirty files are preserved. No motor/reset/enable/motion command and no physical process restart was issued for this implementation. Owner PID2971401 remains the previously loaded code; current recorded feedback is absent with SocketCAN ENOBUFS on both arms. Actual latency improvement requires a subsequent healthy-communication startup and measurement.
