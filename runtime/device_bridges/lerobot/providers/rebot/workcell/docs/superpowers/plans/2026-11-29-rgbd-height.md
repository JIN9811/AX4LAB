# RGB-D height update implementation plan

**Goal:** The existing capture action measures support Z and printer bed Z, persists them, and reflects them in the web/MoveIt/USD scene. Compare fresh SDK RGB-D with projected model geometry.

**Approved scope:** User requested Z update and capture-based twin alignment; retain RGB-D (no ArUco), no physical movement or motor lifecycle changes. Preserve current models and user layout unless measurements support changes.

**Architecture:** Keep table registration and XY/yaw registration. Retain each frame's support plane in world coordinates. Measure printer bed in the fitted model's interior footprint (not old image polygons), aggregate independent frames, and save bed state separately from body-pose acceptance. Save measured support height with the desk parent so children stay seated. All states use the existing checked layout writer/exporters.

**Tech stack:** Python, NumPy/SciPy/OpenCV, existing browser viewer and USD/URDF exporters.

- [x] Capture fresh RGB-D and inspect projected model/point-cloud differences; save immutable before snapshot.
- [x] Add height measurement and state-save regression tests, including occlusion/outliers and stale ETag.
- [x] Implement support-plane Z and automatic bed-plane extraction; retain prior state only when its measurement fails, with explicit diagnostics.
- [x] Wire partial body/bed success and fresh UI measurement report to existing update action.
- [x] Replay stored captures; run camera-only live update; compare RGB overlay and numerical render/export state.
- [x] Verify web/MoveIt/USD reflect the same saved height, document changes and limits, update bundle.

**Review focus:** Bed can move independently of body; a body XY failure must not falsely mark bed as measured. Poor plane/occlusion cannot silently clamp. Parent/child transforms must not double-add support Z. No full robot/MoveIt restart. Repeated measurements describe repeatability, not absolute accuracy.

## Remaining model finding

The automated height/position workflow is verified. Photo overlay still shows a roughly47–49mm bed-front discrepancy in internal Y, independent of Z. No unverified internal mechanics shift was applied. This is explicitly not a full geometric calibration of the printer.
