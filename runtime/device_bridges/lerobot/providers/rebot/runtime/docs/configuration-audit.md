# 공식 기준 대조 및 정렬 결과

> 2026-10-11 회전 IK 후속 수정: [위치 우선 근사 IK](rotation-ik.md). 아래의 이전 DLS/기준 파일 일치 기록에서 teleop `plugin.cpp`는 이번 수정으로 달라졌다. 원점·관절 범위·입력 좌표 변환은 유지한다.


2026-10-11. 범위는 **이 저장소의 양팔 Quest/RViz mock 경로 전체**다. 기존 LeRobot·카메라·CAN 펌웨어 설정은 실행 경로에 없으며 변경하지 않았다. 이전 Servo 시절 감사는 [보관본](configuration-audit-legacy-servo.md)에 남겼다.

## 기준과 증거

- 모델·MoveIt·ros2_control: [Seeed ROS2 저장소 고정 커밋](https://github.com/Seeed-Projects/reBotArmController_ROS2/tree/7506dc0fc5c2a7787dcb974d89d13f9f49d16d61), [공식 ROS2 안내](https://wiki.seeedstudio.com/rebot_arm_b601_rs_ros2_integration/).
- IK 수식·수렴 파라미터: [Seeed Python IK 원본](https://github.com/Seeed-Projects/reBotArm_control_py/blob/6415d43130d1e143c70dc106096a857ac5556f81/reBotArm_control_py/kinematics/inverse_kinematics.py), [공식 Pinocchio 안내](https://wiki.seeedstudio.com/rebot_arm_b601_rs_pinocchio_meshcat/).
- 입력 ABI/스키마: XRoboToolkit PC-Service v1.0.0 C header, Unity Quest v1.0.1 Controller payload. 로봇별 제어 정책을 제공하는 자료와 구분한다.
- 고정 원본을 다시 다운로드해 URDF·SRDF·설정6개, 총8파일을 비교했다. 출처 주석을 제외한 원본 일치 결과와 SHA-256은 `evidence/official-source-comparison.json`에 있다.

**공식 Seeed 양팔 Quest VR launch는 이 기준에 없다.** 따라서 모델/설정/IK는 해당 공식 구현에 맞추고, 상대좌표 입력·양팔 합성·세션 관리처럼 필요한 연결 코드는 별도로 표시한다. 공식에 대응값이 없는 코드를 'Seeed 공식값'이라고 부르지 않는다.

## 이번에 수정한 차이

| 항목 | 이전 | 현재 | 변경 경로 |
|---|---|---|---|
| 손 위치 배율 | 자체0.5배 | 별도 배율 없는1:1 상대 이동 | `control.py:Clutch` |
| IK 수렴 norm | 자체1e-5 | Seeed `IKParams.tolerance=1e-4` | `plugin.cpp` |
| IK Jacobian | Pinocchio 일반 예제의 Jlog6 보정 결합 | Seeed 방식 LOCAL Jacobian 직접 사용 | `plugin.cpp` |
| IK 벽시계 budget | 자체5ms | 공식 MoveIt YAML timeout50ms를 solver에서 읽음 | `pose_bridge.cpp` |
| arm step/궤적 시간 | 10ms 이동량을20ms 실행 | 둘 다 공유 `command_duration_s=.02` | `pose_bridge.cpp`, `ros_node.py`, `mock.launch.py` |
| gripper 고정 step | 자체0.2mm | 공식 MoveIt max_velocity×궤적 시간 | `ros_node.py` |
| 두 손가락 | joint2를joint1의mimic으로 변경 | 공식처럼 독립 position command 두 개, 동일 목표를 각각 발행 | `model.py`, `ros_node.py` |
| 손가락 feedback | joint1만 선택적으로 저장 | 두 관절 모두 유한성·범위·완전성 검사, HOLD도 각자의 현재 위치 | `ros_node.py` |
| GenericSystem dynamics | 자체 `calculate_dynamics=true` | 공식 xacro처럼 override 제거, velocity 초기값0 | `model.py` |
| ros2_control 설정 | 수동 재작성, gripper joint1만 발행 | 공식 YAML을 읽고 좌/우 이름만 변환 | `moveit_config.py`, `mock.launch.py` |
| OMPL 설정 | 복사만 하고 최소 plugin만 실행 | 공식 request/response adapters와 arm 설정을 실제 로드 | `moveit_config.py` |
| MoveIt controller 설정 | 생략, controller_names 오류 | 공식 controller/action/execution 설정을 prefix 후 로드 | `moveit_config.py` |
| 원본 재획득 | 모델만 fetch | 모델과 사용 설정도 같은 고정 커밋에서 fetch | `tools/fetch_model.py` |

20ms 실행 시간은 공식 VR 값으로 바꿨다는 뜻이 아니다. 서로 모순되던 연결 코드의 시간 단위를 통일한 것이다. IK 예산50ms도 매번50ms를 기다린다는 뜻이 아니며 먼저 수렴하면 즉시 반환한다.

## 관절·모델 전체

아래 경로는 `src/rebot_vr_mock/` 기준이다.

| 항목 | 공식 기준 | 현재 적용 | 판정 |
|---|---|---|---|
| link geometry/inertia/material/mesh | RS URDF | 이름 prefix와 mesh package URI만 변환 | 값 유지 |
| joint origin/axis | RS URDF | 그대로 | 값 유지 |
| joint1 위치 | [-2.8,2.8]rad | 그대로 | 값 유지 |
| joint2,3 위치 | [0,3.14]rad | 그대로 | 값 유지 |
| joint4,5 위치 | [-1.57,1.57]rad | 그대로 | 값 유지 |
| joint6 위치 | [-3.14,3.14]rad | 그대로; continuous로 변경 안 함 | 값 유지 |
| gripper1 위치 | [0,.05]m | 그대로 | 값 유지 |
| gripper2 위치 | [0,.0715]m | 그대로, mimic 제거 | 수정 |
| arm 최대 속도 | MoveIt YAML1rad/s | IK 이동 범위 계산에 사용 | 값 유지 |
| arm 최대 가속도 | MoveIt YAML1rad/s² | 모델/계획 파라미터에 로드 | 아래 적용 범위 참고 |
| gripper 최대 속도/가속도 | MoveIt YAML.2m/s, .5m/s² | 속도는 목표 step에 사용, 가속도는 계획 파라미터 | 적용 범위 구분 |
| URDF velocity/effort | URDF 원본 | 보관; 더 낮은 MoveIt 속도 사용 | 상한 출처 구분 |
| 기본 시작 자세 | SRDF home 전 관절0 | 그대로, 손가락0 | 사용자 요청+공식 |
| 선택 준비 자세 | draw_square `start_point` | 명시적 `seeed_demo`에서만 사용 | 기본 시작에 미적용 |
| TCP | 공식 xacro:gripper_end에0 offset | 같은 geometry, 이름만 `<side>_tcp` | 동등 |
| 단위 | ROS rad/m | rad/m | 그대로 |
| ros2_control 주기 | 공식100Hz |100Hz | 그대로 |
| command/state interface | position / position,velocity | 각 팔8관절 모두 동일 | 수정 완료 |
| JTC allow_nonzero_velocity_at_trajectory_end | 공식true |true | 그대로 |
| joint_states 실제 velocity | 공식 mock에서는 기본 모의 state | calculate_dynamics override 제거 | 실물 속도 센서값 아님 |
| 원래 SRDF collision exclusions | adjacent/never13쌍 | 좌우로 복사, tcp 이름 치환 | 그대로 |
| 좌우 사이 collision exclusion | 공식 단일팔에는 없음 | 추가하지 않음 | 합성 모델 |
| base/table 접촉 exclusion | 공식 단일팔에는 없음 | 고정 베이스와 상판 한 쌍씩만 추가 | 사용자 테이블 배치용 |
| 테이블 | 공식 단일팔에는 없음 |900×900×50mm, 상판Z0 | 사용자 지정 |
| 두 베이스 | 공식 단일팔에는 없음 | (0.25,±.38,0)m, yaw∓π/2 | 사용자 배치+mesh footprint 계산 |

## IK 전체

경로는 `src/rebot_pinocchio_kinematics/src/plugin.cpp`, `pose_bridge.cpp`다.

| 항목 | 공식 기준/비교 대상 | 현재 | 판정 |
|---|---|---|---|
| MoveIt plugin | Seeed ROS2는KDL | Pinocchio MoveIt wrapper | 사용자가 Pinocchio 명시 요청 |
| 해법 | Seeed SDK LOCAL DLS, full SE(3) log error | 같은 방식 | 정렬 |
| max_iter | SDK1000 |1000 | 동일 |
| tolerance | SDK1e-4 |1e-4 | 수정 |
| step_size | SDK.5 |.5 | 동일; 손 위치 배율과 무관 |
| damping | SDK1e-6 |1e-6 | 동일 |
| adaptive damping | max(1,error×10) | 동일 | 동일 |
| active limit epsilon | SDK1e-10 |1e-10 | 동일 |
| negligible dq norm | SDK1e-12 |1e-12 | 동일 |
| backtracking | SDK8번, alpha1부터 절반 | 동일 | 동일 |
| LOCAL Jacobian | SDK는 직접 사용 | Jlog6 추가 보정 제거 | 수정 |
| MoveIt solver timeout | ROS YAML.05s | 실제 query에도.05s | 수정 |
| solver search resolution | ROS YAML.005 | parameter 유지 | 이 연속 solver는 grid search를 하지 않음 |
| position_only_ik | ROS YAMLfalse | full pose | 동일 |
| random retry | SDK 별도 solve_ik_with_retry 제공 | 사용하지 않음 | 연속 pose의 현재 관절 seed를 유지 |
| 모델 분리 | 단일 팔 SDK | 다른 팔을 lock한6DOF reduced model | 양팔 wrapper에 필요 |
| consistency bound | SDK core에는 없음 | MoveIt consistency API 및 속도×20ms | 연결 정책, 공식 SDK 값 아님 |
| approximate result | SDK는 q와success를 별도로 반환 | opt-in teleop query에서 오차가 감소한 bounded q만 반환 | 연결 정책 |
| exact query | 수렴 판단 필요 |1e-4에 수렴해야 성공 | 계획과 부분 진행 구분 |
| quaternion/seed validation | 입력 수치 검사 | quaternion norm1e-3, seed 경계1e-9 여유 후 clamp | wrapper의 수치 검증 |
| callback | MoveIt KinematicsBase 계약 | callback 거부 시 실패 | API 연결 |

## 실제로 적용되는 값과 파일에만 있는 값

- `default_velocity_scaling_factor=.2`, `default_acceleration_scaling_factor=.2`는 공식 **계획 경로용** 값이다. 직접 VR 위치 명령에 자동으로.2배를 곱하는 값이 아니다. 다른 공식 pick/place 예제는1.0배를 사용하므로 이를 로봇의 단일 고정 속도라고 해석하지 않는다.
- arm1rad/s·gripper.2m/s는 **최대 속도 파라미터**다. IK seed와 목표 사이 범위, 그리퍼 목표 step에 쓰인다. 지연된 feedback·반전·JTC 보간을 포함한 실제 속도의 엄밀한 상한을 증명한 것은 아니다.
- 가속도 값은 공식 YAML과 같고 OMPL의 공식 time parameterization adapter에도 전달된다. 하지만 현재 사용자가 요청한 **직접 pose→IK→position-only JTC 경로는 계획 궤적의 가속도 프로파일을 실행하지 않는다.** 따라서 '공식 가속도 제한도 현재 VR에서 모두 적용됐다'고 표현하지 않는다. 이를 적용하려면 별도의 실행 프로파일 변경이 필요하다.
- `allow_trajectory_execution=false`는 유지한다. 사용자가 요청한 직접 조작 경로와 충돌하는 별도 Plan/Execute를 켜지 않는다. 공식 planner 설정은 로드되지만 VR 입력이 planner를 통과하는 것은 아니다.
- 이전 요청대로 mock teleop의 실시간 충돌 정지는 없는 상태다. 공식 planning scene/충돌 geometry와 planning validation adapter는 존재하지만 **VR 명령의 실시간 충돌 검사와 다르다.**

## 공식에 없는 Quest 연결 파라미터

아래는 숨겨진 제조사 값이 아니다. 양팔 Quest 입력을 ROS에 전달하는 데 남아 있는 연결 정책이다. 공식 대응값이 없으므로 임의의 '공식 값'으로 대체하지 않았다.

| 경로 | 항목/값 | 역할/출처 |
|---|---|---|
| `control.py:Clutch` | 위치1:1, 회전1:1 | 임의.5배 제거. 사용자 상대좌표 요청을 그대로 전달 |
| `mapping.py` | XR(x,y,z)→ROS(-z,-x,y) | XR 오른손 좌표와 ROS 축 변환 |
| `ros_node.py` | world→각 base TF | 서로 마주본 양팔의 좌표 변환 |
| `mapping.py` | Quest 정면이 table/world+X라는 가정 | 별도 방위 calibration 없음. 공식 로봇 zero와 다른 문제 |
| `xr_input.py` | grip>0.9, trigger0..1 | 기존 Quest 버튼 매핑. 참고 UR 프로젝트는.95/.8 hysteresis라 동일 설정은 아님 |
| `xr_input.py` | X 활성화, Y reset, release/reclutch | 사용자에게 이미 안내한 조작 방식 |
| `ros_node.py` | trigger0 열림,1 닫힘 | 두 finger에 동일 desired position, 각자의 위치에서 step 계산 |
| `ros_node.py` | 공통 gripper travel0..50mm | 두 공식 URDF 범위의 교집합. pick/place 데모의45mm 열린 자세와 구분 |
| `control.py` | input timeout.2s | 공개 UR_ros2 XR 기본 참고; Seeed VR 설정 아님 |
| `control.py`, `ros_node.py`, `pose_bridge.cpp` | feedback/TF/IK age100ms | 기존 입력 중재 정책 |
| `control.py` | input 미래 허용50ms, source 미래 허용30ms | clock/수신 여유 |
| `ros_node.py` | tick10ms, status100ms | 제어100Hz·상태10Hz |
| launch→IK/supervisor | command_duration20ms | 동일 단위로 통일한 실행 horizon |
| `control.py` | Pose quaternion norm 오차.01 | packet validation |
| `xr_input.py` | Input1/2+focus+Controller payload | Quest 앱의 실제 schema; 손 skeleton은 사용 안 함 |
| `xr_input.py` | Controller status가 있으면1/3만 수용 | 제공되는 tracking 상태 확인 |
| `xr_input.py` | source time은 순서만, PC receipt로 age 계산 | Quest/PC 시계 직접 비교 제거 |
| `xr_sdk.py` | callback 큐64, overflow barrier | 과거 release 이벤트가 사라지는 것을 감지 |
| `xr_sdk.py` | C char32/16352, callback mask | 공식 SDK ABI에 맞춘 형식값 |
| `tools/xrobotoolkit_bridge.py` |5ms polling, 수신 max_queue4,5s 상태 출력 | 호스트 adapter 구현 |
| `web_bridge.py` | ws input queue1, max_size4096 | 입력 backlog 제한 |
| `web_bridge.py` | 인증 timeout5s, service deadline2s, backend age.5s | 연결 상태 확인 |
| `web_bridge.py` | 단일 인증 세션, 재연결 시HOLD | 입력 소유권 관리 |
| `web_bridge.py`, 실행 도구 |8765TLS/8766loopback,4자리PIN | 사용자 요청/이 PC 배포. 비밀값은 저장소에 없음 |
| Docker | ROS_DOMAIN_ID73, test74, localhost discovery | 다른 ROS graph와 분리 |
| Docker | GenericSystem만 허용, GPU만 매핑 | 현재 실물 전 검증 범위 |
| RViz/TF |60fps/TF 상한100Hz | 사용자 반응속도 요청에 따른 표시 수정; 로봇 제어 tuning 아님 |
| `mock.rviz` |world frame, 창1280×800, Orbit1.8m/pitch.75/yawπ | 테이블 표시를 위한 화면 설정 |

## 실행하지 않는 예전 경로

MoveIt Servo의 singularity17/30, joint margin, acceleration filter, TCP P gain/속도 cap은 현재 경로에서 제거돼 있다. 예전 문서의 값을 현재 실행값으로 읽으면 안 된다. `web/index.html`의 브라우저 WebXR 경로도 XRoboToolkit 세션에서는 사용하지 않는다. 그 페이지의 clock ping1s/RTT100ms 기준은 현재 SDK 입력의 지연 제한이 아니다.

`tools/calibrate_quest_clock.py`, `tools/collision_probe`, 검증 도구의 테스트 목표/시간은 production launch가 불러오는 파라미터가 아니다. SDK source clock을 다시 보정하거나 collision probe 설정을 VR에 자동 적용하지 않는다.

## 검증

- 공식8파일 비교: 일치. 생성 URDF geometry/limits/home와 공식 controller 옵션 단위 검사 포함.
- 단위 검사62개, 네 손가락의 feedback 누락/범위/개별HOLD 회귀 검사 포함.
- native Pinocchio82 FK/IK 비교 및 consistency/callback/invalid input 검사 통과.
- 원점 반복 추종, 범위 근처 왕복, 네 손가락 여닫기 결과는 `evidence/home-motion.json`, `evidence/outward-direct-pose.json`, `evidence/gripper-speed.json`에 기록한다.
- 재시작 후 live graph의 202개 파라미터가 공식 설정 및 명시한 연결 값과 일치함을 확인했다. `tools/check_official_runtime.py`로 재검증하며 결과는 `evidence/official-runtime-parameters.json`에 저장한다. 시작 직후 양팔 원점 0도 100개 feedback 샘플로 확인했다. 이 결과는 mock 검증이며 실물 모터/CAN 검증으로 바꿔 말하지 않는다.
