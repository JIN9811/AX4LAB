# UTM placement and legacy task compatibility — 2026-12-09

## Current UTM placement (2026-12-29)

Direct table and scale transfers retain the −25 mm world X offset on both
arms. Only transfers with an X or Y table regrasp use −8 mm. The planner
selects the offset from the saved regrasp axis and applies it once to the
specimen center. Pickup coordinates and the platen model stay unchanged.

| Path | Left placement (mm) | Right placement (mm) |
| --- | --- | --- |
| Direct table or scale → UTM | (−310, 20, 85) | (−310, 0, 85) |
| Scale → X/Y table regrasp → UTM | (−293, 20, 85) | (−293, 0, 85) |

## Original UTM placement (2026-12-09)

Operator requested a 25 mm shift away from the table. In the current world frame
this is X −25 mm. `tools/utm_placement.py` now supplies the common placement point
to table→UTM and scale→UTM geometry for either arm. The platen model itself stays
at its measured location. Existing lateral calibration, vertical/support height,
release gap, authored retreat and motion scaling remain unchanged.

For the current platen center (−0.285, 0.010, 0.085) m, placement support points are:

| Arm | X (m) | Y (m) | Z (m) |
| --- | --- | --- | --- |
| Right | −0.310 | 0.000 | 0.085 |
| Left | −0.310 | 0.020 | 0.085 |

Both the specimen-face route and printer/scale route derive carry, hover, release
and placed-object positions from that same point. All saved task JSON, revisions,
velocities and accelerations are byte-for-value unchanged through the API.

## Native MTC → stored-pose crash

User run `3d9302196ade474c910537bdd50c15f7` (`Teaching_Replay` r24) lost its
BT process while planning the first stored both-arm pose, after a completed
printer→scale→UTM run. The native process exited with SIGSEGV (139). Hardware
status remained enabled, idle, fault-free and fresh.

The failure was reproduced without dispatching any hardware trajectory:
1. Plan the existing printer camera MTC graph.
2. Dispose its native preview as the normal completion path does.
3. Plan the legacy stored pose `1`.

The fault stack is `ompl::msg::log → GoalLazySamples::startSampling →
ConstrainedGoalSampler → PlanningPipeline`. The last normal log line was
CheckStartStateCollision, but this was not a newly rejected collision.
The native MTC graph created a second temporary OMPL interface. Its global log
handler was freed with the preview, leaving the preloaded legacy planner with a
dangling logging target.

`mtc_task.cpp` now uses `PlanningContext::pipeline`, the already-loaded solver
used by stored-pose moves. The preview retains the complete PlanningContext.
Cleanup still releases preview geometry and introspection, while the solver/model
remain owned by the session. No stored pose, task algorithm, collision policy,
planning timeout or speed setting was changed.

## Verification and deployment

- The real-model plan-only reproduction crashed before the fix and passed after
  it: native camera graph cleanup followed by `1 → 3 → HOME → 2 → HOME` twice.
  Its diagnostic binary has no dispatch implementation.
- Added isolated ROS-domain regression in `mtc_task_leaf_smoke.py`: native OMPL
  graph completion followed by a legacy leaf; assert successful planning and
  exactly one loaded OMPL interface. Red before, green after.
- Full isolated native MTC task suite passed (40.31 s); planning context feedback
  lifecycle test passed (0.22 s).
- UTM coordinate-focused Python suite: 86 passed, 5 deselected. Initial broad
  run exposed unrelated old printer mocks; excluded cases concern removed
  `measure_pickup_bed` / obsolete preview and `pick_scene` mock interfaces.
- Native build identity: `155330e862b70e890e7724dbf0fc4b6e0fbb21f9f5b89c94287baff5f51292b0`.
- Updated runtime source and deployment mirror, native binaries and persistent
  `rebot-tasks:jazzy` image. Restarted only the task console and its idle search
  worker, with owned-child cleanup acknowledged.
- Archived the UNKNOWN run through the existing API only after the replacement
  native runtime confirmed idle. It is FAILED with unknown outcome preserved;
  it was not rerun or relabeled successful.
- Backend connected/ready/native_plan_ready/plan_ready all true, busy false,
  active_run null. Motor-owner, MoveGroup and RViz process identities unchanged.
- No hardware motion, torque or reset command was sent during this repair.

Evidence: `.runtime/task-console/teaching-crash-20261209/` contains before/after
backtraces, regression logs, deployment log, recovered run and final status.
Placement test evidence is in `.runtime/utm-placement-20261209/`.
