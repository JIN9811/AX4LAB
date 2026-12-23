# Printer single-capture implementation plan

> Execution: inline, using superpowers:executing-plans and test-driven-development.

**Goal:** Use one normal D405 pickup frame for bed height and specimen inference.

**Architecture:** Reuse the existing bed plane fitter on the saved pickup frame, apply the existing bed scene update, and pass that exact frame into the existing inference/route code. Standalone repeated calibration remains separate.

**Tech stack:** Python, NumPy, existing AX4LAB plane fitter and ROS/MoveIt worker.

**Spec:** User-approved proposal in this chat; preserve the task-system-contract.md execution semantics outside the explicitly requested capture change.

## Constraints and review focus

- Both arms and GraspNet/YOLO+FoundationPose share the same frame.
- Original acquisition timestamps, camera transforms and joint feedback remain intact.
- A physical pickup updates bed collision geometry before inference; plan-only retains its existing scene agreement requirement.
- Standalone calibration still requires three distinct synchronized captures and repeatability.
- No changes to saved tasks, motion routes, speed, gripper, recovery or motor state.

## Task 1 — Shared acquisition

- [x] Add failing single-frame bed estimator tests and both-arm/backend orchestration tests.
- [x] Extract shared saved-frame validation/fitting; add `measure_pickup_bed(layout, printer, side, capture, *, now=None, expected_camera=None)` without repeated-frame gating.
- [x] Extract `apply_observed_bed(node, reading, *, root=ROOT)` for the existing writer; retain `refresh_observed_bed` for standalone calibration.
- [x] Capture once at the existing observation point and require `(folder, metadata)` in `specimen_route`; reuse it after scene update.
- [x] Run focused fitter and ROS orchestration regression tests; replay saved RGB-D captures without hardware.
- [x] Review only this change and synchronize the touched runtime files to the deployment mirror. Do not commit unrelated workspace changes.

## Evidence

RED: three fitter cases and eight orchestration cases failed on missing new interfaces.
GREEN: 64 ROS tests; 61 host tests, one ROS-only skip. Saved 17:08 specimen image
replays to 3,830 selected depth points. See `docs/printer-capture-failures-20261208.md`.
Robot processes are stopped at inspection; no device session restart is needed
for next-launch application. Independent focused review found no correctness or
regression findings. Eight changed files were synchronized and byte-compared
with the deployment mirror; unrelated workspace changes were preserved.
