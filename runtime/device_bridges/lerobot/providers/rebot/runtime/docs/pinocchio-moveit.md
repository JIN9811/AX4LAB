> **이전 Servo 경로의 기록입니다.** 현재는 사용자 요청으로 중간 Servo 경로를 제거했습니다. [현재 상대 pose → IK 구현](direct-pose-ik.md)을 기준으로 보세요.

# MoveIt Pinocchio 연결 및 공식 설정 대조

2026-10-11. 범위는 `rebot-vr-moveit`의 GenericSystem 모의 환경이다. CAN, 실물 모터 영점, LeRobot Conda 환경은 변경하지 않았다.

## 공식 구현과 이번에 작성한 부분

- [Seeed ROS2 위키](https://wiki.seeedstudio.com/rebot_arm_b601_rs_ros2_integration/)의 MoveIt 패키지는 `rebotarm_moveit_config`이다.
- [공식 kinematics.yaml](https://github.com/Seeed-Projects/reBotArmController_ROS2/blob/7506dc0fc5c2a7787dcb974d89d13f9f49d16d61/src/rebotarm_moveit_config/config/kinematics.yaml)은 **KDL**을 사용한다. resolution 0.005, timeout 0.05초, position_only_ik=false다.
- [Seeed Pinocchio 위키](https://wiki.seeedstudio.com/rebot_arm_b601_rs_pinocchio_meshcat/)의 [Python IK](https://github.com/Seeed-Projects/reBotArm_control_py/blob/6415d43130d1e143c70dc106096a857ac5556f81/reBotArm_control_py/kinematics/inverse_kinematics.py)는 별도 SDK이다. 이것이 공식 MoveIt 플러그인으로 이미 연결되어 있는 것은 아니다.
- 이번 `src/rebot_pinocchio_kinematics`는 **이 프로젝트에서 작성한 MoveIt 연결 플러그인**이다. 완성된 Seeed 플러그인을 가져온 것이라고 표현하면 잘못이다.
- 수학 계산은 [Pinocchio 4.1.0 공식 IK 예제](https://github.com/stack-of-tasks/pinocchio/blob/v4.1.0/examples/inverse-kinematics.cpp)의 SE(3) log6, LOCAL Jacobian, Jlog6, damped least squares, integrate를 따른다. 원본 BSD-2-Clause 고지를 `PINOCCHIO-LICENSE`에 보관한다. Seeed의 활동 관절 제한·backtracking 방식도 대조했다. Python 모터 제어기를 ROS loop에 끼워 넣지 않는다.

## 변경 경로와 전후 차이

| 경로 | 이전 | 변경 후 |
|---|---|---|
| `src/rebot_vr_mock/rebot_vr_mock/model.py` | 자체 각도 `(0,1.2,0.9,1.2,0.3,0)`로 시작 | 공식 `single_rs.srdf`의 `home`을 읽어 시작. 양팔 6관절 모두 0. 집게 초기값도 공식처럼 0 |
| 같은 파일 | 자체 자세를 `ready`로 노출 | 과거 자체 자세 삭제. 공식 draw_square_rs.yaml의 준비 자세만 `seeed_demo`로 선택 가능 |
| `config/seeed/kinematics.yaml` | launch 안에 KDL 설정 일부 재작성 | 원본 설정 보관. 이름을 양팔에 맞춰 복제하고 solver만 Pinocchio 플러그인으로 변경 |
| `config/seeed/joint_limits_rs.yaml`, `moveit_config.py` | 모든 팔/집게 속도 0.5, 가속도 1.0 | 공식 팔 1.0 rad/s·1.0 rad/s², 집게 0.2 m/s·0.5 m/s². 별도의 0.5 cap 삭제 |
| `src/rebot_pinocchio_kinematics/src/plugin.cpp` | 없음 | MoveIt KinematicsBase 구현. 전체 URDF에서 해당 팔 외 관절을 잠근 reduced model; base→TCP 변환과 관절 순서 보존 |
| `launch/mock.launch.py` | KDL | MoveIt·양팔 Servo·RViz가 같은 Pinocchio solver 설정 사용 |
| 같은 파일 | 재시작하면 충돌 검사 다시 켜짐 | 사용자 요청에 따라 mock의 `check_collisions` 기본 false. 명시적 ROS launch 인자로 true 가능 |
| `ros_node.py:on_servo_status/forward_servo` | Servo 정지/IK 실패가 양팔 FAULT에 잠김 | 알려진 정지 -1/2/5/6은 해당 팔 출력 보류·기존 출력 폐기. 정상 상태와 새 출력이 돌아오면 재평가. 알 수 없는 상태/피드백 이상은 FAULT 유지 |
| `mapping.py:target_twist` | .2m/1rad 초과 목표를 자체적으로 도달 불가 선언 | 조건 삭제, 속도 norm 제한 유지. IK/Servo가 실제 도달 가능성 판단 |
| `Dockerfile` | Pinocchio 없음 | ROS Jazzy Pinocchio 4.1.0 패키지 추가. 호스트 Conda 미변경 |

공식 설정의 `ros2_controllers_rs.yaml`, `ompl_planning.yaml`도 비교 자료로 보관했다. **현재 launch가 두 파일을 직접 읽는 것은 아니다.** ros2_control의 100Hz·position command·position/velocity state·JTC 구조는 일치하지만 양팔 prefix와 gripper mimic은 이 프로젝트에서 구성한다. OMPL 전체 설정과 MoveIt trajectory execution은 아직 공식 demo와 같지 않다. 이는 감사 문서에 별도 표시한다.

## 원점 0에서 정지했던 두 원인

공식 home에서 Jacobian singular values는 약 `[1.84576,1.45866,1,.17995,.06811,.05168]`이고 rank는 6이다. 완전히 특이한 자세는 아니지만 condition number 35.714는 generic MoveIt hard-stop 30을 넘는다. [MoveIt 2.12.4의 Cartesian 처리](https://github.com/moveit/moveit2/blob/2.12.4/moveit_ros/moveit_servo/src/utils/command.cpp)는 IK 호출 **후에도** 별도의 singularity scaling을 적용한다. 그래서 Pinocchio만 바꿔도 이 정지는 남았다.

또 joint2/3가 하한 0에서 시작한다. 컨트롤러의 임의 위치·회전 변화 중에는 두 관절이 음수가 되어야 정확히 실현되는 목표가 있다. 기존 solver가 full-pose exact 해만 인정하면 이 입력은 INVALID가 된다. 원점에서 가능한 FK 목표 20개는 5ms 안에 풀렸지만 기존 실제 텔레옵 회귀 검사에서는 왼팔 이동량 0으로 실패했다.

시작 각도나 관절 한계를 바꾸지 않고 **IK를 계산하는 단계와 Servo의 관절 속도 처리를 분리**했다.

```text
Quest 상대 pose → bounded TCP twist (supervisor)
  → pinocchio_jog_bridge: measured q, current FK + twist × 10ms
  → MoveIt KinematicsBase/PinocchioIK: bounded joint step
  → control_msgs/JointJog
  → MoveIt Servo: velocity/position checks + smoothing + optional collision checks
  → supervisor → mock JointTrajectoryController
```

[공식 MoveIt Servo 문서](https://moveit.picknik.ai/main/doc/examples/realtime_servo/realtime_servo_tutorial.html)의 JointJog ROS 입력을 사용한다. [UR_ros2의 teleop 구현](https://github.com/jiaxuan0lin0/UR_ros2/blob/c788c92b0adaca7eadf5b3129500b3a9ff9945c7/src/teleop/teleop.py)은 외부 Pinocchio/DLS에서 bounded joint velocity를 계산해 로봇 속도 입력으로 보내는 구조의 비교 자료다. 그 프로젝트의 UR 전용 임계값·RTDE 제어 코드를 이식하지 않았다. 이번 bridge와 MoveIt 플러그인은 이 저장소에서 작성한 연결 코드다.

### 추가 패치 경로와 계약

- `src/rebot_pinocchio_kinematics/src/jog_bridge.cpp`: 신규 mock 전용 ROS 노드. `/joint_states`와 양팔 `/delta_twist_cmds`를 읽고 각 `/delta_joint_cmds`에 발행한다. source/state age 100ms와 frame/유한성/이름/관절 범위를 검사한다. IK에 5ms budget, consistency limit은 공식 `max_velocity × .01s`를 전달한다. 실패·잘못된 입력은 zero velocity. 입력 타임스탬프를 현재 시각으로 덮어쓰지 않는다. 노드 종료는 launch 전체 종료로 연결한다.
- `src/rebot_pinocchio_kinematics/src/plugin.cpp`: `return_approximate_solution=true`일 때만, 초기보다 SE(3) 오차를 줄인 bounded 후보를 반환한다. 범위/consistency/callback 검사는 그대로 적용한다. 일반 MoveIt planning query는 exact가 기본이며 partial 결과를 성공으로 받지 않는다. seed random restart는 없다.
- `src/rebot_vr_mock/rebot_vr_mock/ros_node.py`: Servo command type을 TWIST에서 `ServoCommandType.Request.JOINT_JOG`로 변경한다. supervisor의 TCP twist는 이제 IK bridge가 소비한다. JTC 최종 발행자는 계속 supervisor 하나다.
- `src/rebot_vr_mock/launch/mock.launch.py`: IK bridge를 common robot/kinematics/limits로 로드하고 Servo에 별도 joint command topic을 지정한다. unused Cartesian topic에는 supervisor가 발행하지 않는다. 기본 startup은 `home` 그대로다.

**JointJog에는 기존 Cartesian condition-number 정지 판정이 적용되지 않는다.** 이것을 유지했다고 주장하지 않는다. 대신 damped IK, 단계당 관절 이동 한계, Servo의 관절 위치·속도 검사와 가감속을 사용한다. 관절 한계와 실제 특이 자세에서 모든 방향이 가능해지는 것은 아니다. 근사 목표는 위치/회전 오차를 남길 수 있으며, 제약 방향에서는 조작에 비해 TCP가 덜 움직일 수 있다. upstream Servo의 소스나 17/30 수치는 수정하지 않았다.

고정 베이스 6개 1-DOF 체인만 지원한다. base→TCP FK와 관절 순서를 MoveIt 모델과 대조한다. Pinocchio Data는 호출별로 분리한다. SE(3) log6, LOCAL Jacobian, Jlog6와 DLS를 쓰며 수렴 기준 1e-5, 최대 1000회, damping 1e-6, step .5, backtracking 8회는 공식 예제/Seeed 방식을 대조한 프로젝트 선택이다. 이 수치 모두가 제조사 기본값이라는 뜻은 아니다.

## 검증

- `evidence/pinocchio-plugin.txt`: 단위 검사 71개, Pinocchio/MoveIt FK·IK 82개(그중 원점 seed에서 가능한 주변 목표 20개), approximate bounded progress·exact query 구분·callback 거부·consistency·NaN·범위·quaternion·timeout 검사.
- `evidence/ros-acceptance.json`: home0에서 왼팔/오른팔 각각 약 .17rad 변화, 비조작 팔 0, 입력 단절 후 drift 약 1e-12rad, 재연결한 held grip만으로 자동 재개하지 않음. 사용자가 요청한 collision-off 동작도 실제 planning scene 장애물로 확인했다.
- `evidence/home-motion.json`: 기본 원점에서 양팔을 동시에 조작하는 별도 회귀 검사. 독립적인 MoveIt FK로 목표를 만들고 VR 입력→IK→Servo→JTC 전체 경로의 TCP/회전 오차와 반복 움직임을 측정한다. 38초 중 30초 반복 조작에서 Servo status 0이 양팔 각각 380회, 전체 궤적 7,635개, 최대 추종 위치 오차 약 3.29mm, 최종 위치 오차 약 .35mm, grip 해제 후 drift 0이었다. 최신 수치는 이 JSON을 기준으로 한다.
- 모든 결과는 GenericSystem 모의 관절 기준이다. 물리 모터 zero calibration, 실제 토크·접촉·충돌 안전 또는 장시간 실제 Quest 조작을 검증한 결과가 아니다.

### 재현

`source install/setup.bash` 후, 별도 mock domain에서 `ros2 launch rebot_vr_mock mock.launch.py rviz:=false`를 실행한다. 기본 initial_state는 home이다. fresh graph에서 `python3 tools/check_home_motion.py`를 실행한다. `tools/check_ros.py --collisions-disabled`는 좌우 독립성·입력 손실 검사다. 사람의 Quest adapter와 합성 입력을 같은 graph에서 동시에 실행하지 않는다.

solver 검사: `ros2 run rebot_pinocchio_kinematics check_pinocchio URDF SRDF`. `model.build_model()`의 생성 URDF/SRDF를 전달한다. 기본 `tools/mock.py check`는 unit·table scene·시작 home 확인만 하며, 사용자가 조작한 뒤에는 home 검사가 실패하는 것이 맞다.

### 이전 기록과 시험 중 발견 사항

`evidence/continuous-servo-world.json`은 과거 비특이 자세에서 수행한 Cartesian Servo 30초 결과다. 원점 출발 성공의 근거로 사용하지 않는다. 당시 별도 반복 검사 한 번은 입력 lease가 blocked되어 실패했으며 정확한 송신 공백은 기록되지 않았다. 뒤의 재시험에서는 최대 publisher gap 104ms로 통과했다. timeout을 늘려 이 현상을 숨기지 않았다.

새 home 회귀 스크립트의 첫 두 실행은 reset이 입력 lease를 지운 다음 release packet 없이 바로 grip을 보낸 시험 절차 오류로 blocked되었다. 실제 adapter/사용자 절차와 맞게 reset 후 release→grip 순서를 넣었다. 제품의 입력 손실 정책을 완화한 수정이 아니다.

### 최종 실행 상태

사용자 RViz 컨테이너를 공식 home0으로 재시작하고 100개 joint-state 표본을 확인했다. Quest SDK→인증 WebSocket 연결을 복구했으며 `/vr/status`는 HOLD, 양팔 Servo 0이다. 확인 시점에는 Quest controller frame 대기 상태였다. 사용자의 실제 헤드셋 조작을 대신했다고 주장하지 않는다. 별도 코드 검토에서 새 bridge/approximate IK에 추가 수정이 필요한 항목은 발견되지 않았다.
