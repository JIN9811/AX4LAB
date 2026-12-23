# D405 printer observation correction

Approved scope: use the existing printer entrance walls to register wrist observations; remove depth tails that enlarge specimen collision boxes. Preserve task definitions, approach/withdraw/transfer order, speed, gripper behavior and all placement offsets.

1. Add recorded RGB-D regressions for both wrists. Refine color/depth segmentation without assuming a specimen size or color; retain neutral-color depth fallback and lattice completion.
2. Register the existing mouth front face and bilateral opening edges after bed-plane leveling. Apply only a rigid XY/yaw observation correction supported by both sides; retain the measured bed-only frame when the mouth is incomplete. Keep printer layout and dynamic bed revisions separate.
3. Use one corrected camera transform for segmentation, GraspNet, YOLO/FoundationPose and visualization. Reuse captured frames; add no robot motion or capture stage.
4. Run targeted tests and saved-frame replay, synchronize the changed source to the deployment mirror, and apply only to an idle search worker. Report measured residuals and any fallback instead of claiming physical pick success.
