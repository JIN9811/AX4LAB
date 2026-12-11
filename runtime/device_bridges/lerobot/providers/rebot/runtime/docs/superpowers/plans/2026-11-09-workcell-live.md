# Workcell live preview implementation plan

Goal: the existing lightweight viewer shows official home while disconnected and measured robot joints plus calibrated QM100T displacement while connected.
Architecture: a loopback GET-only Python adapter reads the existing hardware status file and AX4LAB serial snapshot API. Browser modules own URDF kinematics, polling/freshness, and rendering. No device session or motor lifecycle changes.

- [x] Export articulated URDF links/joints and official SRDF home, preserving furniture and meshes; test FK against an independent numeric reference.
- [x] Add read-only robot/serial adapter. Test old/future/invalid/partial samples, observed gripper mapping, module filtering, upstream failures and HTTP mutation rejection.
- [x] Add independent browser readers and connection labels. Unavailable arms return to home. Serial invalid/stale samples never move the platen; operator calibration is per profile and remains unset by default.
- [x] Verify real browser disconnected and controlled-fixture connected/disconnected flows; keep fixtures out of production data. Refresh local preview server only. Sync scoped source files to deployment.

Constraints: preserve world Z=0, mounts, UTM placement and physical process state. Use existing source mapping and AX4LAB module APIs. 677.8 is not confirmed. No new hardware reads, commands, automatic homing or serial connect operations. Existing execution authorization applies; no additional design gate.
