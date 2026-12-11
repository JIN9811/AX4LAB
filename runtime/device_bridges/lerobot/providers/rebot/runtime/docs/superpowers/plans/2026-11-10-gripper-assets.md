# Selectable official gripper assets

> Execution: superpowers:executing-plans, scoped to assets and UI.

Goal: choose Hard/Soft by right-clicking either arm gripper, persist per-arm config, synchronize browser and RViz.
Architecture: preserve joints, metal carriages, motor control and TCP. Managed finger visuals and attached MoveIt collision meshes swap in place; shared atomic config stores selections. No hardware commands in asset node or HTTP route.

- [x] Import pinned Seeed STEP parts, register screw patterns, export meter-scale STL and provenance.
- [x] Test config validation, concurrent per-arm updates, model geometry and restart persistence. Implement shared asset module and managed URDF mode.
- [x] Add ROS interactive gripper menus and attached collision scene updates with ACK/retry and preserved other objects. Cover regression tests.
- [x] Add same-origin browser gripper context menu, live config sync and server persistence. Exercise browser flow.
- [x] Integrate launch/RViz files; isolated MoveIt verify both variants and restart. Document limits and mirror scoped files to distribution.
- [x] Recover the physical planning session from the deployment gravity timeout after user confirms arm support. Confirmed OFF → reset → measured-pose enable and normal planning restored on 2026-11-11.

Review focus: stale/failed scene ACK, concurrent side changes, unrelated attached specimen retention, duplicate geometry, mismatched mesh units, body/finger self collision. Soft finger is undeformed CAD geometry, not a material simulation. Existing TCP/control remains unchanged.

## Verification ledger

- Core/ROS/grasp regressions: 151 passed. Host web/articulation checks: 18 passed.
- Browser plugin skill unavailable; used installed Playwright + headless Chromium. Context-menu selection and refresh persistence passed without app errors.
- Isolated MoveIt acceptance: four side/variant menu switches, payload preserved, same-ID stale geometry and scene-clear recovery; FCL contact with finger verified. No physical execution client in harness.
- Fresh review corrected finger-only reorientation exclusions and attached opposite-finger exclusions; regression tests RED→GREEN. Stale same-ID scene geometry detection regression RED→GREEN; live virtual state refreshes selection while held-route snapshots remain fixed.
- Deployment: model-only container restart interrupted gravity publisher; existing motor owner retained torque and latched HOLD. Normal physical planning recovery awaits user confirmation of arm support for its pre-existing OFF-before-reset condition. Read-only measured-pose RViz and asset menus restored in temporary rebot-gripper-display container. Do not report normal execution ready until recovered.

- Final live readback: web Hard→Soft matched RViz menu and attached collision meshes. Read-only display container uses host IPC as the normal planning container does; 16 measured joint names and world→left_gripper_left TF confirmed. Gravity publication restored (`gravity_ready=true`), motor owner PID 204839 still retains torque with the earlier fault latched. Physical reset remains pending user support confirmation.

## Recovery completed — 2026-11-11

User approved recovery after the support requirement was explained. Existing services confirmed both-arm torque OFF and fresh stopped/fault-free reset. Temporary display was stopped before normal planning restarted. The existing rearm path refreshed the measured model once for a 0.000085-rad right_joint2 retained-target boundary difference; no trajectory was sent. Normal motor owner reports enabled=true, fault empty, gravity_ready=true, both tracking=false. Search worker restarted idle with the saved region. Shared selection remains soft/soft; web, RViz menu and attached collision assets verified in the normal planning session. Earlier pending-recovery notes above are historical.
