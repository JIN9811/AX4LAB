# Right-arm specimen pick and scale placement

Goal: perform the user's requested right-arm pick and place on the localized CAS pan.
Architecture: reuse the existing one-view GraspNet capture, MoveIt OMPL/Cartesian execution and single physical controller. Select the arm explicitly; leave left as the existing default. No direct CAN, gain, torque or mapping changes.
User selected direct right-arm pick/place after discussion of a tabletop transfer alternative. No additional design approval is needed for that authorized scope.

- [ ] Add tested arm selection to existing search/pick and CLI. Keep camera serial, gripper, TCP, collision touch links and other-arm checks consistent.
- [ ] Capture from a reachable right-arm observation, infer candidates, return HOME before any further code editing. Select a candidate only when approach, lift and placement are collision-checkable.
- [ ] Implement attachment-aware pan placement: preserve object-to-TCP transform, check pan footprint, plan carry/descent before grasp, verify live endpoint before release, detach/update scene and retreat. Do not infer calibrated contact height from ICP residual. Require sufficient geometry evidence before actual release.
- [ ] Deploy only scoped files to LIVE and distribution, run targeted geometry/ROS tests, execute through existing physical owner and report observed outcome.

Review focus: side routing; no unplanned motion at initialization; existing HOLD preserved on failure; scene attachment consistency; uncertain pan/object height must not cause blind descent/release; all code edits while HOME.
