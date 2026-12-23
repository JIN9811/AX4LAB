# Three-view RGB-D grasp implementation plan

> For agentic workers: execute inline using superpowers:executing-plans. User approved execution; preserve existing physical control paths.

**Goal:** Top/front-oblique/right-oblique capture, one CAD pose checked against all three views, selectable left/right arm from a reduced region menu.
**Architecture:** Reuse measured-joint RGB-D snapshots, YOLO masks, MoveIt executor and pick/lift/home flow. Add pure view/validation helpers, a batch official FoundationPose worker, and a three-view capture mixin. No new CAN writer.
**Tech Stack:** Python, ROS 2/MoveIt, pinned FoundationPose, numpy, nvdiffrast.
**Spec:** User-approved conversation: three views → shared point cloud/CAD pose → pick/lift/home; both arms; remove legacy region menu entries.

## Constraints
- Table directions: front=-X, right=-Y; cameras look at the detected object, 35° oblique with 30–45° reachable alternatives.
- Keep 3mm table-support correction and 80% depth coverage/3mm median depth criteria. Validate the same pose in every view, never average unrelated orientations.
- Serialize arm operations. Switch the active arm only when idle; preserve pending held-object placement.
- Keep original Place and numbered-face Place, torque/IK/gains, existing collision checks and failure-home handling.
- No long code edits with arm away from home. Restart only the idle search worker; retain region and place point.

## Review focus
- Wrong camera/gripper routing after arm change; busy switch refusal.
- Partial scans or one bad view cannot produce accepted candidates.
- Hash mismatch in any view invalidates a cached pose.
- No early home move between successful capture and grasp.
- Old menus removed; existing placement commands remain.

### Task 1: Pure geometry and validation
- [x] Write failing tests for view directions/angles and all-view depth gate plus stale-source checks.
- [x] Implement `tri_view.py`: camera candidates, depth metrics, all-view pose selection and result loading.
- [x] Run focused tests.

### Task 2: Batch inference and capture integration
- [x] Implement `foundationpose_multiview.py`: reuse one official estimator, all official pose hypotheses per view, render each world hypothesis into all three cameras, select a jointly valid pose.
- [x] Implement `grasp_tri_view.py`: snapshot/YOLO/recenter/oblique capture, joint validation, fused display and candidates.
- [x] Test orchestration and existing single-pick failure/home behavior.

### Task 3: Both arms and reduced menu
- [x] Test idle-only arm routing and menu contents.
- [x] Precreate side-specific gripper clients, update selected camera and Place labels on idle switch.
- [x] Region menu: Left / Right → 3-view scan / 3-view scan and PICK; Stop. Preserve existing services for compatibility.

### Task 4: Deploy and verify
- [x] Run relevant regressions; inspect change scope. Synchronize DEV/LIVE/DIST.
- [x] Saved/synthetic inference checks, then MoveIt feasibility and actual three-view scan with existing failure-home behavior.
- [x] Document result, limitations, source links, actual validation. No commit/push unless requested.

## Execution outcome

Implementation, review fixes, deployment and focused tests completed. Actual right-arm three-view scan/fusion/home completed; shared STL pose rejected. Left-arm two views/home completed; added a collision-checked closer right-oblique candidate. Left retry blocked by the existing gravity-feedforward timing latch before capture. No real grasp was executed. Actual all-view acceptance and left-arm three-view completion remain unverified pending specimen identity and supported motor recovery. See `docs/foundationpose-grasp.md`.

Ruling: retain all official hypotheses instead of top four; saved-image replay proved the discarded lower-ranked candidates fit multiple views better. Ruling: add 180/160mm, 30-degree alternatives without changing directions or collision checks; left-arm right-oblique plans were unreachable at original standoffs.
