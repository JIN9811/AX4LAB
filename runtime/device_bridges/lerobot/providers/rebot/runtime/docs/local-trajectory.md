# MoveIt 전체 궤적을 모터 전송 시각에 샘플링

**현재 적용 중단:** Execute 준비 중 중력보상 신선도 HOLD가 반복돼 사용자의 원복 요청으로 이전 JTC 목표각 경로·MIT 속도 0으로 되돌렸다. 새 경로는 실행하지 않는다. 오프라인 테스트 통과가 실물 동작 성공을 뜻하지 않았으며, 현재 실물에서 성공한 기능으로 취급하면 안 된다.

## 목적과 이전 방식의 차이

이전 실험은 JTC `controller_state`의 q/v를 중계했고, 기존 목표각 입력까지 그 상태 토픽으로 바꿨다. 실제에서 끊김이 악화돼 해제했다. 새 경로는 **MoveIt 전체 JointTrajectory를 한 번 전송하고, 모터 owner 내부에서 실제 경과시간에 해당하는 q와 dq/dt를 동시에 계산**한다. 상태 토픽의 샘플 도착 간격이 목표 갱신 간격을 결정하지 않는다.

ROS2 Jazzy JTC의 [spline 표현](https://control.ros.org/jazzy/doc/ros2_controllers/joint_trajectory_controller/doc/trajectory.html)을 따른다. q/v가 있으면 cubic, q/v/a가 있으면 quintic 다항식을 쓴다. 속도는 같은 다항식의 해석적 미분이다. 원본 waypoint, 좌표 부호, 시간 배율은 변경하지 않는다. q/v 쌍을 다시 기존 33ms 선형 보간에 통과시키지 않는다. 이 부분은 새 경로에서 의도적으로 달라졌다.

## 파일과 흐름

1. `tools/planning_execution.py`: `local_trajectory=true`일 때 기존 물리 FollowJointTrajectory 액션에서 전체 궤적과 고유 ID를 `/planning/trajectory_command`로 전송한다. owner의 준비 확인 전에는 이동을 허용하지 않는다. 가상 JTC에는 이 이동을 보내지 않는다. RViz는 기존처럼 실측 joint state를 표시한다.
2. `tools/hardware_sink.py`: `--local-trajectory`일 때만 새 버퍼를 사용한다. 다항식 구성·극값 검사는 별도 worker에서 수행해 CAN 루프의 ROS callback을 오래 막지 않는다. 해당 ID가 heartbeat로 허용되면 첫 실제 출력 tick을 시간 0으로 잡고, 이후 매 출력 직전에 monotonic time으로 q/v를 계산한다. 해당 모드에서는 `/joint_states`·velocity relay와 집게 목표를 입력으로 사용하지 않는다.
3. `src/rebot_vr_mock/rebot_vr_mock/local_trajectory.py`: 시간·차원·유한값·관절 범위·속도 극값을 검증하고 다항식을 계산한다. 최초 한 tick은 기존 HOLD q/v0를 유지한다. MoveIt TOTG가 생성하는 작은 초기 속도(실측 계획에서 0.0005rad/s)는 그 다음 샘플부터 원본대로 반영한다. 최종 속도는 0이어야 한다.
4. 기존 `HoldSession.send_mit(q,v,kp,kd,feedforward)` 경로로 전송한다. Kp/Kd, 중력보상, 집게 토크·감쇠는 유지한다. 기존 출력 루프 주파수를 변경한 작업은 아니다.

## 적용과 복구

실험 당시 수동 물리 planning 세션에는 다음 두 설정을 함께 적용했으나 지금은 둘 다 제거했다. 둘 중 하나만 활성화하면 액션을 거절한다.

- 기존 owner 실행 인자에 `--local-trajectory` 추가 (`--preserve-planning-support --gravity-compensation` 유지).
- 기존 proxy 실행 인자에 `--ros-args -p local_trajectory:=true` 추가.
- 실패했던 `--trajectory-velocity` 및 `relay_trajectory_velocity`는 사용하지 않는다.
- 원복은 현재 자세 지지를 유지하는 세션 교체 절차로 위 두 설정을 모두 제거한다. torque OFF/reset을 자동으로 보내지 않는다. 실행 중 owner를 중복 실행하면 안 된다.
- 기본값은 둘 다 false이다. VR/Star Arm/LeRobot 명령을 이 기능 때문에 변경하지 않는다. 컨테이너 자동 launch의 기본 실행을 이 실험 모드로 영구 변경하지 않았다.

## 중단 및 결과

HOLD·취소·heartbeat 만료·ID 불일치로 중단된 궤적은 해당 ID로 재개할 수 없다. 마지막 목표각과 지지 토크를 유지하고 속도 목표만 0으로 만든다. 종료도 토크 OFF를 보내지 않는다. 새 궤적의 첫 q는 실측 처짐 값이 아니라 기존 지지 목표와 일치해야 한다. 완료는 계산 시간 경과만으로 성공 처리하지 않고 기존 실측 도달 오차 검사까지 통과해야 한다.

현재 100ms 실측 신선도, 500ms 제어 heartbeat, 기존 CAN watchdog, 도달 오차 조건은 완화하지 않았다. 따라서 다른 원인으로 CAN/ROS 실행이 지연되면 여전히 중단될 수 있다.

## 검증 결과 및 한계 (2026-10-31)

- 관련 검사 102개 통과: 다항식 미분, 불규칙 tick, 상태 토픽 없이 재생, HOLD/취소/heartbeat/ID, 기존 지지·중력보상 경로. 별도 프로세스의 ROS 액션 → 실제 owner 코드 → 가짜 CAN send_mit까지 성공. 실물 움직임 테스트가 아니다.
- 실제 MoveIt에서 0.5 scaling으로 양팔 계획을 생성하되 **Execute하지 않았다**. 각각 8점, 약 0.632초 궤적을 오프라인 재생했다. 두 궤적의 속도와 수치 미분 차이는 최대 약 1.15e-10rad/s.
- 오프라인 100Hz 재생: 평균 간격 약 10.001ms, 최대 좌 10.201ms/우 10.100ms. 계산 시간 평균 좌 16.07µs/우 17.33µs. **실물 CAN 100Hz 보장이나 추종성 개선을 뜻하지 않는다.** CSV는 런타임 `local-replay-left.csv`, `local-replay-right.csv`.
- 전체 pytest는 LeRobot 패키지가 없는 컨테이너에서 `test_lerobot_plugin.py`, `test_lerobot_runtime.py` 수집 실패. 둘을 제외한 검사에서는 418 passed / 11 skipped / 11 failed. 아래는 전체 검사에서 발견한 별도 실패이며, 이 작업에서 임의 수정하지 않았다.
  - `test_measured_start_rejects_missing_stale_shape_or_large_limit_violation`
  - `test_strict_image_writer_propagates_disk_error` (PIL 없음)
  - `test_flat_montage_shows_each_camera_once`, `test_actual_annex_b_packet_decodes`, `test_process_encoder_returns_real_video_and_closes_worker`, `test_native_control_and_video_over_real_tcp` (미디어 의존성)
  - `test_main_exits_and_releases_can_lock_with_active_motors[sigint/session_exit]` (컨테이너 `/workspace` 경로 깊이)
  - `test_new_session_replaces_old_sockets_before_launch` (호스트 전용 runtime 경로)
  - `test_bad_measurements_do_not_seed_or_unlock[large_limit]`
  - `test_renaming_keeps_each_hand_on_its_existing_physical_arm` (테이블 안쪽 15cm 이동 이전 기대값)

오프라인 재현 명령 (모터/ROS 접근 없음):

```bash
PYTHONPATH=src/rebot_vr_mock python3 tools/replay_local_trajectory.py \
  .runtime/planning/local-replay-left.json --hz 100 --output /tmp/local-replay-left.csv
```

JSON 궤적 파일은 현재 세션에서 계획만 생성해 저장한 런타임 자료이므로 저장소 clone만으로 생기지는 않는다. 입력 형식은 replay 도구의 도움말을 참조한다.
