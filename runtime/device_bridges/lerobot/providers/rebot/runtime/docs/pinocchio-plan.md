> **이전 Servo 경로의 기록입니다.** 현재는 사용자 요청으로 중간 Servo 경로를 제거했습니다. [현재 상대 pose → IK 구현](direct-pose-ik.md)을 기준으로 보세요.

# Home-zero VR control repair (mock only)

User requirement: physical robot starts at official home0; keep that startup and repair control, never substitute a convenient pose.

1. Reproduce both failures: strict full-pose IK at joint2/3 lower bounds, and generic Cartesian condition guard (home 35.714 > 30).
2. Keep the native Pinocchio MoveIt plugin. Exact planning queries remain exact; explicitly approximate servo queries may return a bounded step that reduces SE(3) error, honoring callbacks and consistency bounds.
3. Convert the bounded TCP velocity into a 10ms IK goal; use official joint velocity limits as per-step consistency bounds. Send the resulting joint velocities to documented MoveIt Servo JointJog input. Retain Servo smoothing, position/velocity checks and configurable collision checks. This replaces Cartesian singularity gating; do not claim that guard remains in this path.
4. Verify movement from zero for both arms, feasible FK-derived target tracking, blocked-direction recovery, finite bounded joints, stale input hold and release/reclutch behavior.
5. Restore RViz at zero and reconnect Quest; document exact source boundaries and remaining mock-only limitations.

References: official MoveIt realtime Servo JointJog API; Pinocchio v4.1.0 SE(3) DLS example; Seeed ROS2 7506dc0fc5c2a7787dcb974d89d13f9f49d16d61; Seeed control_py 6415d43130d1e143c70dc106096a857ac5556f81. UR_ros2 c788c92b0adaca7eadf5b3129500b3a9ff9945c7 demonstrates external Pinocchio/DLS -> bounded joint velocity architecture; its robot-specific thresholds are not imported.
