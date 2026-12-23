Plan: 2026-10-14-lerobot-vr.md

Ruling: implement in the existing source checkout and current Conda environment; this is the user's requested installed setup and an existing feature branch.
Ruling: native follower delegates through a new explicit input topic to the existing CAN owner. Retain JTC as the verified VR leader's final interpolation stage, not a parallel motor writer.
Preflight: old owner PID648317 reports enabled=false, released_sides=[left,right], manual_enable=true; software fault left stale feedback; v2 mapping not loaded. No motor command sent.


Implemented tasks 1–4 and documentation for task5:
- Installed local `lerobot_teleoperator_quest3` editable in existing lerobot Conda using --no-deps --no-build-isolation. Official CLI --help lists quest3/rebot_vr; official factories and teleop_loop tested.
- Single broker publishes /lerobot/targets; existing owner subscribes only to that target topic in LeRobot mode. Source stamps and one-use vector tickets retain100ms expiry.
- Applied OFF owner migration: old PID648317 → v2/LeRobot owner PID3383425. No torque/zero/error-reset commands. v2 serials, model and controller schema verified.
- Actual native loop first ran8503ticks over284.7s, effective29.87Hz, work mean0.9ms/worst10.8ms, 0ticks over33.3ms work budget. All14 observations, three RGB uint8 arrays and three float32 metre depth H×W×1 arrays present.
- Stop/restart changed only native PID; CAN owner3383425 and Docker StartedAt stayed unchanged. No fault, torque OFF. Evidence: work/lerobot-vr/restart-check.json. An initial process-name grep also matched the checking shell; corrected evidence uses exact script argv, not substring matching.
- Cold broker startup initially reported Infinity reference age and DDS discovery lag. Broker status now serializes nonfinite age as null; attach retries only missing/stale status for10s. It does not ignore real faults.
- Reviewer found idle-recorder takeover race and unconfirmed camera cleanup. Fixed atomic stop-if-idle and retained ownership until workers stop; failed video close still attempts camera close. Regression tests included.
- Native video first exposed NVENC GIL blockage: actual teleop section279.11ms, stale ticket rejected and session ended in HOLD, torque stayed OFF. Offline Encoder startup297.2ms with other-thread pause274.5ms. Added a child encoder process (no camera/ROS/CAN), bounded one-frame IPC. Offline ProcessEncoder startup353.1ms but other-thread pause1.2ms. Real native camera H264 loopback decoded5frames successfully; native session continued30Hz, no fault.
- ROS inspection: /lerobot/targets has exactly one publisher lerobot_vr_broker and one subscriber rs_motor_output.
- Focused checks:64 pure/plugin/media/lifecycle tests +15 ROS/model/hardware tests pass. No full unrelated test expansion.
- Current scope: teleop + video ready; real Quest worn-image confirmation, torque-ON native motion and native recording/policy compatibility are not verified. Native arbitrary policy targets intentionally rejected. No AGENTS.md edits.

Task5 complete:
- Final review added bounded/cancellable encoder pipe writes and cancellation during startup/read; video shutdown budget covers child cleanup. Independent standalone resource cleanup prevents abandoned observer/socket state. Reviewer reports no remaining material findings.
- Final focused suite67 passed; ROS/model/hardware suite15 passed. compileall and git diff --check passed.
- Commented cheat sheet and native integration/side naming/video docs updated. Setup archive receives the same source snapshot, without AGENTS.md changes.
- Final native session restart applies cleanup updates; only native process/cameras restarted. CAN owner remainsPID3383425 and RViz container stays running. No torque command sent.
