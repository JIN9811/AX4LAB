# CAS MWII PLUS-300 in existing MoveIt scenes

The scale is added to the existing physical Planning launch and its normal Planning / grasp-search RViz configurations. The older isolated `grasp_planning.launch.py` also loads the same scene publisher. No new preview environment is retained.

Initial provisional world pose: X=0.700m, Y=-0.270m, Z=0, yaw=0. World +X is table rear, +Y operator-left; thus this is the upper-right tabletop corner. Body footprint is X=0.565..0.835m, Y=-0.365..-0.175m. This is NOT a camera-measured pose.

`tools/scale_scene.py` publishes 38 visual mesh parts on `/scale/visual` and applies two MoveIt world collision objects: `cas_scale_body` (270×190×77mm conservative box), `cas_scale_pan` (130mm diameter, 6mm height). Only the static support pair `cas_scale_body`–`table_top` is allowed; all robot/scale/table collision checks remain unchanged. These simplified volumes are provisional and exclude unknown rear connector/cable projections. They are not a validated physical placement model. The display is published after MoveIt acknowledges its collision update.

The initial pose is read from `config/scale-scene.json`. Both existing RViz layouts subscribe to the same marker topic. The normal layout is also tracked as `config/planning.rviz`, used only if the existing runtime layout is absent; existing saved view settings are otherwise preserved.

## External localization interface
`/scale/localized_pose` accepts `geometry_msgs/PoseWithCovarianceStamped` in world frame, age ≤1s, positive explicit covariance, translation standard deviations ≤5mm, angular standard deviations ≤5deg, roll/pitch ≤3deg, and a footprint fully on the tabletop. Accepted poses update both visual and collision transforms. Failed/stale input retains the previous pose. This generic pose interface does not itself detect images. The RGB-D detector below now supplies a separate evidence-bearing `/scale/detection` message. Covariance thresholds are provisional interface checks, not calibrated recognition accuracy. Do not connect this interface to unattended physical motion before recognition/calibration and scene-update scheduling are validated.

`PanSurface` remains approximate (local X=.043m, Z=.083m). No automatic placement, gripper operation, motor enable, CAN writer or physical motion was added. This turn did not restart the stopped physical system.

## Verification
Three geometry/localization validation tests pass. Before the requested right-side correction, an isolated MoveIt scene confirmed both collision objects and all 38 visual meshes at the provisional left-side pose; that temporary container and launch/config files were then removed. Right-side placement is validated geometrically/configurationally, not live in the stopped physical session. Existing launch/config syntax and marker-topic presence checked.

Support-contact correction: MoveIt initially reported cas_scale_body–table_top at zero penetration and rendered the table red. Scene updates now read the existing ACM, preserve all entries, and allow only that support pair. Applied to the running scene without restarting RViz/motors; GetStateValidity returned valid=True with no contacts.

## Tag-free RGB-D detection (2026-11-02)
`rebot-grasp locate-scale` takes three **stationary, read-only** left D405 captures and detects natural blue control fascia plus metric circular pan edges. No arm, torque or HOLD commands are sent. Existing camera capture files preserve all raw depth; this detector independently accepts 0.07–0.9m instead of the specimen mask's 0.5m maximum. It does not change the specimen detector or capture settings.

OpenCV connected components identify blue fascia candidates, metric XY circle fitting checks approximately 130mm pan edges, and the approximately 104mm panel/pan separation disambiguates heading. Fragmented reflective rim edges are combined in metric space before angular coverage checks. This is a device-specific geometric prototype, not learned semantic recognition and not an Open3D/ICP implementation. The earlier proposed generic registration route was not used in this implementation because the available model has approximate undimensioned details; the observed natural fascia and pan offer directly testable cues.

Three captures must all pass. Position spread must be <=8mm and heading spread <=5deg. These gates measure repeatability, NOT absolute pose accuracy. Ambiguous/missing detections abort before publishing. The scene node accepts evidence <=30s old only with fresh, healthy, nontracking hardware feedback; it updates both collision/visual only after MoveIt confirms the scene change. Failure preserves the last scene. Startup still uses the explicitly provisional configured location; re-run localization after moving the scale or restarting.

Run while both arms are stationary and no other camera consumer/search is active. The search ROI menu also has `Locate scale (CAMERA ONLY)` and `/grasp_search/localize_scale`. Restart the search worker to load a changed menu; this does not require restarting RViz or the motor owner. A scale detector call does NOT move the camera to an observation pose; that remains a separate planned operation.

Evidence: `.runtime/scale-localization/20261102-223328-f443f8/` contains three RGB-D snapshots, annotated detections, and result.json. Observed consensus body origin X=0.672690m, Y=-0.329518m, yaw=-6.90deg; maximum position deviation from mean 1.055mm, heading deviation 1.012deg. Applied to existing physical MoveIt; queried collision poses agree and current state validity was true with no contacts. Seven geometry/input/consensus tests pass. No ground-truth absolute position measurement or placement execution was performed. Nominal camera CAD extrinsics, approximate pan offset and reflective depth remain accuracy limitations; do not interpret the repeatability figure as placement accuracy.
