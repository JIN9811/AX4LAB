# Planning lifecycle — 2026-12-09

## Applied behavior

The existing start/reuse path now waits for the physical ROS graph, active arm and gripper controllers, scene synchronization, MTC editor/backend, selected inference models, resident native planner, configured connected cameras, RViz, browser bridge, and operator service. Missing components fail startup with a named error instead of printing a false ready message. Camera disabled/auto policy remains respected; retained UTM/scale geometry does not require live serial readings.

A stopped task console is recreated from the current image while preserving its workspace data, saved mode and ROS domain. A running console is validated and reused, never silently replaced. On stop, the existing HOLD confirmation precedes MTC/vision/UI shutdown, shared services owned by this session, then CAN-owner and ROS shutdown. This is not a torque-OFF command. Internal model refresh keeps the editor, browser, operator and shared scene/gateway alive.

Cleanup is bounded and attempts each independent resource after individual failures. Native planner termination is confirmed inside its container. Child identities include PID, process start and command; retry removes only matching recorded children, rather than failing forever on an old error. D555 enable preference survives stop/start. Shared AX4LAB services already running independently are preserved, including concurrent startup ownership cases.

## Evidence

- Final combined suite: **426 passed in 23.95 seconds**, `.runtime/planning-lifecycle-20261209/integrated-tests.log`. Covers lifecycle orchestration, console, gateway, browser, vision readiness/recovery, model/native-planner cleanup and existing camera/control/visual behavior. This is the relevant integration suite, not a claim that the entire repository test suite passed.
- An isolated container with no external network, no hardware devices and read-only workspace exercised the real ROS `ready` helper against mock component nodes/controllers: `success: true`, OMPL present. The container was automatically removed. Evidence: `ros_readiness_smoke.py` and `ros-smoke.log` in the same directory.
- Temporary host process tests verified child reaping, PID ownership and preservation of unrelated processes. Final managed-process inventory is empty; only the pre-existing ollama container is running.
- Fresh independent review found no remaining blocking findings after fixes. The combined run also caught and fixed a /proc exit race between reading stat and cmdline.
- Production modules compile. Actual runtime and distribution files are hash-matched in `deployment.json`.

## Deployment and limits

Actual runtime: `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit`.
Distribution mirror: `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-b601-rs-setup/vr-moveit`.
The existing command entry points load the edited runtime files. No commit/push was performed.

Current `rebot-tasks:jazzy` image is `1fabdea85f2e5edad7b0bd54b1a8736afcea87a74e6e26db4343793d44a39c7b`; the existing stopped console still references `79c6da2576b6c5d2504430eb33bff585dee7a0844b9350ac61e1e5811e2729e3` until the next normal start recreates it. These lifecycle changes run on the host or bind-mounted source; no image rebuild is needed for this change.

No physical planning start, torque/reset request, robot movement, camera capture or live saved-task modification was performed. Full physical startup remains to be observed on the next normal use. The earlier RViz Ogre `ConvertedMeshShape` resource crash was inspected but not reproduced or repaired here; startup now surfaces immediate RViz failure rather than hiding it. Visual configuration, grasp/transfer algorithms, motion/scaling and calibration were not changed.

## Actual startup correction after user retry

The earlier offline contract incorrectly required `rebot_gravity_feedforward` as a ROS node. The physical launch uses `--ipc-address`; that process runs GravityServer without a ROS node. This false requirement stopped startup before scene/editor/search initialization. Removed the phantom ROS requirement while preserving the existing motor-owner `gravity_ready` acknowledgement. A regression now exercises physical IPC-mode readiness.

The new container RViz helper also imported host-only `ROOT.parents[1]` at `/workspace`, raising IndexError before checking/stopping RViz. Changed the ancestor calculation to valid parent traversal and reproduced the exact shallow-container import in a regression. Relevant tests: 17 passed.

Then restored the actual scene/editor/search stack, verified RViz displays both printers, loaded GraspNet and native planner, and observed live D555 plus both D405 streams. Ran the real `rebot-planning start` successfully: both arms enabled in measured-position HOLD, gravity ready, planning armed, and no trajectory sent. Existing RViz window was reused. The current image was applied to the stopped console through normal recreation. This supersedes the earlier no-physical-start limitation for startup only; no robot task or complete stop/start cycle was executed. Evidence: `.runtime/planning-live-fix-20261209/full-start.log`, `final-status.json`, before/after RViz screenshots.

## Complete physical stop/start verification

At the user's request, performed one full `rebot-planning stop` → process inspection → `rebot-planning start` cycle. Stop completed with HOLD and no torque-OFF; all managed processes, both containers, workspace operator/browser units and three HTTP service ports were stopped. D555 preference remained enabled. Startup then completed in about 50 seconds. MTC execution-ready, scene synchronized, GraspNet/native planner ready, all three cameras streaming, and single motor/RViz/planner/model owners were confirmed. Both arms remain torque ON at their retained/current posture; no task trajectory was executed. This supersedes the earlier complete-cycle limitation. Evidence: `.runtime/planning-restart-check-20261209/`.
