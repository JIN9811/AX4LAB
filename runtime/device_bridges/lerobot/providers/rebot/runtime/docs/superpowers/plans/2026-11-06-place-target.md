# RViz sphere placement target implementation plan

> For agentic workers: use superpowers:executing-plans for this bounded extension.

**Goal:** Add a draggable sphere with Set Z = 0 and collision-checked placement of the currently held specimen, leveled to the support plane.
**Architecture:** Reuse the existing interactive marker server, measured/retained start state, MoveIt planner and sole motor owner. Pure geometry computes target TCP from the stored TCP-to-box attachment. No perception rerun or new control source.
**Tech Stack:** Python, NumPy, ROS 2 Jazzy InteractiveMarkers, MoveIt.
**Spec:** User-approved conversation: XYZ means bottom-face center/support height; sphere marker like search region; Set Z = 0; place current held specimen flat, retreat and home. Existing Stop/fault and home recovery policy retained.

## Constraints and design decisions
- No motor gain, torque, IK or scale-placement changes. No real trajectory during development.
- Sphere starts at table center (0.45, 0, 0) m, persists locally, XYZ world translations only, no text label.
- Set Z = 0 and dragging do not execute. Plan placement and Place held specimen are separate explicit menu entries.
- Use the captured box orientation to identify the originally supported face; preserve its heading first, try quarter-turn headings for reachability. Do not infer a named black face.
- Reuse the actual MoveIt attachment after worker restart. Require exactly one held specimen attached to the selected TCP, fresh feedback and reference geometry.
- Release 4 mm above support, as existing placement. Validate measured box corners, tilt and endpoint before opening. Check opening geometry and retreat before releasing.
- Failure returns home only under existing healthy/idle/collision checks. Stop and motor faults never force motion.
- Mirror scoped changes DEV -> LIVE -> distribution with file modes preserved; restart only idle search worker. No unsolicited physical execution.

## Review focus
- Marker changes while busy must not mutate an in-flight target or send commands.
- Missing/wrong-arm attachment must not open gripper or move.
- Non-centered or rotated attachment must preserve the TCP/object transform.
- Placement must check attached-object descent and released/open-gripper retreat.
- Worker restart must preserve held-object scene and cloud; failures after release must not reattach or release again.

## Task 1: geometry and marker
Files: new point_place.py (pure geometry), place_target.py (UI), focused tests.
- [x] Red: rotated offset grasp, face leveling, Z=0, invalid target, sphere edit/reset without motion.
- [x] Green: minimal geometry and existing-server marker integration.
- [x] Verify targeted tests.

## Task 2: held placement workflow and deployment
Files: new held_place.py, narrow grasp_search.py integration, docs/commands-cheatsheet.md and held-placement.md.
- [x] Plan carry/descent/open/retreat from current attachment, measured endpoint gate, release and home recovery.
- [x] Verify tests and read-only MoveIt planning; never call physical execute for verification.
- [x] Document, mirror, reload idle worker, verify sphere and menus via ROS state.
