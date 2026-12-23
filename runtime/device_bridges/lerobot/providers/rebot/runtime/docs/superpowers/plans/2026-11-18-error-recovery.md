# Conditional Error Recovery Implementation Plan

> **For agentic workers:** Apply test-driven-development; implement scoped tasks with parallel UI/owner workers and one independent final review. No hardware commands or live restarts.

**Goal:** Persistent conditional per-motor recovery and collision-checked home return controlled from API and RViz.
**Architecture:** Existing CAN owner + ROS coordinator + thin clients. No second motor writer.
**Tech Stack:** Python/rclpy, existing MoveIt/Qt RViz, Python local HTTP.
**Spec:** docs/superpowers/specs/2026-11-18-error-recovery-design.md

## Global Constraints
- Default OFF; enabling/restarting never recovers existing fault; manual start is explicit.
- Do not disable healthy motors, bypass collision or freshness checks, resume interrupted work, or auto-retry incidents.
- All development in work/error-recovery-20261118/source; sync reviewed scoped files only. Preserve unrelated dirty state and AGENTS.md. No commit/push requested.
- Tests on fake CAN and isolated ROS domain only. Do not restart or operate live robot/RViz during this task.

## Review Focus
- Delayed service reply must not duplicate a reset/home request.
- ON/config changes and process restarts must not revive existing or already-attempted incidents.
- New fault/Stop/config OFF during recovery must prevent subsequent reactivation/home without dropping healthy torque.
- Exclusive recovery must reject external trajectories, teaching and gripper commands until finished; native recovery home alone is allowed.
- Config write failure must not show enabled; UI must track confirmed state and stale/disconnected status.

## Tasks
- [x] Owner: add structured motor incident and bounded nonblocking transaction; fake CAN tests first for single-joint success, unsafe conditions, missing ACK, cancellation, duplicate attempts and healthy command preservation.
- [x] Coordinator: atomic config + one-shot incident accounting; ROS services/status; abort active task and require idle; owner recovery → scoped home → terminal result. Unit and isolated integration tests.
- [x] Clients: API/connector/CLI bindings and RViz checkbox/recover/status; validation, token protection, unknown-result handling, no existing-fault trigger; Qt/API tests.
- [x] Integrate exclusive execution gate and existing home worker; launch coordinator with planning, no restarts for rearm. Cancel existing tasks and don't accept external motion until terminal state.
- [x] Build isolated ROS packages/images, run meaningful targeted tests and review. Sync source/docs/config to live and distribution; installed binaries prepared, current processes untouched. Clearly report restart required if applicable.
