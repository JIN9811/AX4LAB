# CPU / GPU planning comparison implementation plan

> Execute inline with executing-plans; independent review before applying a new backend.

**Goal:** Compare the optimized CPU pipeline with real GPU trajectory optimization on this robot's saved requests, then expose an optional compatible backend if it passes.
**Spec:** User requests CPU parallel optimization followed by GPU and a same-condition comparison. Preserve existing task-system-contract.md behavior, candidates, budgets, stages, speed/scaling and hardware state.
**Architecture:** NVIDIA cuMotion 2.0.0 CUDA 13.0 aarch64 in an isolated install on GB10. A MoveIt adapter consumes the same robot/state/world/ACM and joint goals. GPU sphere geometry is a proposal representation only; original MoveIt/FCL collision geometry and sample resolution remain authoritative. Unsupported requests or invalid proposals retain the existing OMPL route. Never silently turn on an unbenchmarked backend.
**Tech stack:** ROS 2 Jazzy, MoveIt 2, MTC, cuMotion 2.0, CUDA 13.0.

- [x] Install official versioned library separately; run GPU optimizer smoke test.
- [ ] Capture actual saved MTC planning requests with their per-stage scene.
- [ ] Build isolated MoveIt/cuMotion adapter and check FK, scene/attachment/ACM conversion, finite bounds, unsupported constraints and failure semantics.
- [ ] Compare cold construction and warm planning times, endpoint success and original FCL acceptance against CPU on identical requests. Report fixture scope, not whole-cycle speed from a component benchmark.
- [ ] Integrate supported optional backend through existing planner configuration; preserve default CPU, saved tasks and all physical execution controls. Review and mirror only changed source.

## Review focus

Inactive arm/gripper positions, attachment transforms and touch links, nontrivial ACM, changed scene cache invalidation, rejected/canceled GPU paths never becoming successful execution, existing time parameterization retained.

No hardware command, motor service restart or automatic task execution is part of this work.

## 2026-12-09 experiment outcome

The conditional production integration gate did not pass. Official GPU example planning succeeded, but the actual robot conversion produced zero valid paths for four saved left-arm endpoint pairs repeated three times. CPU returned 12/12 on those requests. This was a single captured scene, not a full task or per-stage ACM/attachment replay.

Completed: versioned isolated SDK installation; full link FK comparison (max matrix element error <4.17e-15); conversion experiment including fixed opposite arm, attachment transforms, touch links and ACM; FCL acceptance hook at original resolution; CPU vs GPU endpoint experiment; repeat in a ROS-free Python process and with NVIDIA Jetson validation batching parameters.

The actual-model GPU path encountered shared-memory resource errors when all geometry was represented as spheres. Static-world SDF conversion removed those large obstacle arrays, but the 3,760-sphere robot still produced a CUDA invalid-argument error in the path-validation kernel. Conservative sphere geometry also rejected HOME for left_link4 / left_link2 where original FCL accepted the requests. Both failures persisted in standalone Python; production collision acceptance was not relaxed.

Remaining: dedicated robot sphere model preserving narrow self clearances, SDK/model-size compatibility on GB10, successful original-FCL path validation, and full per-stage task comparison. Do not enable an optional runtime GPU backend until these succeed. No GPU runtime switch was installed; the improved CPU path remains active.

Evidence: workspace work/motion-gpu/comparison-summary.json, comparison.json, isolated-results.json, isolated-thor-results.json, bridge/bench.cpp and isolated_bench.py. Consolidated report: docs/planning-performance-2026-12-09.md.
