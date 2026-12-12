# AX4LAB bilingual BT and measured teaching

**Goal:** AX4LAB-styled bilingual web BT editor; RViz current-pose save and timed trajectory recording including grippers; recorded playback node.
**Architecture:** Extend existing read-only teaching observer and existing BT/MTC route, never a new motor owner. Work in existing isolated feature worktree; explicitly deploy verified files to live/distribution.
**Tech stack:** React/Vite, Qt/RViz, ROS 2 Jazzy, BehaviorTree.ROS2, MoveIt MTC, existing SQLite warehouse.

## Scope and decisions
User explicitly requested implementation without further questions. Header contains AX4LAB identity only, square KO/EN selection; remove explanatory/onboarding prose but retain essential state/error/control labels. Reuse AX4LAB source visual tokens. Persist locale; do not translate user data.
Save current measured pose already includes both arms/grippers. Preserve that and ensure BT MoveTo includes saved gripper values for selected sides. Add observer-only recording; no torque/teaching/motion changes on record. Playback uses existing execution/cancellation route with planned approach to first recorded state; no start jump.
No motor action, torque/reset, physical restart, CAN/gains changes for verification. Use isolated simulated ROS and Qt tests. No AGENTS edits or blanket commits.

## Recording contract
Directory: /workspace/.runtime/teaching-trajectories (parameter teaching_trajectory_directory). Atomic JSON file <id>.json. id is ASCII UUID/slug; name user text; schema_version=1; arm=left/right/both; robot=model name; model_sha256=SHA256(stable_URDF + NUL + SRDF); source=/hardware/joint_states; units=ros_joint; joint_names selected six arm joints plus both gripper variables per side; joint_units contains rad for revolute joints and m for prismatic fingers; points=[{time_from_start_s:number,positions:number[]}]; first time zero, strict increasing, finite values, signed values preserved, no silent clipping. Include created_at ISO timestamp. IDs cannot be paths.
stable_URDF preserves the original XML except the text value of ros2_control/joint/state_interface/param[name=initial_value]. These measured startup seeds change on restart; geometry, joints, limits and raw SRDF remain fingerprinted. The Qt recorder and OpenSSL reader use byte-identical normalization.
Record at max 50 Hz from fresh measured feedback. Stop finalizes, cancel/fault/stale invalidates incomplete recording and reports status; no partial recording in replay list. Single active recording, unique names, explicit stop/save, no implicit motion.
Bound each take to one hour, 180001 points and 64 MiB. Reaching the duration/sample limit finalizes a valid take and reports the limit; feedback failure discards it. Capture preserves signed measured values even when current physical command bounds cannot replay them; playback reports this before movement, never clips.
Service /teaching/trajectory (rcl_interfaces/SetParameters) takes action=start/stop/cancel plus name and arm on start; one result. Status /teaching/trajectory/status (std_msgs/String JSON) with recording bool, id, name, arm, samples, duration_s, message. Read-only service /teaching/trajectory/status (std_srvs/Trigger) same JSON if useful. File validation shared in concept between recorder and playback.
BT ReplayTrajectory params exactly {trajectory:string,speed:number} where trajectory=id, speed 0.1..1.0 (1=recorded timing, lower=slower); imported XML ReplayTrajectory attributes same. Existing MoveTo schema unchanged but replay selected grippers when present in stored full state.
Runtime /bt_console/list_trajectories Trigger message {trajectories:[{id,name,arm,duration_s,samples}],message}; web GET /api/trajectories same plus available. Simulation list empty; runtime simulation marks no physical motion. Replay actual uses matching model and current scene validation and configured joint limits. Timing may be slowed for model limits, never sped above recorded speed. Reject malformed/unsafe content before dispatch. Preserve cancellation UNKNOWN behavior.

## GUI connector and timed execution
RViz and the web are clients of the same standalone capture services. API v1 exposes connector identity/capabilities, stored poses, recordings, capture status and explicit capture mutations. A standard-library Python client and CLI use the same API. The ROS adapter attaches to an existing environment; `--external-planning --ros-domain N` avoids depending on a specific managed container. No simulator integration is claimed without an adapter.
Native MoveIt splits recorded trajectories into arm and finger controllers. Additional SRDF groups left_teaching/right_teaching/both_teaching describe these combined variables without changing geometry or limits. A bounded, exact-path preparation service admits only the expected controller cohort; all participants must be ready before replay. On the default virtual-JTC sampler path, arm goals share a future start and finger samples use the controller's desired.time_from_start feedback. Existing explicit local-buffer mode instead uses the owner's arm elapsed time. Preserve the default execution mode. Existing manual goals, torque handling and hardware owner stay intact. Test this path without motor devices.

## Tasks
- [x] Frontend: AX4LAB tokens, locale context/dictionaries and square toggle, concise copy, ReplayTrajectory palette/selector, UI tests/build.
- [x] Teaching: current pose button, recorder/store/status/buttons, signed gripper samples, ROS/Qt tests/build.
- [x] BT runtime: recorded file validation/list/replay and selected saved grippers, existing native action, synthetic tests.
- [x] Integration: Python model/XML/API/ROS polling, launcher paths, documentation, image/UI/ROS verification and deploy.

## Review focus
- Missing/stale or partial gripper feedback must not turn into zero/default data.
- Recording must never command the robot or change teaching lifecycle.
- Playback cancellation or uncertain native outcomes must not permit overlapping actions.
- Locale change must preserve user edits, IDs, node order and task revisions.
- First recorded point, model fingerprint and time/limits checked before any replay dispatch.


## Delivery evidence
Live runtime and distribution sources synchronized by selected-file SHA256 manifest; existing concurrent gripper seed correction preserved. Live RViz package and web assets built. Console image built and simulation service updated. Actual HTTP success/cancel and desktop/mobile language/capability checks passed. Full BT→MTC→native MoveGroup→real virtual JTC→physical proxy→synthetic owner test passed; actual motors were not started. See task-console.md for test scope and observed test-process shutdown limitation.
