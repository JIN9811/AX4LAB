# Teaching gripper buttons implementation plan

Goal: add left/right Open and Close buttons to Teaching, using the existing gripper impedance owner. User asked for this and has opted out of extra design approval rounds.

- [x] Add fake-CAN regression: explicit teaching service changes only selected gripper, preserves arm teaching/HOLD and other gripper, no enable/disable/reset; reject stale/fault/off/execution/transition; retain target across subsequent ticks and End teaching.
- [x] Add `/hardware/teach_gripper/{left,right}` SetBool callback in hardware_sink.py. Validate idle planning owner and fresh healthy selected feedback. Set existing GripperSession target and tracking=False so the existing None-target teaching path retains the explicit goal; clear old planning finger goal. No new CAN owner, torque settings, arm target or latch changes.
- [x] Add four named buttons and per-side asynchronous request outcome to teaching_panel.hpp/cpp. Preserve End teaching availability during gripper acknowledgement waits; no retry on timeout. Exercise both routing directions and rejection/stale UI with isolated Qt/ROS fake service.
- [x] Run scoped tests, independent review, update direct-teaching docs and sync only task files to DIST. End active teaching to HOLD for owner reload, preserve acknowledged support, no OFF/reset/automatic open-close test. Reload RViz once for buttons.

Verification: fake-CAN regressions130 passed; isolated Qt/ROS checks8 passed; independent read-only review found no blockers. Reconnected motor owner632516→703139 retaining HOLD; max12-axis measured delta0.01221°. No torque OFF/reset or physical gripper open/close sent. Both live teach_gripper services discovered. RViz alone reloaded, actual robot left in healthy HOLD. LIVE/DIST task files synchronized; no commit requested.
