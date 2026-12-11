> **이전 Servo 경로의 기록입니다.** 현재는 사용자 요청으로 중간 Servo 경로를 제거했습니다. [현재 상대 pose → IK 구현](direct-pose-ik.md)을 기준으로 보세요.

# MoveIt Servo 연결 오류 수정 — 2026-10-11

> 이 문서는 해당 커밋의 과거 동작 기록이다. 현재는 Pinocchio IK, 공식 home 시작, collision off, per-arm recoverable Servo stop을 사용한다. 최신값은 [설정 감사](configuration-audit.md)와 [Pinocchio 연결](pinocchio-moveit.md)을 따른다.

Quest 3 컨트롤러로 잠깐 움직인 뒤 멈추는 문제를 조사하면서, 자체 ROS 연결 코드의 오류를 확인했다. 무선 수신 간격 외에 **감속을 FAULT로 승격하는 처리**, **Servo 궤적을 첫 점으로 축소하는 처리**, **마주 보는 두 베이스의 좌표 변환 누락**이 있었다. 이 문서는 해당 코드 수정과 재현 가능한 mock 검증 범위를 기록한다.

## 참고한 공개 구현

- [MoveIt 2.12.4 ServoNode](https://github.com/moveit/moveit2/blob/2.12.4/moveit_ros/moveit_servo/src/servo_node.cpp): 현재 설치된 Jazzy Servo와 같은 버전. ROS Twist 입력 → Servo 계산 → 전체 JointTrajectory 출력 구조를 기준으로 삼았다.
- [MoveIt 2.12.4 common.cpp](https://github.com/moveit/moveit2/blob/2.12.4/moveit_ros/moveit_servo/src/utils/common.cpp): `updateSlidingWindow()`와 `composeTrajectoryMessage()`에서 시간 창, 속도, header와 각 point의 시각 의미를 확인했다. 각 계산 상태의 실행 시각은 생성 시각 + `max_expected_latency`이며 header는 가장 오래된 점의 실행 시각이다. 최신 마지막 내부 sample은 메시지에서 제외된다.
- [MoveIt Servo 공식 설명](https://moveit.picknik.ai/main/doc/examples/realtime_servo/realtime_servo_tutorial.html): 충돌/특이점 근접 시 속도 감속과 정지 구분, Twist 좌표계 및 controller 출력 인터페이스.
- [ZorAttC/franka_vr](https://github.com/ZorAttC/franka_vr/tree/eb902b4c66e43ec8cedc8d5a5b69646ab79e270f), `franka_vr/src/franka_vr_vel.cpp`: Quest → Cartesian 위치/회전 오차 → Twist → Servo의 전체 궤적이라는 구성을 비교했다. 별도 LICENSE가 확인되지 않아 소스를 복사하지 않았고, Franka 전용 설정·속도·설치 지침도 가져오지 않았다.
- [XRoboToolkit geometry.py](https://github.com/XR-Robotics/XRoboToolkit-Teleop-Sample-Python/blob/79e5cb8a56e3455515ce1b476e993c764ec58739/xrobotoolkit_teleop/utils/geometry.py): headset 오른쪽/위/뒤 축을 world 앞/왼쪽/위 축으로 바꾸는 정의를 대조했다. 이 변환 후에도 각 로봇의 장착 방향에 따른 world → base 변환이 필요하다.

SDK나 MoveIt 패키지를 fork/수정하지 않는다. 이 저장소의 `src/rebot_vr_mock` 연결 계층만 변경한다. 실제 모터 드라이버와 기존 LeRobot Conda 환경에는 적용하지 않는다.

## 1. 감속과 정지 구분

경로: `src/rebot_vr_mock/rebot_vr_mock/ros_node.py`, `on_servo_status()`.

변경 전에는 Servo code `(2, 4, 5, 6)`을 모두 FAULT로 처리했다. 따라서 code 4 `DECELERATE_FOR_COLLISION`이 보고되면 감속한 채 움직이거나 물러날 수 없었다. 반대로 INVALID=-1은 FAULT 처리 대상에서 빠져 있었다.

변경 후 정상 0, 특이점 접근/이탈 감속 1/3, 충돌 근접 감속 4는 Servo가 계산한 감속 출력을 사용한다. 특이점 정지 2, 충돌 정지 5, 관절 한계 6, INVALID=-1 및 알 수 없는 값은 FAULT를 유지한다. 나중에 code 0이 도착해도 자동으로 재개하지 않는다.

검증: `tests/test_servo_status.py`는 설치된 `moveit_msgs/ServoStatus` 상수로 실제 callback을 호출한다. 변경 전 3개 실패, 변경 후 9개 통과. 실시간 장애물 삽입 검사는 실제 MoveIt code 5와 양팔 정지를 요구하도록 `tools/check_ros.py`도 수정했다.

## 2. Servo 궤적을 그대로 전달

경로: `ros_node.py`의 `on_raw()`, `forward_servo()`, `tick()`; `control.py`의 `SERVO_LATENCY_S`; `launch/mock.launch.py`.

변경 전에는 `msg.points[0].positions`만 저장하고, 매 tick 측정 관절값에서 ±0.005 rad로 잘라 새 20 ms짜리 한 점 궤적으로 만들었다. 원래 header, 나머지 점, 속도를 모두 버렸다. 실행 중 관찰에서도 Servo 메시지는 9개 점/각 6개 속도를 담고 있었지만 controller 입력은 속도 없는 한 점이었다. 첫 점은 약 40 ms 전 상태여서 이것을 현재 목표로 다시 보내는 것은 원래 Servo 인터페이스와 다르다.

변경 후 모든 점의 joint 이름·위치 범위·미분값 길이/유한성·시간 순서를 검사하고, 유효한 JointTrajectory 전체를 그대로 controller에 전달한다. smoothing 및 속도/가속도 제한은 MoveIt에서 계산한다. 임의의 점별 clipping과 재시각 부여를 제거했다.

시간 검사는 수신 시각으로 갱신하지 않는다. 설정의 `max_expected_latency=0.05`를 launch와 연결 계층이 공유하며, 각 점의 실행 시각에서 이 값을 빼 생성 시각을 판단한다. 새 clutch 이전에 생성한 점이 남아 있는 궤적은 차단하고, 미래에 실행할 점이 없는 궤적도 차단한다. 이 보수적 기준 때문에 clutch 직후 기존 rolling window가 교체될 때까지 대략 0.1초의 대기가 생길 수 있다.

그립 해제, 입력 수신 갱신 200 ms 만료, 피드백/TF 만료, FAULT 시에는 기존 측정 위치 hold 경로를 사용한다. Servo 메시지가 계속 도착하더라도 사람 입력의 유효기간을 연장하지 않는다. 이 즉시 hold는 GenericSystem 모의 환경용이며 실물 감속/브레이크 구현 검증이 아니다.

검증: `tests/test_servo_trajectory.py`에서 전체 메시지 보존, 뒤쪽 점의 잘못된 위치/속도/시간 거부, 그립 해제·입력 만료·재clutch·궤적 만료 후 전달 차단을 검사한다. 변경 전 9개 실패, 변경 후 통과.

## 3. 마주 보는 양팔의 좌표

경로: `mapping.py`의 `parse_packet()`, `controller_in_base()`와 `ros_node.py:on_input()`.

변경 전에는 Quest 축을 ROS 축으로 바꾼 뒤 그 좌표를 두 팔의 base 좌표로 직접 사용했다. 실제 base는 world 기준 yaw -90°/+90°이므로 같은 손동작이 서로 반대 방향의 world 동작으로 해석됐다.

변경 후 Quest 입력의 world 의미를 유지하고 TF의 `world → left/right_base_link`를 적용한 후 clutch의 위치/회전 차이를 계산한다. Twist는 여전히 각 base frame으로 명시해 Servo에 보낸다. 합성 테스트용 `frame=robot`은 기존 local base 의미를 유지한다.

헤드셋에서 정면을 world +X(테이블 안쪽)로 잡는 가정은 유지한다. 이는 축/장착 방향 수정이지 실제 사용자 방위각을 자동 측정하는 공간 보정은 아니다. 실사용 방향감은 Quest 재시험으로 확인해야 한다.

검증: `tests/test_mapping.py`에서 ±90° 장착 모두 Quest 앞으로 4 cm → world +X로 2 cm(위치 scale 0.5), 같은 world 회전축으로 변환되는지 검사한다. `tools/check_continuous.py`는 `frame=webxr` 입력부터 TF world 끝점까지 실제 ROS 경로를 통과시킨다.

## 실행 및 결과

Quest adapter를 멈춘 뒤 mock container에서 실행한다. 합성 입력과 사람 입력을 동시에 발행하지 않는다.

```sh
docker exec rebot-vr-mock bash -c 'source /workspace/install/setup.bash && cd /workspace && python3 -m pytest tests -q && python3 tools/check_continuous.py && python3 tools/check_ros.py'
```

- 단위 검사: 55개 통과.
- 궤적 수정 후 base 입력 30초 양팔 동시 조작: 약 100 Hz, 각 팔 전체 궤적 2,991개, 궤적당 9~10점, 속도 6개 유지. 최대 TCP 추종 오차 약 2.8 mm. 이 작은 왕복 경로에서는 Servo status 0이 유지됐다. `evidence/continuous-servo.json`.
- world 좌표까지 포함한 최종 검사도 30초 통과했다. 양팔 각각 전체 궤적 2,992개, 최대 TCP 오차 왼팔 2.795 mm/오른팔 2.832 mm, 그립 해제 후 drift 약 1.6e-10 rad. `evidence/continuous-servo-world.json`.
- 독립 양팔 이동, 반대팔 정지, 입력 만료 후 hold/자동 재개 차단, 실제 장애물 code 5 보호: `evidence/ros-acceptance.json`.

실제 Quest의 긴 연속 조작 성공은 이 합성 검사로 대체하지 않는다. 앞서 관측한 수신 공백과 앱 focus 상실은 별도 입력 중단 경로이며, 이번 수정에서 router 설정이나 입력 만료 시간을 변경하지 않았다. 실제 모터, 접촉 힘, 카메라 기록, VLA 정책 실행은 검증 대상이 아니다.

Quest adapter 복구 후 35초 관찰에서는 HOLD만 348회 관측됐고 활성화된 grip 입력과 관절 이동은 없었다. 따라서 이번 관찰로 실제 Quest 연속 조작 성공을 판정하지 않았다. 기록은 `evidence/quest-servo-retest.json`이며, 수정된 RViz와 SDK 연결은 사용자 재시험을 위해 실행 상태로 두었다.

후속 시간 처리 수정: USB fixed-offset 비교를 제거하고 XRoboToolkit 기반 UR_ros2의 source 갱신 + PC monotonic watchdog 구조와 200 ms 기본값을 적용했다. 현재 시간 의미와 출처는 [XRoboToolkit 문서](xrobotoolkit.md#시간중단-처리와-제한)를 참조한다. 위의 150 ms 관련 과거 시험 기록은 당시 구현 기준이다.
