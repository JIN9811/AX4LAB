# Teaching drift correction implementation plan

Goal: retain the load support already established in HOLD, and stop accepting slow drift as a new teaching target. User authorized implementation after the observed right J2 motion / left-arm sag.

Scope: `teaching.py`, teaching tests, status presentation and `docs/direct-teaching.md`; keep gravity model, ordinary planning gains, CAN lifecycle, IK and gripper behavior unchanged. LIVE and DIST must match for changed files. No automatic physical teaching or motion test.

- [x] Reproduce slow drift and lost starting support with tests before changing the controller.
- [x] Adapt Seeed pinned commit 6415d431 example 10: Kp 8, Kd 1, TCP release 0.04m/s or 0.08rad/s; relock below 0.02m/s and 0.04rad/s for 0.15s; velocity filter time constant 0.03s; sample gap 0.1s; Ki 1, integral limit 0.3Nm. Compute TCP speed from actual sample time and existing measured FK, independently per arm. Preserve the starting position-support bias instead of erasing it; keep it in the equivalent MIT target offset so failure/exit paths retain the actual transmitted support without changing feedforward bookkeeping.
- [x] Exercise slow drift, deliberate hand movement, relock, bounded integration, invalid/gapped measurements, support continuity and partial CAN failure. Run adjacent fake-CAN lifecycle regressions in an isolated ROS domain. Review implementation independently before deployment.
- [x] Update LIVE/DIST docs with reference and adaptations. Reconnect only the motor owner with retained HOLD; keep RViz/MoveIt running. Verify HOLD, no fault, same supporting targets and ordinary gains; leave physical teaching start to the user.

Limits: velocity alone cannot prove external human force. This change is not an identified mass/COM calibration, and no unknown payload mass or blanket gravity multiplier is added. Physical hand-guiding and stability over the workspace require the user's hands-on check.


Ruling: in the nominal low-gain LOCKED design, injected residual changes of±0.2Nm already caused false FOLLOW. Keep original HOLD gains in LOCKED; ease to8/1 only inFOLLOW, restore normal gains after quiet. Preserve last submitted position support at both transitions. Cost: initial push is stiffer than the free-gravity example. Runtime keeps the robot in HOLD until deployment is verified; the user will verify hand-guiding ergonomics.

Evidence: `work/teaching-lock-20261113/red.log` (seven original failures), `load-change-red.log` (four false releases with simple official low-gain lock), focused tests twelve passed, adjacent teaching lifecycle thirty-eight passed. No physical motion experiment yet.

Review: continuous FOLLOW can sustain residual-load motion after release. This is not hand-release sensing. The supported interaction is stop and support until normal HOLD gains are fully restored, then release; pending user preference, this is the proposed default. An explicit End teaching is also available. Four new-pose/changed-load regressions pass for this interaction. No automatic physical teaching test.

Readiness: `lock_ready` becomes true only in ACTIVE after restored gains; RViz shows LOCKING before this and LOCKED afterwards. UI refresh requires one RViz-only restart; MoveIt and the container stay alive. This is the single necessary change to the original no-RViz-restart deployment plan.

Deployment completed: owner 569574 → 632516, both healthy HOLD, max measured delta 0.00733°. RViz only 513210 → 634067; MoveIt PID513201 retained. Python 187 passed, Qt/ROS checks7 passed. Physical teaching was not started. Hardware ergonomics and loaded-pose behavior remain unverified.
