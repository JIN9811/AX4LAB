# RViz Go Home

Goal: a docked RViz panel with Left/Right/Both selection and Go Home, using the existing physical MoveIt path. No motion during installation or verification.

Design: a small `rebot_rviz_controls/HomePanel` plugin calls three Trigger endpoints in the existing Search worker. The worker serializes requests with its existing busy/recovery checks and calls the existing checked home routine. Both means left then right. Joint1–6 return to official zero; gripper commands, attachment ownership, motor owner, MIT gains and torque are preserved. The panel displays accepted/running/completed/failed separately and disables duplicate requests. Busy or unavailable is rejected, never automatically canceled/reset.

Why: a fixed panel is directly clickable and independent of camera view. A right-click-only entry would not satisfy the requested button. A second hardware process is unnecessary.

Scope: reuse the existing development worktree; synchronize only task files to LIVE and distribution. No commit/push or motor movement. Refresh only the idle search worker and RViz UI after verification; do not restart the controller or MoveIt.

- [x] Add regression tests for selected-arm goals, both-arm order, gripper/attachment/selection preservation, failures and duplicate rejection.
- [x] Implement service dispatch with existing MoveIt home routine and measured completion check (existing 3-degree home tolerance).
- [x] Add/compile RViz panel; test real ROS service delivery in isolated domain with Qt offscreen and fake motion endpoints.
- [x] Add panel to physical planning/search configurations, document use, synchronize, verify loaded UI without clicking physical Go Home.

Existing right-S2 recovery-limit rejection is outside this feature: the button must report that error, not bypass the validator.

## Verification results

- Backend: 19 tests passed (`test_go_home.py`, `test_scan_inference_home.py`).
- ROS/Qt offscreen checks: 4 passed in isolated domain 178, including duplicate requests, unavailable worker, rejected request and missing acknowledgement.
- New RViz package compiled and loaded; `/rebot_home_panel_1` and all three home services verified in the running planning domain.
- Existing motor controller PID 2090051 retained. Physical Go Home was not invoked.
- Related suite has one pre-existing failure: `test_late_accepted_goal_canceled` fixture lacks `stop_event`; reproduced against unchanged live code before deployment.
