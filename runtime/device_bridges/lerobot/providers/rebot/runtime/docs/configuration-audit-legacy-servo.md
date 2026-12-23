> **이전 Servo 경로의 기록입니다.** 현재는 사용자 요청으로 중간 Servo 경로를 제거했습니다. [현재 상대 pose → IK 구현](direct-pose-ik.md)을 기준으로 보세요.

# 자체 판단으로 추가된 설정 전체 감사

2026-10-11. 조사 범위: 현재 VR/MoveIt 저장소의 model, launch, control, mapping, ROS supervisor, XR SDK/decoder, WebSocket bridge, 실행 도구, RViz, Pinocchio 플러그인. 이전 LeRobot·RealSense·라우터 설정 전체를 재감사한 결과는 아니다. 사용자 요구·공식 출처·프로젝트 자체 선택을 분리했다.

## 수정 완료

1. **시작 자세**: 내가 정한 `(0,1.2,0.9,1.2,0.3,0)` rad가 계속 적용되던 문제. 공식 SRDF home을 읽도록 바꾸고 실제 joint_states에서 양팔 모두 0 확인. 과거 자체 수치는 삭제하고 공식 예제 `seeed_demo`를 별도 선택 항목으로 제공한다.
2. **관절별 동작 제한**: 모든 관절을 0.5/1.0으로 통일했던 자체 제한을 제거. Seeed RS joint_limits 파일의 팔/집게별 수치를 사용한다.
3. **정지 상태 승격**: 단일 팔의 Servo 특이점/관절 한계/IK 실패를 양팔 영구 FAULT로 바꾸던 자체 정책을 수정. 해당 팔을 hold하고 낡은 출력을 폐기하되 정상 Servo 출력으로 회복할 수 있게 했다. 입력 단절과 피드백 이상 처리는 유지한다.
4. **충돌 해제 지속성**: 사용자가 요청한 runtime collision off가 재시작 시 사라지던 문제. mock launch 기본 false로 명시했다.
5. **가짜 작업공간 조건**: 목표 오차 .2m/1rad만으로 도달 불가를 선언하던 자체 조건을 제거했다. 유한성·속도 제한을 유지하고 실제 IK/관절 제한 결과를 따른다.
6. **원점 출발 정지**: generic Cartesian condition threshold가 full-rank인 원점에서도 35.714>30으로 정지시켰다. 임계값이나 시작 각도 변경 대신 bounded Pinocchio IK → 공식 Servo JointJog로 변경. 자세를 전부 맞출 수 없는 관절 하한에서는 명시적 approximate query로 오차를 줄이는 성분만 전달한다.
7. **공식이라고 오해할 수 있는 표현**: Seeed MoveIt은 KDL, Python SDK가 Pinocchio이며 이번 C++ 연결 플러그인은 자체 작성임을 명시했다. 공식 설정 파일을 저장하는 것과 실제 launch에 적용하는 것도 구분했다.

## 출처별 항목 목록

표의 ‘자체’는 반드시 잘못된 값이라는 뜻이 아니라 **공식이나 사용자가 정한 값이 아닌 이 프로젝트 선택**이라는 뜻이다. 실제 장비 검증값으로 사용하면 안 된다.

| 항목 / 값 | 출처 | 경로와 영향 / 이번 처리 |
|---|---|---|
| 900×900×50mm 테이블 | 사용자 지정 | `model.py:TABLE_SIZE`; 유지 |
| 양팔 하단 모서리, 서로 마주봄 | 사용자 지정 | 배치 요구 유지 |
| mount (0.1,±0.38,0), yaw ∓90° | 요구 + 공식 mesh 외곽으로 계산 | `model.py:MOUNTS`; 실측 장착 오차 보정값은 아님 |
| URDF origin/axis/position limits | 공식 Seeed 모델 | 복제 후 prefix만 붙임; 임의 encoder 영점 쓰기 없음 |
| TCP gripper_end에서 offset 0 | 공식 MoveIt RS xacro와 일치 | `model.py`의 tcp_fixed; 실제 도구 보정값은 아님 |
| 공식 home = 6개 모두 0 | 공식 SRDF | 이제 실제 기본 시작값. 기존 자체 자세 제거 |
| `seeed_demo` 준비 자세 | 공식 draw_square_rs.yaml | `(0.15,1.55,1.35,-1.30,0,0.15)` rad. 사용자가 원점 유지를 선택했으므로 일반 시작에 적용하지 않음 |
| gripper 2→1 mimic | 자체 모델 구성 | 공식 demo는 두 prismatic joints 독립 명령. 여기서는 실제 1모터 집게를 모사. 실제 RS 토크 제어가 아님 |
| 양팔 SRDF groups/prefix | 자체 확장 | 공식 단일 arm chain과 exclusion을 좌우 복제 |
| table↔base collision 제외 | 설치 조건 반영 | bolted 접촉만 제외. 다른 table/양팔 충돌 geometry는 삭제하지 않음 |
| 팔/집게 속도·가속도 | 공식 Seeed RS | `moveit_config.py`가 원본 수치 사용. 자체 팔 0.5 cap 제거 |
| IK timeout .05, resolution .005, full pose | 공식 Seeed MoveIt | 원본 재사용; 실제 IK bridge 호출 timeout은 Servo 주기의 절반인 .005초 |
| KDL→Pinocchio 요청 | 사용자 지정 | **연결 플러그인은 자체 구현**. SDK Python 복사/실행이 아님 |
| Pinocchio log6/Jlog6/DLS/integrate | Pinocchio 공식 예제 | `plugin.cpp`, 원본 라이선스 보존 |
| IK step .5, adaptive damping, active bounds/backtracking | Seeed 방식 참고 + 자체 C++ 연결 | 시간 제한·callback·consistency 처리 추가. stock plugin 아님 |
| IK tolerance 1e-5 | 자체 선택 | 공식 예제/Seeed 기본 1e-4보다 엄격. 작은 Servo step도 계산하기 위한 값; 시험값이지 사용자 선택 아님 |
| 최대 IK 1000회, damping 1e-6 | 공식 예제/Seeed와 일치 | 실제 deadline이 먼저 적용됨 |
| gripper start 0 | 공식 initial_positions와 일치 | 기존 .025m 자체 시작값 제거 |
| 100Hz ros2_control, JTC position/velocity | 공식 Seeed 설정과 일치 | 동일 구현을 양팔로 확장 |
| Servo publish_period .01초 | MoveIt 2.12.4 기본 | 유지 |
| speed_units, position+velocity trajectory | 공식 Servo 지원 설정 중 선택 | 공식 API. Seeed 별도 VR 설정이 있는 것은 아님 |
| AccelerationLimitedPlugin | MoveIt 공식 플러그인 중 자체 선택 | 기본은 Butterworth. joint acceleration 제한을 사용하는 필터로 명시 |
| Servo latency .05초 | 자체 선택 | MoveIt 기본 .1초와 다름. `control.py:SERVO_LATENCY_S`와 launch 공유, stale 판정에 연결됨 |
| incoming_command_timeout .1초 | MoveIt 기본 | 유지 |
| Servo Cartesian singularity 17/30 | MoveIt 기본값 | JointJog 경로에서는 적용되지 않음. 대신 IK damping·공식 관절 속도로 계산한 consistency bounds·Servo 관절 제한/가감속 사용. upstream 알고리즘/수치 미수정 |
| joint_limit_margin .05rad | 자체 선택 | MoveIt 기본 .1과 다름. 숨겨진 제조사 값 아님; 이번 감사에서 임의 재튜닝하지 않음 |
| 충돌 체크 false | 사용자 요청 | mock만 해당. 실물 허용 설정으로 간주 금지 |
| collision check 25Hz | 자체 선택 | MoveIt 기본10Hz. 현재 검사 off이므로 동작에 영향 없음 |
| self 근접 .005m | 자체 선택/mesh 거리 측정 | MoveIt 기본 .01m. 9mm 구조 간격 때문에 정한 값; 실물 안전거리 아님. 현재 off |
| scene 근접 .02m | MoveIt 기본 | 현재 검사 off |
| OMPL 최소 플러그인만 사용 | 자체 구현 범위 축소 | 공식 request/response adapters·전체 controller 설정과 다름. copied ompl YAML은 현재 미사용 |
| allow_trajectory_execution=false | 자체 mock 모드 분리 | MoveIt 계획 실행을 켠 공식 demo와 다름. supervisor만 JTC 발행. PLAN 미구현 |
| 위치 scale .5 | 자체 최초 설계값 | `control.py:Clutch`; 손 10cm→팔 목표5cm. 공식 Seeed 값 아님; 이번에 다른 배율로 임의 변경하지 않음 |
| 회전 scale 1 | 자체 조작 방식 | 상대 quaternion 회전 그대로 적용 |
| XR→ROS 축 변환 | XRoboToolkit geometry 대조 | `mapping.py:XR_TO_ROBOT`; 이후 mounted base TF 적용 |
| Quest 정면 = table/world +X | **미보정 공간 가정** | 실제 사용자 방위 자동 calibration 없음. 방향이 이상하면 이 가정부터 확인해야 함 |
| P gain4, TCP .05m/s/.3rad/s | 자체 최초 설계값 | `mapping.py:target_twist`; 공식 B601 조정값 아님. 낮은 속도/추종 지연에 영향 |
| TCP 오차 .2m/1rad 초과 거부 | 잘못된 자체 기구학 판정 | **제거**. 큰 유한 목표도 속도 제한을 적용하고 IK/Servo에 맡김 |
| 관절·TF·Servo freshness .1초 | 자체 감시 조건 | `control.py`, `ros_node.py`; CPU/DDS 지연에도 정지 가능 |
| source 미래 허용 .03/.05초 | 자체 시각 오차 여유 | 데이터 신선도 검사 용도; clock calibration 측정값 아님 |
| 입력 watchdog .2초 | UR_ros2 공개 구현의 기본 참고 | `INPUT_TIMEOUT_S`; Seeed 공식값 아님. source 순서 + PC monotonic receipt 감시 |
| SDK source clock 보정 제거 | 공개 구현 + 수신 검증 | Quest-PC wallclock 차이로 오판하던 문제 수정. source time은 순서 판정용 |
| clutch 이전 전체 trajectory 거부 | 자체 입력 중재 정책 | `forward_servo`; 약 .1초 재클러치 대기가 생길 수 있음 |
| hold 20ms 1점 궤적 | 자체 mock 구현 | 실물 감속/브레이크 알고리즘으로 검증한 적 없음 |
| trigger→집게 .05×(1-trigger) | 자체 매핑 + URDF 최대폭 | trigger1 닫힘. tick당 .0002m 제한도 자체 선택 |
| X 활성화/Y reset/grip>0.9 | 자체 버튼 매핑 | XRoboToolkit이 강제한 로봇 동작 아님. 앱의 Controller payload만 읽음 |
| 앱 Input1/2 모두 허용 | Quest1.0.1 실제 schema 관찰 반영 | Input2에서도 Controller payload 존재 확인. 손 skeleton을 로봇 입력으로 대체하지 않음 |
| per-controller tracking confidence 부재 | 상류 앱 제약 | focus와 stream 유효성만으로 완전한 tracking 신뢰도를 보장하지 못함 |
| SDK ctypes callback 구조 | 공식 SDK header | `xr_sdk.py`; C 구조 크기/이벤트 비트 대조 |
| callback queue64·overflow barrier | 자체 수신 설계 | overflow시 유효 입력 폐기/재활성 요구. 무제한 queue 아님 |
| loopback WS→TLS proxy→ROS bridge | 자체 배포 연결 | XRoboToolkit 공식 ROS2 adapter를 그대로 쓰는 구조 아님 |
| PIN 네 자리 | 사용자 요청 | 값은 repo에 미보관. 인증/TLS/단일 controller 세션 정책은 자체 |
| WS max queue1·SDK loop5ms·상태fresh .5초 | 자체 통신 설정 | backlog와 모의 backend 확인. 제조사 실시간 보장값 아님 |
| reconnect HOLD, 손실 뒤 release/reclutch | 자체 입력 중재 정책 | 자동 재활성 방지. Servo의 기구학적 stop과 구분 |
| Unknown Servo 상태/invalid feedback는 양팔 FAULT | 자체 보수적 mock 정책 | 알려진 recoverable Servo stop만 per-arm으로 수정 |
| Docker GenericSystem 2개, 장치 미노출 | 사용자 실물 전 범위 + 자체 격리 | physical backend 거부. 기존 Conda와 CAN 미사용 |
| ROS_DOMAIN_ID73/localhost discovery | 자체 런타임 격리 | 다른 ROS graph와 분리하기 위한 값 |
| RViz world·카메라 각도·1280×800 창 | 자체 표시 설정 | robot origin과 무관. OS 화면 해상도 변경 아님. 감사 중 추가 변경 없음 |

## 제어 경로 변경의 의미와 남은 경계

- 공식 home은 full-rank이지만 혼합 단위 Jacobian condition이 35.714다. 기존 Cartesian Servo는 기본 hard30을 넘으면 IK가 성공해도 정지했다. 이제 native Pinocchio 플러그인이 bounded joint step을 계산하고 공식 JointJog API로 전달한다. **Cartesian singularity guard가 유지된다고 표현하면 잘못**이다. 임계값을 임의로 높인 것이 아니라 기구학과 속도 처리를 분담한 경로 변경이다.
- `jog_bridge.cpp`의 10ms step·5ms IK budget·100ms source/state freshness는 기존 Servo/supervisor와 맞췄다. step당 bounds는 공식 joint max_velocity × 10ms로 계산한다. TCP norm cap은 기존 .05m/s·.3rad/s를 동일하게 검사한다. 독립적인 새로운 최대 속도를 만들지 않았다.
- approximate query는 관절/consistency bounds 안에서 SE(3) 오차를 줄인 경우만 반환한다. 위치와 회전을 모두 최적화하지만 도달 불가능한 성분은 남는다. exact planning query는 이 근사 결과를 성공으로 받지 않는다. 두 팔은 따로 처리하고, 이상 입력·낡은 상태는 zero command로 처리한다.
- 이 변경은 GenericSystem 전용이며 physical robot description을 거부한다. 실물 제어·동역학·토크·충돌 안전을 검증한 결과가 아니다. mock 충돌 off는 사용자 요청을 유지한 것이며 실물 기본 설정이 아니다.
- 위치 배율, P gain, freshness, world 정면 가정 등 위 표의 자체 선택은 여전히 존재한다. 출처를 밝히고 유지했으며 제조사 검증값으로 이름만 바꾸지 않았다.
- `moveit_controllers`/OMPL 일부 설정 생략과 `allow_trajectory_execution=false` 때문에 GUI Plan/Execute는 제공하지 않는다. 현재는 100Hz Servo teleop다.

## 검증 기록

현재 원점 출발 결과는 [Pinocchio 문서](pinocchio-moveit.md)와 `evidence/home-motion.json`, 좌우 분리·입력 손실 결과는 `evidence/ros-acceptance.json`에 기록한다. 과거 비특이 자세의 `continuous-servo-world.json`은 원점 검증 근거가 아니다. 원점 초기값은 항상 0이며 준비 자세로 자동 이동하는 단계가 없다.
