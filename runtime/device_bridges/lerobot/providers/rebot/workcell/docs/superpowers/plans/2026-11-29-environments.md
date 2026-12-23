# AX4LAB shared model / environment integration

Scope: all current assets discoverable in one model catalog; reuse AX4LAB's Serial QM100T model/workcell entry points and add a common Virtual Lab page. Saved layout remains the single source for web, environment collision objects in running MoveIt, and Isaac scene. No robot motion, torque change, or motor/planning restart.

1. Catalog: entity links and individual isolation; common AX4LAB page; preserve serial profile and existing UTM instrument page.
2. Scene adapter: immutable visual/collision assets, revisioned world transforms, status acknowledgements. Existing scale and UTM scene owners retain their IDs and live platen handling. Add desk/printer/foam geometry only. Arm/table mounts must match the running robot description; incompatible edits report restart-required instead of silently moving real-robot frames.
3. Isaac: load shared USD, use native robot articulation from existing URDF, reflect layout and measured joint state through read-only scene data. Explicit status distinction between exported, connected, and physics-tested.
4. Start/stop/status commands for scene adapters, repeatable launch configuration, documentation and functional checks (browser navigation, actual MoveIt objects, Isaac load/update).

Validation: bounded geometry/transform tests, existing 15 camera tests, live ROS readback, browser navigation, native Isaac startup. Preserve current and future layout revisions and unrelated dirty files. No source changes to AGENTS.md. No commit/push requested.

Completed: model catalog9, AX4LAB Serial workcell entry now routes to common Virtual Lab; single-iframe navigation (unloads old renderer). Shared saved layout revision19 verified in web, MoveIt six new collision objects + existing CAS/UTM, native Isaac stage16 movable joints. Measured joint topic is currently not publishing fresh samples; readers retain pose and do not command hardware. Isaac was closed after verification to release memory.

Review fixes: separate UTM requested/applied revisions, latch source-fetch failures until recovery, reject unsupported robot/table mounting changes before claiming Isaac sync. Regression tests added (19 total pass). Robot/table mount edits require reloading the planning/native model; equipment placements update live. Existing old URLs remain compatibility access points rather than deleting working instrument controls.
