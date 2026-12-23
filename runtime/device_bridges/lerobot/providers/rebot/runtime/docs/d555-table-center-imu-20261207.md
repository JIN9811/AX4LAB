# D555 table center, depth and IMU registration — 2026-12-07

The standalone runtime is `outputs/ax4lab-workcell`. AX4LAB's existing
`POST /api/lerobot/b601/workcell-alignment` still starts the bounded capture and
numeric worker. The public request and object ICP are unchanged.

## Cause and correction

The side-edge search imposed nominal 900 mm spacing before selecting observed
lines. Stationary recordings alternated between heading modes approximately
-3.4°, 0.7° and 4.8°. Combining objects transformed by these different camera
poses caused repeat-fit rejection. The long observed UTM-side table end now
sets heading, while side offsets are measured independently. The observed
width is about 908 mm; the point cloud is never scaled to force 900 mm.

Four fresh table fits establish a common rigid camera frame. All stationary
RGB-D frames in the existing 10-frame burst use that same transform. Native
surface depth around the known table center (world X=450 mm, Y=Z=0) anchors
translation. The ray is intersected with the measured local patch rather than
using a possibly asymmetric patch centroid. If that patch is occluded, the
fresh observed table plane supplies the anchor.

The D555 exposes `Motion / COMBINED_MOTION`, with 100 and 200 Hz profiles.
Capture enables 100 Hz alongside the existing video streams and records a
bounded recent window of synchronized motion samples. SDK motion-to-color
extrinsics rotate acceleration into the optical frame. Gyro and acceleration
variation identify a stable gravity reading. No IMU double integration is used
for absolute position; no intrinsic/firmware calibration is written.

The first qualified table fit records gravity in the table world frame in
`registration/camera-imu-reference.json`, keyed to the camera serial. Raw IMU
up and table-plane up differed by about 3.4°, so they are not blindly equated.
Subsequent fits use this reference for an 80% complementary tilt correction,
retaining depth contribution, and rotate about the measured table center.
Table edges continue to supply heading. Missing/stale/moving IMU samples retain
the depth fit. The reference file is machine-specific calibration, not an asset
to copy to another camera.

Placement and bed revisions remain separate. Existing body point-to-plane ICP,
soft-L1 objective, analytic Jacobian, planar constraints and acceptance thresholds
are unchanged. The ongoing specimen/bed tracker shares the corrected table edge
fit; IMU fusion is currently in the explicit workcell alignment capture path.

## Evidence

- Replayed formerly rejected capture `65267edb0958455783154fd91efa178f`:
  scale / left printer / right printer repeat translation differences
  1.50 / 0.35 / 0.91 mm; all body poses accepted.
- Fresh API job `69baa5b042984f0bb6175aa36713833b`: all three body poses and
  both bed heights accepted; initialized the table-frame gravity reference.
- Fresh API job `1a07840219464890a7415a2644ab4093`: IMU actually used,
  observed IMU/depth tilt difference 0.031°, native table-center depth 1.2103 m.
  All three body poses and both bed heights accepted; repeat translation
  0.27 / 1.11 / 0.84 mm. Layout revision 64, bed revision 266 at completion.
- 25 focused tests passed, including relocated-camera tilt, center anchoring,
  occlusion fallback, stale motion, bounded storage, pose consensus, ICP and
  independent layout/bed revision handling. Capture import also checked in the
  actual `lerobot` SDK environment, which does not require SciPy.

These are registration/repeatability results, not independently measured
absolute calibration accuracy. No robot motion or motor-controller restart was
used to validate this change.


## Follow-up: printer heading drift (same day)

The camera yaw stayed near 0.06 degrees while the right-printer yaw changed
0.37 -> 1.41 -> 2.07 degrees across captures. A replay of exactly the same
printer cloud with different saved yaw seeds also changed the result. The
front-heading prior used XY PCA of the lower skirt: a sloped fascia with
unevenly visible height was being mistaken for horizontal rotation. Approximate
rounded-corner and internal-body hypotheses then further biased the fused yaw.

`front_heading` now fits y=a*x+b*z+c robustly, separating front pitch from
heading. When that broad front is observed, it supplies measured yaw and the
existing point-to-plane ICP refines XY. A rounded corner remains a fallback
when the front is unavailable; it does not override a measured front normal.
This is not a hard-coded zero angle. A synthetic 12-degree rotated/sloped front
and the existing real-cloud-motion regression both retain actual rotation.

Saved right-printer data with prior yaw ranging -3 to +5 degrees now returns
approximately -0.01 to +0.23 degrees rather than 1.87 to 2.58 degrees.
Fresh API job `ee2f1ebbbcdb40688590ee324e19f3e1` accepted both printers and bed
heights and applied layout revision 66: left +0.846 degrees, right -0.198 degrees
(relative to their desk parent). Previous right yaw was +2.073 degrees. The
scale pose, robot motion algorithms, UTM offsets and camera calibration method
were not changed by this follow-up. Camera edge heading is still needed for an
absolute yaw datum; a single known center point plus gravity does not determine
it. No robot movement or process restart was required for this fresh worker.

31 focused tests passed, including the new front-slope and saved-seed regression.
