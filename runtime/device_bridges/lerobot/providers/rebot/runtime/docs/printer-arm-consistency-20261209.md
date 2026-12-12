# Printer wrist observation consistency — 2026-12-09

The left runs `7c307c6b76e74e67be569d2c91113e61` and
`58e2550d0efb40b3bf004575ae13e1f0` reached their observation poses but failed
before GraspNet: the foreground contained the bed as well as the specimen.
The saved D405 captures show a support-height residual of 16.8/17.6 mm in the
registered bed frame; the successful right capture has a 2.3 mm residual.
The common 6 mm foreground cutoff therefore included the left bed, making the
whole connected object touch the crop boundary and be discarded.

`printer_graspnet.register_observation` now uses the existing table plane fitter
on the same D405 exposure when there is no explicit bed measurement. A dominant
near-support plane whose center differs by more than the existing 6 mm cutoff
aligns that exposure to the registered support. The correction is shared by the
target cloud, GraspNet TCP poses, FoundationPose and display. There is no arm-name
branch, added capture, retry, task prerequisite, layout mutation or saved bed
update. Insufficient support retains the previous observation transform. Small
residuals retain the prior successful observation exactly. Raw metadata is never
modified, so repeated processing cannot accumulate corrections.

This is local height/normal alignment, not a full camera extrinsic calibration.
The fixed-entrance XY/yaw registration and the existing pick/place sequence,
limits, motion scaling, home/retreat and UTM placement offsets remain intact.

Recorded-frame regressions reproduced both left failures before the change and
passed afterward. The right success retains its exact target mask and camera
transform. The focused printer suite passes all 28 tests (0.91 s). No hardware
motion was used to validate this change; left physical execution remains to be
observed. Runtime and deployment source/fixtures are synchronized. The idle
search worker is reloaded separately from the motor owner, MoveGroup and RViz.

## Follow-up: placement admission and initial observation speed

User run `50ccd2e66cf343209fa33f31e0f29b1a` reached GraspNet after the observation
fix, produced 51 reachable pickup candidates, then retained zero at placement
geometry. Its depth box was 67.99 x 64.32 mm. At the newly requested X -25 mm
UTM offset, every cardinal box footprint exceeded the support margin. The last
successful left pickup (20261208-190733-413904) had a 64.41 x 56.99 mm box and
preceded this placement offset.

The RGB completion filter already rejected unsupported added depth pixels, but
original depth-component edge pixels still reached the box's convex hull. The
printer collision-box fit now applies the same eight-neighbour 5–8 mm support
rule to that cloud, retaining sparse views unchanged if more than 10 percent
would be removed. In the failed capture this removes 44 of 3075 flying returns,
producing 66.93 x 60.69 mm and supported cardinal placements for either arm.
The raw GraspNet input and observed camera transform are unchanged. This does
not enlarge the platen, reduce its 3 mm support margin, move the requested
placement point, or disable collision planning. Table/CAD fitting remains on its
existing path; the two printer arms share the corrected fit.

The first observation MtcTask velocity was changed from 0.3 to 1.0 for both
printer-scale-utm tasks through the common revisioned API (r11 to r12), and the
examples/mirror match. Acceleration remains 0.3; other nodes/parameters are
unchanged. Focused collision, printer RGB-D and scale placement tests: 62 passed
in the ROS environment (3.44 s). This is recorded-data/geometry validation, not
physical execution of the full left cycle.
