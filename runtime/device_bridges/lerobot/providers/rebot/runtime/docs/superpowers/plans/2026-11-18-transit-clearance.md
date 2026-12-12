# Transit clearance implementation plan

**Goal:** Apply the user's selected 10 mm extra separation during arm transit, retaining original start and goal configurations.
**Architecture:** Keep OMPL/RRTConnect and its existing validators. Wrap its planning scene with an additional state-feasibility predicate, and check the same rule after time parameterization. The predicate never changes targets or the live scene's collision matrix.
**Tech stack:** MoveIt 2 Jazzy, C++ planner plugin, FCL, Python launch configuration.
**Spec:** User approved intermediate-path clearance with an endpoint transition and selected 10 mm on 2026-11-18.

## Scope and choices

- Clearance applies to world objects, workcell links (table/floor), and the opposite arm, including attached gripper meshes. Existing same-arm collision and home recovery rules remain intact; mechanical gaps within one arm are not expanded.
- The extra margin rises smoothly from zero near the request start and decreases near the goal constraints. Initial transition setting: 0.15 rad in maximum joint displacement for arm joint goals; position and orientation goal components use their own distance scales. This controls proximity to endpoints, not trajectory timing or motor speed.
- At all states, ordinary collision validation remains required. A zero extra margin never authorizes penetration.
- Use the planning-only configuration shared by MoveGroup and the task console. VR, motor control and torque lifecycle are out of scope.
- Work on the explicitly designated live workspace, with pre-change backups and isolated ROS-domain tests. Do not discard other pending edits or create a stale checkout from an older committed model.
- Do not execute a physical trajectory. Activate only planning components while idle; preserve motor owner and HOLD.

## Approaches

Global padding would also invalidate close endpoints. A final rejection-only validator would not help OMPL find a detour. The selected implementation adds clearance during search and verifies the timed result, with smooth endpoint relaxation.

## Tasks

1. [x] Add failing tests for planning-only configuration, endpoint margin, world/other-arm/tool separation, original collision preservation and malformed inputs.
2. [x] Implement a request-scoped clearance policy and a PlannerManager wrapper delegating to OMPL; reuse the policy in final path validation.
3. [x] Propagate the planning parameters to the console, document the exact scope and transition, and sync only changed files to the deployment repository.
4. [x] Build/test in an isolated ROS domain using the captured scene and saved goals, confirm unchanged endpoints and >=10 mm transit clearance, and measure planning cost.
5. [x] Activate the verified planning plugins without motor restart or physical execution; verify active configuration and obtain a read-only live plan.

## Review focus

- New requests must not inherit a previous request's endpoints or predicate.
- Attached soft-gripper geometry must participate in clearance checks.
- Existing actual collision checks, ACM permissions and home escape validation must not weaken.
- Time parameterization must not erase the new clearance; both MoveGroup and MTC must use it.
- Unsupported/malformed goals and disabled margin must not silently remove original collision checks; performance must remain usable.

## Evidence

Work directory: `work/transit-clearance-20261118`. No commit or push requested for this change.

Review correction: goal taper uses exact directional joint tolerance residuals, primitive goal-region surface distances and per-axis orientation excess. This prevents a jump at accepted-goal boundaries. Five regression cases were added; original implementation failed four, corrected implementation passes all. Unsupported goal-region meshes/cones fail explicitly; collision meshes remain supported.

Activation: planning container and task console restarted once; existing motor owner PID 1741714 stayed alive, retained arm targets were byte-for-byte equal as JSON values, torque remained enabled and fault-free. Live MoveGroup and bt_console both reported 0.010 m and the clearance OMPL plugin. Read-only current HOLD → saved pose 1 plan succeeded (563 points, 6.32 s); no execution requested.
