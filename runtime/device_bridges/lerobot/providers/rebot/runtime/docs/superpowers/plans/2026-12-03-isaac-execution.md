# Isaac Sim execution implementation plan

Goal: Reuse the current AX4LAB/BT/MTC/MoveIt workcell with a physics-driven simulated B601, grippers and RGB-D camera. User approved the proposed integration with “ㄱㄱ”.

Architecture: retain current model, planning configuration and task definitions. Add an isolated Isaac adapter in ROS domain 75. Existing physical domain 73, controllers and task data are untouched. Use standard FollowJointTrajectory actions, simulated state and clock. No teleportation or attach constraints to claim successful grasping.

Scope / decisions: use PhysX explicitly on Isaac 6.2; reuse current immutable scene/bed revisions. Current UI “simulation” is workflow-only and must not be confused with physics execution. Provide a separately identified physics console and lifecycle commands. Retain current runtime branch and dirty files; new integration files provide isolation without copying stale Git HEAD. Do not commit unrelated work.

## Review focus
- A pause, cancellation or simulator loss must never be reported as arrival.
- SI units and exact joint names must match URDF, including both fingers.
- No command, device mount or ROS discovery may reach physical domain 73.
- Scene version and model geometry must agree across planner and physics.
- Contact success must use measured object motion, not desired robot targets.

## Tasks
- [x] 1. Verify native USD articulations, PhysX initialization and current scene load. Record physics configuration and asset assumptions.
- [x] 2. Add validated trajectory sampling/arrival/cancel handling, then ROS FJT actions + measured joint state / simulation clock. Test invalid goals, interpolation, cancellation, limits, missing feedback.
- [x] 3. Add isolated MoveIt launch using same URDF/SRDF and collision scene. Verify Plan/Execute against measured Isaac motion for both arms/grippers.
- [x] 4. Add RGB-D output and dynamic test specimen; verify contact grasp/lift/release. Save reproducible evidence and distinguish any unvalidated behavior.
- [x] 5. Reuse AX4LAB task console/API on isolated endpoint, with explicit Isaac identity and lifecycle start/stop/status. Validate a native MTC sequence end to end; document unsupported sensor-specific tasks honestly.
- [x] 6. Focused regression, final code review and runtime/deployment sync of this integration only. Leave runnable start/stop commands.

Feature → skill mapping: articulation → usd-articulation; physics → physics-simulation; ROS → isaac-sim-ros2-bridge; sensors → isaac-sim-sensor; live iteration → isaac-sim-remote; QA → isaac-sim-validator. Execution uses writing-plans, executing-plans and test-driven-development. Evidence/ledger: work/isaac-execution-20261203/WORKLOG.md.
