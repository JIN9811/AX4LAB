# XRoboToolkit mock integration implementation plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Replace the hand-written Quest browser input with the upstream XRoboToolkit Quest app and ARM64 service, feeding the existing MoveIt mock graph.

**Architecture:** Run the upstream native service on the host. Consume its official C SDK callbacks using ctypes, preserving complete frame timestamps and both controllers rather than polling independently cached getters. Convert each new frame into the existing authenticated localhost WebSocket input protocol. Existing supervisor remains the sole mock command publisher and owns clutch, limits and MoveIt Servo.

**Tech Stack:** XRoboToolkit Quest 1.0.1, ARM64 headless service 1.0.0.0, Python 3.12, websockets 10.4, ROS2 Jazzy/MoveIt Servo.

**Spec:** User-approved XRoboToolkit adoption in this conversation; constraints below are the bounded specification.

## Global Constraints
- Mock only; no CAN/serial/physical backend, no RViz restart or geometry changes.
- Preserve 4-digit PIN; read existing token from file/environment, never commit it.
- Use upstream app, service and SDK; no custom VR rendering and no Placo installation.
- Never convert old SDK cached state into fresh human input. Reject stale, future, duplicate and malformed frames.
- Fresh callbacks with missing controllers, loss of application focus, disconnect or no controller input invalidate control.
- Buttons: left X requests activation, left Y requests reset. Grip >0.9 engages that arm; trigger controls gripper. No automatic activation.
- Quest APK currently does not transmit per-controller tracking-valid flags; this is a documented mock-only limitation.
- Existing ROS mock settings and limits remain authoritative. Do not claim headset success before observing real input.

## Review Focus
- Missing controller data must not reuse a prior pose.
- Duplicate and delayed packets must not renew the input lease.
- Device switching must not mix two operators.
- Buttons held over reconnect must not auto-activate.
- Thread callback and WebSocket send timing must preserve source age.

### Task 1: Runtime preparation
- [x] Verify upstream release SHA256; extract service locally, resolve dependencies without changing the LeRobot environment.
- [x] Start headless service and prove native SDK connects; stage verified APK and local Ubuntu ADB.
- [x] Record versions, locations and remaining headset prerequisite.

### Task 2: SDK-to-mock adapter
**Files:** `rebot_vr_mock/xr_input.py`, `rebot_vr_mock/xr_sdk.py`, `tools/xrobotoolkit_bridge.py`, `tests/test_xr_input.py`.
**Interfaces:** SDK callback produces `(device_id, raw_json, receipt_wall, receipt_monotonic)`. Decoder produces new input packets and explicit mode requests. Bridge sends existing `input`, `arm`, `reset` messages over authenticated loopback WebSocket.
- [x] Write failing tests for a valid two-hand frame, missing/invalid hand, replay/staleness, focus loss, other device, and button edges after interruption.
- [x] Implement pure decoder with original Unix source timestamp, monotonic sequence, finite normalized pose checks and device pinning.
- [x] Implement official C SDK callback bindings and watchdog bridge; connect without auto-arm.
- [x] Run unit suite and real SDK smoke test.

### Task 3: Verify and document
- [x] Run adapter-to-WebSocket-to-ROS delivery test with explicit synthetic fixture; reset to HOLD afterwards, clearly distinguish synthetic from Quest evidence.
- [x] Install upstream APK when Quest is available; check controller stream without enabling movement first.
- [x] Document upstream reuse, runtime startup, user controls, tracking limitation and what was actually tested.
- [x] Review complete diff; commit verified implementation. If Quest is unavailable, leave host ready and explicitly report remaining device action.

## Execution result

Completed host setup, Quest installation, 34 unit tests, actual WebSocket/ROS fixture check, and actual Quest X/grip -> TELEOP -> both mock arms joint motion. Runtime details and remaining coordinate/long-duration limitations are in `docs/xrobotoolkit.md`. No physical robot or RViz restart. Original Python teleop example is used as architecture reference; production reuse is the official Quest APK, PC service and native SDK.
