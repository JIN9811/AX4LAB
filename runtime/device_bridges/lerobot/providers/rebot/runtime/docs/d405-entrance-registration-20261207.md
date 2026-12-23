# D405 printer registration and specimen depth tails — 2026-12-07

## Change

The MTC printer observation now shares `printer_graspnet.register_observation`
between GraspNet and YOLO/FoundationPose. It first levels the measured bed, then
uses the existing fixed outer entrance front face and bilateral inner edges for
a rigid XY/yaw observation correction. Specimen selection, grasp TCPs, saved
registered metadata and displayed points use the same corrected camera frame.
The display formerly used nominal FK while planning used the leveled frame.

The reference is the existing X2D outer chassis `g00_b000`: front Y=-203 mm,
opening edges X=±163 mm. Internal posts at Y≈-175 mm are excluded. Registration
requires both sides over at least 60 mm of vertical support, three common height
bands and consistent opening edges. Missing/occluded sides retain the measured
bed-only registration and record the reason; this does not stop the task.
The result is an observation correction against the current model, not a new
physical camera calibration. Printer placement revision and moving bed revision
are not changed. The measured opening width is reported; the cloud is never
scaled to force it to match the CAD opening.

RGB-D completion previously added flying depth returns inside a filled color
silhouette. It now requires foreground color and interior 3-D support for new
edge points. Color separation follows the observed background variation;
neutral/ambiguous color retains the depth-only path. Grey top surfaces and
lattice islands remain covered by regression tests. No fixed specimen size or
hue is imposed.

## Saved observations

| Run | Previous XY box (mm) | Corrected XY box (mm) | Entrance |
| --- | --- | --- | --- |
| 20261207-153611-66d6b1, right | 59.3 × 115.4 | 57.9 × 60.6 | Bed-only: opposite jamb cropped |
| 20261207-154129-5dc265, right | 67.9 × 58.2 | 55.8 × 57.3 | Bed-only: opposite jamb cropped |
| 20261207-154410-69476f, left | 91.4 × 66.5 | 57.0 × 57.7 | Bilateral entrance accepted |

Left mouth fit: body-local correction (-17.46, +16.26) mm and +1.37° yaw;
observed opening 307.46 mm versus CAD 326 mm, edge spread 0.56 mm. These are fit
statistics, not independently measured positioning accuracy. Full preparation
on these saved frames took 41–76 ms on this host. No additional capture or
inference stage is introduced.

Using the existing face-contact generator and unchanged scale/UTM support
geometry, the three recordings changed from 0/20 supported contacts each to
2/20, 6/20 and 4/20 respectively. This only establishes footprint feasibility;
it is not a fresh IK/OMPL plan or physical pick success.

## Verification and scope

141 targeted tests passed: printer segmentation/registration, wrist bed,
MTC transfer, display frame, scale transfer and specimen face contacts.
Fixtures include recorded left/right failures and incomplete-mouth fallback.

Task definitions, motion/capture order, speed scaling, collision checks, HOME,
gripper behavior, scale clearances and the -5 mm UTM regrasp correction are
unchanged. Source is synchronized to the deployment mirror. Only the idle search
worker is replaced to apply the change; no motor or MoveIt restart or robot
motion is part of this correction.


## Follow-up: partial entrance, camera frame and requested UTM calibration

A single supported entrance front now corrects body-local depth Y. Unobserved
X/yaw are retained; a missing opposite wall no longer discards useful depth.
Bilateral fits still observe XY/yaw, and a cloud with no supported front retains
its previous frame. GraspNet and YOLO/FoundationPose share this same correction.

At the user's request the existing post-scale UTM TCP correction changes from
-5 mm to -10 mm for both arms. It is applied once in the held/regrasp transform;
scale clearances, platen model, sequence, candidate ranking and speed are unchanged.
The earlier scope paragraph records the initial change, before this follow-up.

D555 workcell alignment is maintained in the actual standalone runtime
`../ax4lab-workcell/`. Its table heading fit now uses the long observed end edge
and independently measured side offsets instead of forcing a nominal 900 mm
spacing during heading selection. It shares one camera frame across a stationary
RGB-D burst, anchors translation to native depth at the known table center and
uses the D555 combined-motion stream to refine tilt. Object ICP, acceptance
thresholds and separate body/bed revisions remain intact. See the workcell's
`docs/d555-table-center-imu-20261207.md` for the calibration evidence and scope.
