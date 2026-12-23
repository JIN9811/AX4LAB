# VR current equipment integration

> Implement inline with superpowers:executing-plans. Scope confirmed by user: integrate the current equipment environment.

**Goal:** Keep Quest teleoperation consistent with the current 45-degree mounts, grippers, table, UTM and scale, using existing control-stability components.

**Architecture:** Keep the shared model builder and Quest → Placo → JTC → LeRobot path. Correct the obsolete gripper conversions to the shared 50mm/5rad coordinate scale while retaining the 270-degree motor command limit. Reuse the existing telemetry child process and scale scene publisher. No dependency upgrades, IK replacement, gain changes, motor start, or live-session restart.

**Approach:** Extend the existing VR path; duplicating the planning graph would add competing control publishers and unrelated execution features.

**Tech stack:** Python, ROS 2 Jazzy, MoveIt, Placo, existing LeRobot plugin.

- [x] Reproduce model-seed/feedback/output mismatch and ensure 270-degree command cap.
- [x] Correct seed, supervisor trigger range and output inverse conversion; run coordinate, gate and synchronization regressions.
- [x] Enable existing isolated telemetry for VR owner; verify command construction and process telemetry regressions.
- [x] Include the existing scale publisher in measured VR graph and its RViz marker display; verify isolated current-model scene and collision assets.
- [x] Sync only reviewed files to runtime and deployment, preserving unrelated changes; record validation and live-verification limit.

## Verification

- Before correction, the new coordinate regressions reproduced six failures: measured 270° became approximately 254.5° at VR output; the startup seed used a different scale from feedback.
- ROS 2 Jazzy isolated regression run: **145 passed**. Covers equipment coordinates, output leases, measured startup, 45° mounts, lifecycle, pose sync, broker sync, telemetry processes, gripper travel and release policy.
- Existing Placo IK tests using the current 45° model: **5 passed**.
- `rebot_vr_mock` colcon build completed successfully.
- Isolated ROS graph (network disabled, no hardware devices, domain 184): 6 UTM collision objects, 2 scale collision objects, 4 gripper attachments, both mounts pitched −45°, a 1 rad gripper seed represented as 0.01 m, HOLD after the normal reset, zero `/lerobot/targets` publishers.
- The first scene harness incorrectly expected HOLD without the startup reset; the harness was corrected to follow the existing lifecycle. Existing compiled plugin build/install directories were mounted read-only so the isolated graph used the normal Pinocchio plugin as well.
- Read-only independent review found no concrete regressions in the bounded source changes.
- Two stale test expectations about virtual arm-limit projection were aligned with the existing production behavior; no arm-limit policy changed. The deployment repository's more complete measured-start test was retained.
- No motor commands, Quest session start, or running-process restart. Live tracking latency remains unverified. The shared scale placement remains marked provisional.

Local evidence: `work/vr-env-20261117/{tests.log,build.log,scene-result.json,scene.log,scoped.patch}`.

Scoped runtime/deployment synchronization is verified in `sync-manifest.json`; original files and per-workspace patches are saved next to it. Existing unrelated edits were not staged, reverted or committed.
