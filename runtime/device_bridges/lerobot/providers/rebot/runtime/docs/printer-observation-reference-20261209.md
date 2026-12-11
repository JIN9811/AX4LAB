# Printer observation reference correction — 2026-12-09

The D555 background bed writer changed the left saved bed axis from 232.206911 to 24.895029 mm. The existing GeneratePose used the moving bed collision frame, so the recorded D405 observation rose by 208.284 mm. This was a goal-input change, not a CPU-parallelism effect.

The live overhead tracker now publishes observations and visual previews without writing the saved layout. The explicit bed-refresh API remains available. The initial correction still retained D405 measurement inside pickup; the follow-up below removes that remaining automatic measurement. The visual bed-preview frame was already separate from the collision frame and is preserved.

The three existing printer task definitions use their existing GeneratePose node and GUI-editable frame/XYZ properties. Their reference is now `ax4lab_printer_{side}_fixed`, so body placement alignment still applies, while live bed movement does not move the observation target. Local Z is 0.3569570857991027 m for the left and 0.36921974378160243 m for the right, preserving the prior observation heights. All other task fields, orientations, speeds, stages and algorithms are unchanged. No dedicated node or hidden executor override was added.

Applied through the normal task API: printer-scale-utm-left/right revision 10; printer-pick revision 6. All seven saved tasks were compared: only those three frame/Z pairs changed. Restored the corrupted left saved bed from the successful 20261208-190733-413904 D405 reading, 215.1245511288696 mm. Layout revision 68 is retained; bed revision 311 was acknowledged by MoveIt. Other placement/calibration values were not modified.

Only the idle D555 owner was restarted to apply its Python source. Motor owner, torque, MTC backend, resident model/planner, D405 and RViz remained running; no trajectory was sent. D555 fresh frames resumed, and the saved bed stayed at revision 311 despite live estimates around 25 mm. Source/example copies are mirrored to the deployment repository. CPU/GPU performance work is unchanged.

Verification: 38 focused tests passed. Evidence and before/after task/layout snapshots: `.runtime/observation-bed-decouple-20261209/`. The host console test command first lacked rclpy; rerun with `/opt/ros/jazzy/setup.bash` passed all 229 console tests in 23.99 seconds. This is not a physical pick-and-place test, and the separately observed right D405 bed-travel measurement rejection is not claimed fixed by this pose correction.

## Follow-up: remove automatic D405 bed measurement from pickup

Normal pickup now captures the specimen once and uses the saved printer model surface. It no longer calls `measure_pickup_bed` or `apply_observed_bed`, for either arm or either vision backend. `printer_graspnet.registered_bed` accepts the absence of a measurement explicitly; camera identity and measured robot pose still come from the real capture. No accepted measurement or measurement timestamp is synthesized. Standalone measurement/calibration APIs remain available.

The saved right bed was about 39 mm above the visible bottom-position bed, cropping the specimen down to its upper surface. Set only the right saved bed axis to its 260 mm bottom position using the normal layout API. Body layout revision remains 68; bed revision is 312. Left bed position is unchanged. Before/after snapshots are in `.runtime/right-model-pick-20261209/`.

Focused capture, model-surface and observation-reference regressions: 34 tests passed. Runtime source and deployment copies are synchronized. Only the idle search worker was restarted; existing motor owner, MTC and RViz stayed running. The right D405 was reconnected through its existing camera API after an initial USB power-state failure.

Physical result: run `e9133cb94eb8434d904c85d335291da7`, right printer-scale-UTM task revision 10, completed successfully from 17:09:16 to 17:11:59 KST on 2026-12-09. It picked from the right printer, measured 31.33 g, placed on UTM and returned HOME. No new bed-measurement artifact or table-registration event was produced. Final motor feedback had no fault and neither arm tracking. The physical check covers the right GraspNet workflow; left and FoundationPose coverage is from the focused tests.
