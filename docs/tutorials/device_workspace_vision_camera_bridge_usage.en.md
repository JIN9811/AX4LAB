<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [user, operator, researcher]
scope: [gui_tutorial, operator_workflow]
summary: Configure the UTM camera, distinguish direct and ROS frames, check pose diagnostics and verify pickup, placement and clearance in Live.
source_of_truth:
  - runtime/web/templates/vision_utm_device_bridge.html
  - runtime/web/static/vision_utm_device_bridge.js
  - runtime/app/main.py
  - runtime/app/routes/utm_camera.py
  - runtime/device_bridges/camera_vision/utm_runtime_bridge.py
  - runtime/app/workcell_camera.py
  - runtime/app/vision_review_recovery.py
  - runtime/web/static/live_cards.js
  - runtime/web/static/planning.js
last_verified: 2026-12-22
verified_against: d6df050
related_docs:
  - system/runtime/gui/visual_structure.md
  - system/runtime/test_mode.md
supersedes: []
-->

# Vision Tutorial — Camera Setup and Evidence Checks

[Korean](device_workspace_vision_camera_bridge_usage.ko.md) · [Tutorial index](first_autonomous_run.md)

## Goal and preparation

Open **Main → Device Workspaces → Vision** (`/device-bridge/vision-utm`). Your goal is to trace a camera profile to a fresh frame, then find the decision for one specimen in Live. Use an authorized UTM/ROS installation. Coordinate with the camera owner before previewing, starting ROS or changing a profile. A running service may supply a frame when you open the page.

The 22 December 2026 screenshots show the controls with no hardware capture or ROS action requested for documentation. For a disconnected exercise, follow [Virtual Lab](first_autonomous_run.en.md) and inspect the simulated verification in Step 6. Keep the acquisition check pending until you have a real frame.

## Step 1 — Read the current camera configuration

1. Select **Runtime Bridge → Load Config**.
2. Read **Camera Profile**, device path, dimensions, camera FPS, pixel format and the runtime status. Check the result before interpreting an empty field.
3. Identify which view you need. The UTM camera looks at the test station. The printer camera monitors a printer. Active Cam or the camera in a saved RS pickup task observes the pickup. LeRobot top and wrist settings have their own owner.

![Vision Workspace, Runtime Bridge and Camera Profile](../gui/assets/screenshots/2026-12-22/device-bridge-vision-utm.png)

Record the expected device and topic for the UTM view. A previous image can stay visible after a source change. For a pickup issue, check the [printer's station and ActiveCam mapping](device_workspace_3dp_usage.en.md) before editing the UTM camera.

## Step 2 — Select and save the actual device

1. When a change is required, choose **Detect Devices**. Discovery lists V4L2 candidates without opening a stream.
2. Choose an entry under **Detected Cameras** and verify **Device path** on this host. Compare supported formats and the intended physical view. A recommended entry still needs identification.
3. Set **Width**, **Height**, **Camera FPS** and **Pixel format** to a supported combination. Review **Brightness** and **Gain** against the conditions used for inspection.
4. Click **Apply Camera**, then **Load Config**. Check that the intended values persist. The default local record is `memory/device_bridge/utm_camera_config.json`.

**Apply Camera** saves settings for the next UTM runtime launch. The running publisher may still be using its original settings. Confirm the active image dimensions and source after an authorized launch. Keep device paths and serials specific to the installation. See the [UTM Vision Bridge](../../system/device_bridges/utm_vision_bridge.md).

## Step 3 — Start or check the UTM ROS runtime

1. Check the current owner and experiment. Use **ROS Loading** only when startup is required and the camera is available. Leave an active run's resources under its control.
2. Choose **Pre Start Check** when a frame request is authorized. In **Bridge Result**, compare `config`, `devices`, `runtime_probe`, `graph` and `frame`. Read the failure code for each missing input.
3. Inspect **Live Frame Evidence**, topic, timestamp and image dimensions. Check the source against the physical view.

![Camera Profile, Live Frame Evidence and ROS graph before a frame request](assets/screenshots/2026-12-22/vision-frame.png)

| Precheck state | What the frame establishes |
|---|---|
| Runtime running | The check requests a runtime frame. Verify the expected topic, fresh timestamp and graph. |
| Runtime stopped with a valid status | The check can request a **direct camera frame**. This tests access to the device. Check ROS delivery separately after startup. |
| Status unavailable or probe failed | Read the failure details. A graph picture, process label or older frame cannot confirm the current source. |

**ROS Unloading** and **Release Camera Ports** can stop the camera service or clean up subscribers. Use them only during coordinated maintenance. For a reviewed Live workcell, inspect any permission for a UTM camera restart before each specimen. It applies to the reviewed camera target and run. Check for a fresh request if the target changes or a run is restored.

## Step 4 — Check the preview without confusing rates

1. In **Live Frame Evidence**, set **Preview FPS** (1–60, initially 30).
2. Click **Play Live**. Compare the displayed source and advancing frame times with the expected stream. Check whether the platen and the inspection area are visible.
3. Click **Stop Live** when finished. This closes the preview. ROS lifecycle has its own controls.

**Camera FPS** belongs to the saved acquisition profile. **Preview FPS** requests an MJPEG delivery rate for the browser. A higher preview value cannot recover frames the source never produced. If the stream is slow, compare USB/device acquisition, ROS publication and browser delivery in that order. See the [UTM ROS bridge](../../system/hardware/utm_ros_vision_runtime_bridge.md).

## Step 5 — Use pose diagnostics for their stated purpose

Select **Specimen Pose Test → Load Pose Status**. Read the tracker state and camera lease owner before any snapshot.

![Specimen Pose Test status and input form before running a test](assets/screenshots/2026-12-22/vision-pose.png)

| Control | Actual source and use |
|---|---|
| **Virtual Pose Test** | Test-mode request for the pose interface. Use it to inspect input and result structure without a camera. |
| **Live D455F Snapshot** | Hardware request using the current color, aligned-depth and camera-info topics. Verify all three point at the intended D455F. |
| **D405 Smoke Snapshot** | Hardware diagnostic with camera ID `d405_smoke` and D405 topics. Confirm availability separately. |

Check **Snapshot Payload** for specimen ID, camera ID, output directory, timeout, confidence threshold and minimum contour size. Compare **Pose Summary** with **Pose API Result**. Record mode, source, confidence, depth in mm and any raw JSON or debug image path. A diagnostic result applies to that source and specimen only. The D555 alignment tools for a workcell and the saved RS task's observation are separate checks.

**Release VLA Camera** changes camera ownership. Coordinate with the active inference or robot session and verify the resulting lease. A missing pose alone is insufficient reason to release a busy camera.

## Step 6 — Inspect the run's actual verification

Open **Live → VIS → Report** for the intended run. Match run ID, cycle, specimen, station, camera key and time before reading a verdict.

![VIS observation and verification cards in Live](../gui/assets/screenshots/2026-12-22/live-vision.png)

| Observation | Evidence to follow |
|---|---|
| **Active Cam** | Inspect the pickup view. With a reviewed RS task, the saved task owns its observation. In MAN, **Task camera → Requested** or **Step executed** describes the observation step. Check the transfer result separately. |
| **Verification 1 — UTM placement** | Match placement to the same specimen and transfer. A new preview can show `pending` until the decision is `confirmed`. |
| **Verification 2 — UTM clear** | Match removal and the post-removal view. Only `clear` supports clearance. Resolve `occupied`, `unknown` or a pending result before another placement. |

1. For an **existing specimen**, first verify the empty-bed positioning job finished on the selected printer. Confirm placement and hands clear only at the corresponding prompt after checking the physical state. **Resume** cannot acknowledge placement.
2. Compare raw and annotated images from the **same capture**. Check the region of interest (ROI), target and bounding box against the image. Valid coordinates alone cannot establish correct identification. If the view moved, restore alignment or use a reviewed calibration change.
3. Compare capture time with the image-review decision and any later retry. A preview may arrive first. Trace the actual transfer, compression, removal and disposal in MAN and EQP. A clear platen alone cannot establish disposal.
4. Check whether the slot is simulated. A simulation can show a verdict without a physical photograph. In Replay, use the archived frame and attempt for that point. [Live cards and tool evidence](../gui/gui.md#live-cards-and-tool-evidence) explains how to trace an observation to its request and result.

For a failed `active_cam / image_review`, preserve the original attempt, image and digest. [Vision review recovery](../gui/vision_review_recovery.md) can prepare a narrow same-run retry for an inactive run with verified same-cycle printer completion and the archived `VISION_REVIEW_REQUIRED` result. Changes of scope, safety latches or downstream execution in that cycle block this path. Only after recovery is prepared does **Resume** recheck the interlock and request a fresh capture at Vision. This path does not repeat the print. For other interruptions, inspect [Saved runs](../gui/run_resume.md#saved-runs) and the [Vision Agent](../../system/agents/vision_agent.md).

## Step 7 — Calibrate only when required

1. Prepare the actual checkerboard and measure the square size in metres. Enter **Checkerboard size**, **Square size m** and the intended **Calibration YAML**. The `9x6` placeholder is an example.
2. Check the saved profile and camera availability. Use **Calibrate** only in a maintenance window.
3. Inspect the calibration output, file and camera identity. **Stop Calibrate** closes that session.
4. Recheck the fresh view and ROI before using the new calibration. Keep prior results tied to their original settings.

## Troubleshooting and completion

| Symptom | First check |
|---|---|
| No devices found | USB connection, host permissions and **Detect Devices** result |
| Direct frame available but no ROS view | Runtime status, publisher, graph and selected topic |
| Preview looks unchanged | Source and frame times, then acquisition and delivery rates |
| Busy camera | Lease owner and active session. Coordinate before release |
| Pose test succeeds but VIS waits | Compare diagnostic mode and camera with the required run observation |
| Image appears before a verdict | Check the matching attempt, review status and decision timestamp |
| Placement confirmed but next cycle blocked | Check removal, **Verification 2**, disposal evidence and any safety hold |

Finish by recording the saved profile, active source, frame time, specimen and decision for each required step. Label a disconnected exercise as simulated and keep physical checks open. Continue with the [operator walkthroughs](user_manual.en.md).
