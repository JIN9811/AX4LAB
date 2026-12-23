# RViz UTM live gap implementation plan

> Execute inline with superpowers:executing-plans; review the scoped changes once at the end.

**Goal:** On startup use the connected QM100T platen gap; offer Reconnect and Input range (actual gap in mm) on the UTM; retain the last position when disconnected.

**Architecture:** Read the existing AX4LAB serial owner over loopback, without opening a second serial port. Poll outside the ROS executor, transform DISP2 using the existing reference, and update visual and collision meshes only after MoveIt accepts the scene. A fixed interactive mesh provides the two menu entries and a nonblocking numeric dialog.

**Tech stack:** ROS 2 Jazzy, Python, InteractiveMarkerServer, Qt5 dialog, existing AX4LAB HTTP API.

**Spec:** User request and confirmation: Input range means current physical platen gap in mm.

## Constraints and review focus

- No robot, torque, UTM actuator or zeroing commands; retain all existing placement and ACM rules.
- Disconnected, stale, malformed and out-of-range samples hold the last valid gap.
- Calibration is profile-specific and persists; offline input stays manual until Reconnect.
- HTTP and dialogs must not block ROS or accept non-QM profiles; startup never forcibly disconnects a session.
- Scene rejection must not display an unaccepted gap; stale responses and restart must preserve state.

## Tasks

- [x] Test and implement `utm_live.py`: serial selection/reconnect, gap validation, manual reference, persistence. Run `tests/test_utm_live.py` red then green.
- [x] Integrate into `utm_node.py`, add `utm_input.py` and Qt asset, switch UTM RViz displays to interactive markers. Extend ACK/menu tests and test a separate ROS domain with simulated serial states.
- [x] Update `docs/utm-scene.md`, mirror only scoped files to the distribution repo, build the runtime package, refresh only UTM/RViz, and compare real serial gap with accepted scene geometry.

## Execution notes

Changes apply in place because the live workspace contains extensive earlier uncommitted work; back up only affected files. No commit/push is requested. Tests use isolated ROS and never mock data into the physical planning domain.

## Verification result

- 30 ROS/UTM tests passed with system Python and ROS Jazzy; 16 existing web-adapter tests passed on the host.
- Isolated ROS domain179 exercised the actual menu feedback transport, live startup, numeric input, subsequent displacement, disconnect hold, offline manual hold, reconnect, matching mesh geometry, and persistence. Passed.
- Qt dialog compiled and an offscreen acceptance returned123.45mm.
- Fresh scoped review found missing Interact tools in mock/physical-output; regression test failed before the fix and passed after adding the tools.
- Runtime package built successfully. Refreshed UTM node and RViz once; motor owner PID204839 remained unchanged.
- Real AX4LAB DISP2=560.26mm produced gap147.54mm. Readback of MoveIt crosshead mesh matched with zero Z error; both menu entries were published and RViz subscribed.
- Mirrored scoped files to the distribution repository. No commit/push requested.
