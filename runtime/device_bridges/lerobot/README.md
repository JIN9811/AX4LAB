# LeRobot bridge

This installed bridge packages AX4LAB's existing LeRobot runtime under one
`lerobot@1.0.0` identity. It owns profile and port handling, ActiveCam,
teleoperation, recording, training, policy rollout, managed replay, dataset and
policy operations, visualization, and the existing Isaac sidecars. These are
internal capabilities of one bridge, not separate packages or agent stages.

`register_lerobot_tools` constructs one `LeRobotBridge`, stores it as the
`lerobot.bridge` registry resource, and registers the existing `lerobot.*` tool
IDs. Both Manipulation and Vision declare the same bridge dependency; package
inspection only reads metadata and never creates a bridge or connects a device.

The `/lerobot` workspace and `/api/lerobot/*` routes remain hosted by the
application. Configuration remains in `configs/lerobot.yaml`; mutable device and
session state remains under `memory/`, with datasets, checkpoints, logs, and run
evidence in their existing configured artifact, output, and run roots. Schemas,
workspace assets, managed replay, background training, and Isaac helper scripts
stay at their existing repository paths and are referenced rather than copied.

The twelve numbered LeRobot sections are shared across profiles. B601 dual-arm
and Quest use the workcell scene in **Isaac Link**. Start the workcell service
before linking the viewer. **Use current workcell in Isaac Lab** snapshots both
layout and bed revisions and selects the resulting USD stage for that profile.
**Download scene** saves the world-frame JSON. The stage references the installed
robot and equipment assets. The viewer reads measured joints when available.

The native runner owns teleoperation and recording. Visualization and training
use the common dataset workers. For B601 policy execution use the VLA action in
Tasks / MTC. Test mode uses the virtual rollout bridge. The Quest controller
continues to require its paired input tickets.

Installing this source package does not install or configure robot, camera,
LeRobot CLI, Isaac, or W&B integrations. The requirements file only declares
Python dependencies; live execution still requires the existing configuration,
environment, approval, and safety gates.

## B601 saved Tasks connector

The adapter in `device_bridges/lerobot/task_console.py` reads the existing
Tasks console at `127.0.0.1:8787`. Task documents, revisions, and run history
belong to that console. The AX4LAB API retains the original task and run IDs.

| AX4LAB API under `/api/lerobot/b601` | Operation |
|---|---|
| `GET /connector`, `GET /status` | Connector version, mode, and current run |
| `GET /tasks`, `GET /tasks/{task_id}` | Saved task catalog and revisioned detail |
| `POST /runs` | Start a saved task with `task_id`, `revision`, and explicit `mode` |
| `GET /runs`, `GET /runs/{run_id}` | Run history, progress, and terminal result |
| `POST /runs/{run_id}/cancel` | Request cancellation of the specified run |

Set `archived=true` or `archived=all` to include archived tasks in catalog queries.
An execution request such as `{"task_id":"workflow_demo","revision":1,"mode":"planning"}`
passes through the console's mode, revision, readiness, and active-run checks.
Commands require a local same-origin caller. Reconcile a lost acknowledgement
using the run status before issuing another command.

## D555 workcell alignment

Open **D555 작업셀 정렬** in Module Management or the **정렬** tab in
Virtual Lab. The panel shows current world-space positions, the last
measurement, and each environment's acknowledgement of the saved revision.
It uses the existing Virtual Lab registration and publishes through the
same scene writer. Printer body and bed measurements can succeed separately.

`GET /api/lerobot/b601/workcell-alignment` reads the saved layout, printer-bed
revision, and latest measurement. `POST` accepts a saved `revision`, optional
`bed_revision`, and
`targets` selected from `scale`, `printer_left`, and `printer_right`.
The Virtual Lab job owns the D555 capture and accepted layout updates.
The `/beds` suffix reports each saved bed and its live observation status.
The `/scene` suffix delivers the full world snapshot with optional `revision`
and `bed_revision` pins.

## Default Isaac environment

The mirror receiver and synthetic-stage defaults load
[`omx_table_layout_20260915.usda`](../../sim/robotis_omx/scene/omx_table_layout_20260915.usda).
Explicitly selected scene paths still take precedence. This overlay retains the
original robot transform and joints, aligns the 175 mm tray midpoint with the
robot, and rotates the environment clockwise by 90 degrees. The upper platform
matches the 395 mm lower assembly width; the lower working surface remains at
Z=0 with its underside extended to the robot anchor at Z=-20 mm.
Live Robot Pose uses a separate
[web display manifest](../../sim/robotis_omx/scene/omx_table_layout.web.json)
derived from this scene, including a display-only −30 mm X offset for the platen
objects. It is not an exact calibrated copy of the USD or a robot control target.
The original USD is retained as
the overlay's sublayer, not replaced. These geometry changes do not recalibrate
camera poses or robot control targets.
