# B601-RS 양팔 VR / MoveIt2 Implementation Plan

> **For agentic workers:** 실행 시 superpowers:executing-plans를 적용해 아래 단계별로 구현한다. 현재 문서는 계획이며 설치·실기 실행 승인이 아니다. 하위 에이전트는 자동으로 사용하지 않는다.

**Goal:** Quest 3 컨트롤러 → MoveIt Servo → B601-RS 양팔 실기 제어와 LeRobot 데이터 기록을 연결한다.

**Architecture:** ROS2 Jazzy의 MoveIt·ros2_control 표준 계층을 중심으로 구성한다. Seeed RS 모델/SDK를 재사용하되 실기 어댑터에서 전체 관절 명령, CAN 소유권, freshness 감시와 RS 집게를 처리한다. 영상 처리는 제어 프로세스와 분리한다.

**Tech Stack:** Ubuntu 24.04 aarch64, ROS2 Jazzy, MoveIt2 Servo, ros2_control JointTrajectoryController, joint_state_topic_hardware_interface, Seeed RS SDK, Quest2ROS2 입력 후보, LeRobot exporter.

**Spec:** [vr-moveit-design.md](vr-moveit-design.md). 설계값과 상태 전이의 기준 문서.

## Global Constraints

- ROS: m/rad/rad·s⁻¹, quaternion xyzw. 데이터 경계에서 단위를 명시적으로 변환한다.
- 기존 LeRobot 콘다 환경과 미커밋 카메라 패치를 덮어쓰지 않는다. ROS는 system Python 기반 전용 workspace/필요한 venv로 관리하며 ABI와 SDK 호환성을 확인한다.
- 어떤 실행 모드에서도 물리 CAN 장치별 명령 소유자는 하나다. 기존 LeRobot teleop, Seeed 원래 액션 서버, 새 어댑터를 동시에 모터 명령자로 실행하지 않는다.
- 설치 버전·모델·SDK commit을 고정한다. main 문서와 Jazzy API 차이는 모의 환경에서 해결한다.
- 카메라 3대와 기존 RGB-D 단위 보정은 별도 수신 프로세스에서 재사용한다.
- 100 Hz 제어, 30 Hz 기록, 0.05 m/s·0.3 rad/s 초기 제한은 검증 목표다. 실측값으로 보고하지 않는다.
- 입력 150 ms / hardware command 100 ms / feedback 100 ms freshness 기준. 복구 후 자동 재시작 금지.

## Review Focus

1. Quest recenter·tracking loss 뒤 큰 좌표 점프: Task 4의 재클러치·역순 패킷 시험.
2. 모터 또는 SDK 캐시가 멈췄는데 ROS stamp만 새로 갱신: Task 3의 feedback freeze 시험.
3. Servo가 멈췄지만 JTC가 마지막 궤적을 계속 실행: Task 3/5의 입력 lease·pause 시험.
4. 두 팔 중 한 팔의 상태만 stale: Task 5의 양팔 pause 시험.
5. 영상 지연·누락으로 관측과 액션이 잘못 결합: Task 6의 의도적 영상 누락·시간 정렬 시험.

## 파일 구성 제안

구현 workspace 경로 제안: `/home/jin/rebot_ros2_ws`. 이번 계획 작성에서는 만들지 않았다. 아래 경로는 모두 해당 workspace의 `src/` 기준이다.

| 패키지/경로 | 책임 |
|---|---|
| `rebot_dual_description/urdf/dual_rs.urdf.xacro` | 공식 RS 모델을 prefix로 구성, 베이스·TCP·mimic 연결 |
| `rebot_dual_description/config/mounts.yaml` | 실측 설치 위치와 TCP 오프셋 |
| `rebot_dual_moveit_config/config/{dual_rs.srdf,kinematics.yaml,joint_limits.yaml}` | 좌우/양팔 그룹, IK, 관절 제한 |
| `rebot_dual_moveit_config/config/{servo_left.yaml,servo_right.yaml,controllers.yaml}` | Servo·JTC·공유 상태 구성 |
| `rebot_rs_bridge/rebot_rs_bridge/{sdk_backend.py,node.py,joint_mapping.py,gripper.py}` | 단일 CAN 소유 드라이버·SDK 호출·단위/부호·집게 |
| `rebot_rs_bridge/config/{hardware.yaml,joint_map.yaml,gripper.yaml}` | 어댑터 식별·모터 매핑·검증된 gains |
| `rebot_vr_teleop/rebot_vr_teleop/{quest_input.py,pose_mapper.py,clutch.py}` | VR 입력 정규화·좌표 변환·클러치 |
| `rebot_control_supervisor/rebot_control_supervisor/{supervisor.py,freshness.py}` | 모드·명령 중재·양팔 pause |
| `rebot_control_supervisor/config/control.yaml` | 주기·속도·freshness 설정 |
| `rebot_lerobot_bridge/rebot_lerobot_bridge/{collector.py,exporter.py}` | 액션·관측 정렬 및 데이터 변환 |
| `rebot_bringup/launch/{mock,hardware,vr_teleop,record}.launch.py` | 모의/실기/VR/기록 실행 진입점 |

패키지 메타데이터, launch tests, 구성 파일은 각 기능 단계에 함께 추가한다. upstream은 고정 commit으로 의존시키고 수정이 필요하면 별도 patch로 기록한다.

## Task 1 — 재현 가능한 환경과 의존성 확정

**Files:** `rebot_bringup/README.md`, workspace `dependencies.repos`, `docs/environment.md`.

**Consumes:** 현재 호스트와 공식 소스. **Produces:** 고정 버전의 Jazzy 모의 환경과 의존성 목록.

- [ ] 현재 `/opt/ros/jazzy`와 다른 overlay, Python 경로, SDK·CAN 식별자, 기존 프로세스를 읽기 전용으로 조사한다.
- [ ] 기존 환경·calibration·CAN 매핑을 백업하고 현 상태를 기록한다. 설치 충돌을 검토한 뒤 승인된 실행 범위에서 누락 패키지만 설치한다.
- [ ] `moveit_servo`, `controller_manager`, `joint_trajectory_controller`, `joint_state_topic_hardware_interface`, RViz2를 ARM64에서 import/launch 검증한다. binary가 없으면 공식 Jazzy 대응 소스를 별도 overlay로 빌드한다.
- [ ] SDK의 grouped MIT 명령·fresh feedback timestamp·gripper·장치 timeout을 소스로 확인한다. 필요한 기능이 없으면 Task 3 진입 전 어댑터 설계를 수정한다.
- [ ] Quest 입력을 로봇 없이 수신하고 valid/sequence/clock 정보를 검사한다. Humble 전용 수신부를 Jazzy에 맞춰 검증한다.
- [ ] 검증: `ros2 pkg prefix moveit_servo`, `ros2 pkg prefix controller_manager`, `ros2 pkg prefix joint_state_topic_hardware_interface`가 선택한 prefix를 출력하고 mock launch가 모터 연결 없이 동작해야 한다.
- [ ] 버전·검증 결과·환경 재생성 절차를 커밋한다.

## Task 2 — 양팔 모델과 모의 제어

**Files:** description / moveit_config / `rebot_bringup/launch/mock.launch.py`; tests `test_model_contract.py`, `test_mock_controllers.launch.py`.

**Consumes:** 공식 RS 모델, 실측 mount/TCP. **Produces:** 좌우 6축 그룹, 집게 1모터씩, `/joint_states`, TF와 공유 scene.

- [ ] 먼저 모델 계약 테스트를 작성한다: 링크·관절 이름 중복 0개, 팔 actuated joints 12개, 좌우 TCP 존재, motor gripper 2개, mimic 손가락에 독립 명령 없음. 수정 전 실패를 확인한다.
- [ ] 공식 모델을 prefix 가능한 xacro로 구성하고 URDF/SRDF, controllers와 Servo 설정을 만든다. 실측값이 없는 상태는 mock만 허용한다.
- [ ] `colcon test --packages-select rebot_dual_description rebot_dual_moveit_config`와 `colcon test-result --verbose`에서 실패 0개 확인.
- [ ] RViz에서 각 관절 +방향, FK, 집게·TCP, 테이블, 좌우 베이스를 확인한다. 기본 SRDF에서 팔 사이 충돌을 무시하지 않도록 검토한다.
- [ ] 명령 중재를 통해 한 팔씩 mock Servo 목표를 보내고 나머지 팔이 정지하는지 확인한다. 설치된 Jazzy에 Pose 입력이 없으면 상대 목표→제한된 Twist로 바꾼다.
- [ ] 모델과 mock 실행 방법을 커밋한다. RViz는 물리 시뮬레이터가 아니라는 점을 문서에 명시한다.

## Task 3 — 실기 어댑터·집게·모드 중재

**Files:** rs_bridge / control_supervisor / hardware launch; tests `test_joint_mapping.py`, `test_backend_watchdog.py`, `test_gripper_equivalence.py`, `test_mode_arbitration.py`.

**Consumes:** ros2_control 하드웨어 command/state 토픽. **Produces:** SDK 관절 목표와 실제 timestamp를 보존한 상태, accepted target 로그, fault 상태.

**Interfaces:** `joint_mapping.to_sdk(names, positions_rad) -> ordered SDK target`, `sdk_backend.read_state() -> names, q, dq, motor_rx_monotonic, faults`, `sdk_backend.write_targets(target)`, `gripper.compute_torque(target, feedback, dt, config) -> torque`, `supervisor.request_mode(mode) -> accepted/reason`.

- [ ] 단위·부호 roundtrip, 순서 변경, NaN, 누락/중복 joint, stale feedback, 두 command source 동시 요청 테스트를 먼저 작성하고 실패 확인.
- [ ] 각 팔 전체 관절 목표를 검증한 뒤 하나의 SDK 명령 사이클로 전달한다. 개별 ROS callback에서 관절별로 불완전 목표를 즉시 적용하지 않는다.
- [ ] command freshness와 source lease를 별도로 검증한다. 150 ms를 넘은 Quest 입력이 JTC의 반복 명령으로 숨겨지면 실패하도록 한다. 100 ms 초과 feedback 또는 command 중단은 설계의 fault 동작으로 처리한다.
- [ ] grip release는 감속 후 hold; PLAN↔TELEOP 변경은 trajectory cancel/정지 확인 후 전환. fault recovery는 명시적 reset을 요구한다.
- [ ] 기존 RS 집게의 설정과 계산을 대조하여 이동/유지 토크 제한을 이식한다. 동일 입력 상태열에 대해 기존 구현과 토크 출력이 일치하는 테스트를 통과시킨다.
- [ ] `colcon test --packages-select rebot_rs_bridge rebot_control_supervisor` 통과 후 한 팔 read-only 조회로 실제 관절 값을 RViz와 비교한다.
- [ ] 제한된 한 팔 동작으로 검증한다. enable 시 자동 home 이동은 하지 않고 측정 위치로 목표를 초기화한다. 명령 중단 시험은 먼저 mock, 다음 실기 순으로 진행한다.
- [ ] 이 단계 결과를 커밋하고 SDK 변경·집게 차이·관절 매핑을 문서화한다.

## Task 4 — Quest 상대 조작

**Files:** vr_teleop / VR launch; tests `test_clutch.py`, `test_pose_mapping.py`, `test_tracking_loss.py`.

**Consumes:** Quest 양손 pose·버튼·tracking·timestamp와 실제 TCP. **Produces:** 좌우 제한된 Servo 목표 및 source freshness.

**Interfaces:** `clutch.engage(controller_pose, measured_tcp)`, `clutch.update(controller_pose, tracking_valid, receive_time) -> target_or_hold`; 재engage 기준은 항상 최신 실제 TCP.

- [ ] 원점에서 제자리 engage 시 목표 변화 0, release 중 목표 진행 0, 재engage 점프 0, 회전축 매핑, invalid quaternion/역순 패킷 거부, recenter 후 재클러치 요구를 테스트한다.
- [ ] Quest 수신부와 pose_mapper를 구현한다. position scale과 좌표 변환은 설정으로 두고 IK는 MoveIt에 맡긴다.
- [ ] 모의 팔로 컨트롤러 이동·회전·양손 분리·집게·recenter·헤드셋 절전/연결 복구를 시험한다.
- [ ] `colcon test --packages-select rebot_vr_teleop` 통과 후 한 팔 실기에 연결한다. 초기 속도 0.05 m/s·0.3 rad/s로 검증하고 반응 시간·목표/실측 오차를 기록한다.
- [ ] VR 조작 설명과 입력 장치 설정을 커밋한다.

## Task 5 — 양팔 통합 및 안정성

**Files:** control_supervisor / dual Servo configs; tests `test_dual_pause.launch.py`, `test_command_lease.launch.py`; `docs/validation.md`.

**Consumes:** 검증된 한 팔 경로 2개. **Produces:** 양팔 동시 제어와 공통 pause, 측정 보고서.

- [ ] 두 팔이 공유 scene을 바라보는지, 한 팔 feedback freeze/충돌 경고가 양팔 pause로 이어지는지 모의 테스트한다.
- [ ] VR 입력이 끊겼는데 JTC가 마지막 목표를 재발행하는 상황을 주입해, 150 ms 임계값과 다음 제어 tick 안에 hold/fault 전환을 확인한다.
- [ ] 모의 팔의 충돌 접근·도달 불가 자세·특이점·관절 한계에서 동작을 검증한다. 경고 로그만 보고 통과시키지 말고 실제 출력 명령을 확인한다.
- [ ] 양팔 실기 30분, 카메라 3대 병행 30분 순으로 검증한다. p50/p95/p99 주기, 입력/상태 age, SDK 송신 지연, CAN 오류, fault 이유를 저장한다.
- [ ] 100 Hz가 지속되지 않으면 최대 지연 원인과 CAN 부하를 확인하고 주기/제한을 다시 설정한다. 제한값을 무작정 늘려 통과시키지 않는다.
- [ ] 측정 결과와 확정 설정을 커밋한다.

## Task 6 — LeRobot 기록 연결

**Files:** lerobot_bridge / record launch; tests `test_alignment.py`, `test_export_roundtrip.py`; `docs/dataset-schema.md`.

**Consumes:** 실제 joint observation, 중재·제한 뒤 accepted command, RGB-D acquisition timestamps/validity, 모드와 fault. **Produces:** 재로딩 검증된 LeRobot episode.

- [ ] synthetic 시간열로 카메라 지연/누락·역순 입력, rad↔degree, 좌우 이름·순서 mapping을 테스트한다.
- [ ] 카메라별 단일 소유 프로세스에서 RGB-D를 수신한다. 기존 depth meter 설정과 범위를 보존하고 ROS 뷰어가 같은 RealSense를 다시 열지 않도록 한다.
- [ ] 기존 LeRobot 버전의 지원 depth 저장 경로를 확인하고 그대로 재사용한다. RGB용 영상 경로에 float depth를 임의로 넣지 않는다.
- [ ] 기록 rate는 30 Hz. 실제 수신 시각·source 시각·유효성·적용 command ID를 보존하고 fault 구간은 학습용 export에서 분리한다. 정상 clutch hold는 보존 가능하게 표시한다.
- [ ] 짧은 집기 episode를 저장→재로딩→프레임과 관절 overlay로 검증한다. exporter는 기존 콘다 환경에서 실행할 수 있고 ROS 프로세스와 ABI를 섞지 않는다.
- [ ] schema·동기화 정책·원시 로그 보관 방법을 커밋한다.

## 후속 확장

1. 고정 장애물 기반 MoveIt 자동 계획과 TELEOP↔PLAN 모드 전환.
2. D555 외부 보정 및 depth→planning scene 장애물. 로봇 자기 점군 제거와 stale scene 처리 포함.
3. 실기와 동일한 관절 명령/state 계약의 Isaac Sim adapter. 지원 GPU·ARM·버전은 그 시점 공식 요구사항으로 별도 검증.
4. VLA inference source. joint-space action은 Servo IK를 반복 적용하지 않고 별도 제한·충돌 검토를 거쳐 동일 command arbiter에 연결.
5. 두 팔이 한 물체를 잡는 상대 자세 제약과 협조 제어. 독립 Servo 두 개만으로 완료했다고 간주하지 않는다.

## 착수 시 필요한 현장 값

양팔 베이스 간 위치·회전, 테이블 높이, 집게 TCP, 장착물 치수, CAN 어댑터 식별 매핑을 Task 1–2에서 확인한다. 자료가 없으면 측정하며, 그동안 mock 단계는 진행 가능하다.

## 문서·복구

단계마다 실제 변경 경로, 변경 이유, 전후 동작, 검증 로그, 복구 방법을 기존 비공개 셋업 레포 문서에 반영한다. 기존 LeRobot 직접 teleop로 복귀할 때는 ROS 실기 드라이버가 CAN 제어를 해제한 것을 확인한다. 실행은 최종적으로 ROS launch 한 명령으로 묶으며 별도 bash 파일을 요구하지 않는다.

## 자체 검토

- 모터 구동과 카메라 처리를 분리했고, ROS와 기존 콘다의 의존성 충돌 경계를 명시했다.
- 입력 상실을 반복 command가 숨기는 경우와 feedback cache의 timestamp 문제를 별도 시험한다.
- 공식 mock ros2_control 설정을 실기 지원으로 오인하지 않았다.
- 양팔 독립 Servo와 협조 제어를 구분했고 충돌 검사에 필요한 실측 mount를 명시했다.
- SDK·Quest Jazzy 호환성·정지 동작은 설치 완료로 가정하지 않고 실기 이전 확인 단계로 배치했다.
