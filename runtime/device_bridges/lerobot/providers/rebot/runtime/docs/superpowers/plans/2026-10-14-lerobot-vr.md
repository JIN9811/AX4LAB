# Native LeRobot Quest leader implementation plan

> Implement inline with superpowers:executing-plans; user approved this integration in the existing session.

**Goal:** A native LeRobot Quest leader/follower pair, shared camera return video, and one-command lifecycle.
**Architecture:** Third-party plugin → local ROS broker → existing single motor owner; existing IK/JTC remains the leader backend. Plugin Robot owns RGB-D acquisition and Quest preview once.
**Tech Stack:** Existing LeRobot/Conda, ROS Jazzy, Unix JSON RPC, RealSense, PyAV/NVENC.
**Spec:** ../specs/2026-10-14-lerobot-vr.md

## Constraints

No AGENTS.md edits, no motor-zero writes, no automatic torque OFF/ON, no second CAN/camera owner. Keep existing v2 side mapping, IK and axes. Validate real integration with torque OFF only. Work in the existing feat/mock-vr-moveit checkout because installed/runtime paths and prior uncommitted requested changes belong here.

## Review focus

Stale source stamps must survive round trips; second sessions must fail ownership; disconnect must preserve HOLD; camera startup failure must clean up; legacy direct JTC output must never bypass LeRobot.

## Tasks

- [x] 1. `lerobot_contract.py` and `tools/lerobot_broker.py`: fresh source snapshots, one-use bounded tickets, strict action identity, observation/status, `/lerobot/targets`. Tests for stale/reused/changed vectors and schema. No CAN access.
- [x] 2. Plugin `lerobot_plugin/lerobot_teleoperator_quest3`: configs and Teleoperator/Robot implementations with shared runtime, stock factory discovery, fixed feature schema, cameras/video, cleanup. Test actual LeRobot loop against an in-memory broker and camera values.
- [x] 3. Lifecycle: hardware owner input mode, core preparation vs native-session background start, stop/restart/status/logs, common camera lock, ready/status file. Test no automatic torque, duplicate owner rejection, no recursion, mode mismatch.
- [x] 4. Apply torque-OFF v2 migration, editable install without dependency upgrades; run official CLI registration, real camera loop/Quest sender checks. No movement. Record exact outcomes.
- [x] 5. Update commented cheat sheet, native-integration document and setup archive; fresh review, focused checks. Keep pending headset visual/motor-following checks explicit.

Each task: write failing behavioral tests, implement, run relevant suite, update the ledger. Do not re-confirm already approved scope or turn this into an unrelated control rewrite.
