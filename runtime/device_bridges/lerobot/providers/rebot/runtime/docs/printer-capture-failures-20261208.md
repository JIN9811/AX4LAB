# Printer capture failures, 2026-12-08

The 16:42 left-printer pickup found the specimen and planned its connected
placement, but `confirm_start` rejected the completed plan when the capture
exceeded 120 seconds. Freshness is now checked against the start of that same
planning operation; completion still checks current arm positions and
cancellation. New operations cannot start with expired captures. This applies
to the shared transfer path and printer pickup without changing task graphs,
motion targets, execution order, scaling, or gripper actions.

The 16:46 left-printer burst (`20261208-164624-d02ffd`) rejected a stationary
bed because each frame reported the median Z of a different visible patch.
The fitted planes are now evaluated at the same bed-center XY. Replaying the
original three captures changes their range from 4.115 mm to 1.585 mm, with
0.655 mm standard deviation. Existing plane-fit and motion limits remain.
The earlier specimen capture (`20261208-164237-e91d50`) still contains 3,331
selected depth points and 174 of 180 saved grasp candidates inside the region
after the revised measurement.

The 16:47 right-printer failure (`20261208-164705-20c482`) is different:
its saved D405 color image shows an empty bed. The 8,226-point CAPTURE_READY
event counts the display cloud, not specimen points. All seven inferred
candidates from a small depth fragment were rejected; those rejection rules
were not loosened.

Validation: 98 focused tests pass, including a changing visible patch on one
tilted plane, genuine inconsistent bed heights, a 180-second multi-candidate
printer planning operation, stale captures, arm movement and cancellation.
Saved-data replay does not constitute a physical pick-and-place test.

## Follow-up: bypass bed repeatability gate for pickup

The later 16:59 burst (`20261208-165900-3942af`) still had a 4.436 mm
range after using a common anchor, so the user requested bypassing the bed
blocker. Printer pickup now calls the existing bed pipeline with
`require_consistency=False` on both arms: retain the median height and existing
image registration, but do not fail pickup on the 4 mm range / 2 mm standard
deviation gates. Independent bed calibration retains strict checks by default.
The reading records `consistency_checked=false`, its actual standard deviation,
and any measurement warnings. No fabricated fresh measurement is loaded.

Skipping measurement entirely was rejected during offline replay because the
D555-retained bed height caused specimen segmentation to fail. That approach
was not deployed. Existing collision geometry, pose validation, motion order,
scaling, stop behavior and home return remain in use.

The exact 16:59 recording passes the pickup path and yields 3,746 specimen
points. The updated focused suite passes 119 tests.

## 2026-12-09: one shared pickup capture

The approved pickup flow now acquires only `printer-specimen-{side}` at the
existing observation pose. `measure_pickup_bed` fits the bed plane in that
same RGB-D image. Physical pickup applies its bed height through the existing
scene writer before passing the unchanged capture folder, timestamp and joint
feedback to the existing GraspNet or YOLO/FoundationPose path. Neither backend
recaptures the scene. This removes three separate bed exposures, not the bed
coordinate correction used for segmentation and collision geometry.

`measure_bed`, `observe_bed`, and `refresh_observed_bed` retain standalone
three-frame calibration and its repeatability checks. Pickup reports one valid
frame and `consistency_checked=false`; it does not present a single image as
repeated calibration. Saved tasks, routes, speed, gripper and recovery are
unchanged. Plan-only pickup retains its existing scene-height agreement rule.

Validation: 64 ROS orchestration/transfer/candidate tests and 61 host
plane/segmentation/registration tests pass (one ROS-dependent host test skipped).
Both arms, both vision backends and plan/run dispatch are covered. Replaying
the original specimen image from `20261208-170844-373c06` produces 3,830 target
points with a 128.395 mm bed-center height, versus the previous independent
burst's 126.886 mm. Fitting and segmentation took about 0.20 s on this host;
this excludes camera acquisition, inference and motion. Compact old segmentation
fixtures omit synchronized frame/joint timestamps and cannot serve as full
capture replays. No timestamp was fabricated to make them pass.

The runtime workspace and deployment mirror receive the same source changes.
Robot/search processes were stopped during this change; it applies on their
next launch. No physical pickup was executed for this update.
