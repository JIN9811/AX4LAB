# Contact motion in the task editor

Add **MoveUntilContact** to seek, report the contact depth and retract. Use
**ForceControlledMove** to seek, sweep with normal-force feedback, lift and
return. Either node can run alone. Choose world, tool, or a registered printer
bed. The printer frame uses millimetres from the front left of the bed. A
direction of −90° points toward the door.

## Reusable gripper body sweep

The installed **Taught pull · Right · 5 mm** and **Taught pull · Left · 5 mm**
tasks use the existing **ForceControlledMove** node. Choose **Fixed displacement**
with the gripper body edge to press from the calibrated reference height,
hold that Z command through the pull and lift outside the plate. Opening 0
keeps the current jaw position. The saved 5 mm is a command displacement.
Force tracking is inactive in this mode and the force limit still applies.
Each arm retains its own reference, roll and yaw.

* Use **CallTask** in a **Sequence** for standalone operation. The installed
  **Purge sweep · Right → Left · 5 mm** calls the two saved tasks in order.
  Each arm returns home. The sequence has no print or grasp step.
* For a specimen pickup, choose the matching single-arm task in **During GraspNet**
  on the printer-to-held-home transfer. It returns to the camera pose before
  pickup. Select either the standalone call or the overlapping call for that pass.
* Edit the single-arm task to update its callers. The execution snapshot resolves
  its saved revision. A local preset and task exports live in
  `memory/lerobot/x2d-purge-only/` at the AX4LAB root. See the
  [printer options](../../../../../printer_fleet/README.md#reusing-an-installed-purge-line-trial).

## Fingertip examples

Both Bed Clear tasks use **Planning scale** with a velocity factor of 0.7.
MoveIt uses this factor for the approach and retreat.
Acceleration follows the saved RViz setting. For the contact grid, the same
factor scales the controller's 10 mm/s seek and 50 mm/s sweep limits.
The grid's joint slopes can reduce both rates together to respect MoveIt
joint velocities during simultaneous travel and height correction. The
inspector shows the resolved rates for the current or most recent run.
Older tasks with **Fixed rates (mm/s)** keep their saved linear rates and
use the RViz velocity setting for approach and retreat. Both contact node
types support either mode, including when referenced during GraspNet.

**Bed Clear · Left** and **Bed Clear · Right** use the installed gripper
fingertips and a 45 mm stroke toward the door. Both tasks command 20 mm
of opening, including a 10 mm allowance for closure at the original setting.
The physical fingertip gap can differ from this command.
Both tasks start at X 117.63, Y 21.91 mm in the local bed frame, 5 mm left
and 5 mm farther inside than the taught point as viewed from each door. This is
the editable start X, applied once for standalone and parallel sweeps.
Both tasks use 45.7° pitch. The planner centres the two fingertip support
points in XY and anchors Z to the lower tip at the requested pitch. The stroke
ends at Y −23.09 mm, or 13.09 mm beyond the central tab.

The D555 placement defines the printer in the shared scene. The D405
registers the two fixed front faces and the short inner walls behind them.
The two walls can be visible at different heights. Their separation must
match the fixed 326 mm opening within 8 mm for this fit. If those surfaces
are missing, the original front-edge and single-face methods remain available.

For a full XY and yaw fit, the contact planner transforms the printer into
arm coordinates with the inverse of the cloud-to-scene transform. The
authored bed points, bed Z and global collision scene remain unchanged.
Standalone and preplanned contact can reuse the last full fit for the same
arm, D405 serial, printer, body transform and
layout revision. A partial observation supersedes an older measurement.
Without a matching full fit, the saved D555 frame remains in use. The
runtime logs the applied body transform in `CONTACT_PRINTER_FRAME`.

**Bed Z correction** shifts the contact reference by −6.9 mm relative to
the current bed model. The seek endpoint is −2 mm from this corrected
plane. The nominal 13 mm descent starts 4.1 mm above the original model.
**Tracking compensation** adds up to 3 mm of checked command travel while
the measured fingers lag. The measured depth limit stays at 13 mm. The first
9 mm use the scaled approach rate (up to 7 mm/s), then **Touchdown speed**
limits the final descent to 2 mm/s. Force feedback remains active throughout.
Only the active fingertips may contact the flat face during the
contact grid. Approach, retreat and other tasks use the original scene.

**Level sweep** estimates fingertip depth from joint feedback and the local
Jacobian, including differential tilt between the jaws. **Require contact
before sweep** starts travel after two successive force readings reach the
threshold. Without contact the arm lifts and reverses the entry. A standalone
task reports the miss. A linked task records `CONTACT_SKIPPED` and continues
the pickup. **Finish after contact releases** allows the stroke to finish
without following the edge down. Older tasks without a touchdown speed retain
their original behaviour.

**Direct retreat** preplans a path from the lifted outer endpoint before
the gripper moves. A standalone sweep goes straight to HOME. A sweep
during GraspNet returns to the captured camera joints. Older programs
without this option and recoverable early exits retrace the original
hover path before reversing the approach.
Enable **Keep purge line** in the
printer profile to preserve G130 in newly prepared jobs.

For concurrent operation, select the printer pickup transfer and choose a
saved single-node contact task for that arm and printer under **During GraspNet**.
Saving a reference keeps the contact task editable independently. Execution
resolves its revision once. **No parallel motion** keeps the original route.

1. While moving to the observation pose, use the incoming trajectory endpoint
   and registered bed to prepare the approach, contact grid and return. The
   hint cannot command motion. A matching preparation is consumed once.
   If it is absent or the pose, task, scene or registration changed, use the
   ordinary planning path with the current exposure.
2. Capture the D405 frame. Start perception immediately and freeze the departure
   joints in a private planning scene before the arm leaves the view.
3. Generate the grasp and any connected scale and UTM trajectories from that
   view. The contact worker uses the same arm lease and runs independently
   of the native pickup solver.
4. Keep the winning route while the fingertips finish the stroke and the arm
   restores the observation pose and jaw opening. Once both branches finish,
   perform the regular start and scene checks and use that route.

If parallel contact fails, the speculative pickup planner receives a local
cancellation and recovery reports the original contact error.

The motor owner publishes signed feedback on `/hardware/joint_torque`.
Grid setup runs outside the servo lock. Before tare, the controller waits
up to 300 ms for a new sample from the requested arm. The 100 ms sample
age limit applies throughout motion.
The contact controller uses gravity and stationary bias compensation and a
Jacobian projection to estimate normal force. The inspector reads fresh
samples and force status from `GET /api/mtc/status`. Torque-off is displayed
as a missing sample. Both Bed Clear tasks start pulling after two consecutive
filtered samples at or above 1 N. The 1 N threshold and 2 N target are
uncalibrated estimates. A successful plan does not establish that a line detached.
