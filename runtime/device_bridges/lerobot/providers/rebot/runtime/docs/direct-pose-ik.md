# 기본 상대 pose → IK → 관절 위치 명령

2026-10-11. 사용자 요청: 중간 속도 변환/예측/필터를 빼고 기본 상대좌표 IK만 사용한다. GenericSystem mock 전용이며 실물 CAN이나 LeRobot 환경은 변경하지 않았다.

## 왜 바꿨는가

이전 경로는 상대 pose → TCP 속도 → bounded IK → JointJog 속도 → MoveIt Servo 예측 궤적/감속 필터 → JTC였다. 실제 Quest 사용 중 `/left/servo_raw`의 joint2가 `-0.006531545754714307 rad`로 출력됐다. 공식 하한은 0인데 Servo 내부 예측 궤적에 이 값이 반복해서 남았고, supervisor는 이를 양팔 FAULT로 승격했다. 오류 reset만으로 회복되지 않는 것을 확인했다. 따라서 '베이스 축 제한을 넓혀 해결'할 문제가 아니었다. 필터/내부 예측에서 어떤 연산이 최초 음수 값을 만든 것인지는 별도로 확정하지 않았다.

사용자가 기본 경로로 정리하라고 요청해 이 중간 단계를 제거했다. 기존 성공했던 짧은 합성 시험이 실제 모든 방향의 Quest 동작을 보장하지 않았음을 명시한다.

## 현재 경로

```
Quest pose
 → grip 시점 기준 상대 이동·회전 + 당시 측정 TCP
 → /left|right/target_pose (PoseStamped, arm base 기준)
 → MoveIt KinematicsBase / PinocchioIK
 → /left|right/ik_targets (JointState, 관절 위치)
 → supervisor
 → JointTrajectoryController (위치만 있는 20ms 목표 한 점)
 → GenericSystem / joint_states / RViz
```

OMPL 계획 실행도, MoveIt Servo JointJog도 사용하지 않는다. MoveIt robot model, planning scene 표시, Pinocchio IK 플러그인과 ros2_control JTC는 유지한다. JTC의 기본 위치 보간 외 추가 예측 궤적·가감속 필터는 없다.

## 경로별 변경

| 파일 | 변경 전 | 현재 |
|---|---|---|
| `src/rebot_pinocchio_kinematics/src/pose_bridge.cpp` | `jog_bridge.cpp`: twist를 적분해 작은 pose 계산, 해를 velocity로 재변환 | 상대 pose 목표를 그대로 `searchPositionIK`에 전달. 측정 관절값을 seed로 사용하고 관절 위치를 반환 |
| `src/rebot_vr_mock/rebot_vr_mock/ros_node.py` | `target_twist`, Servo raw 궤적/상태 판정, 예측 시각 계산 | PoseStamped 발행, JointState 결과의 이름/범위/시각 검사 후 위치 명령 |
| `src/rebot_vr_mock/launch/mock.launch.py` | 좌우 Servo 노드, JointJog topic, 별도 smoothing 설정 | 좌우 Servo 노드와 설정 제거, `pinocchio_pose_bridge`만 실행 |
| `mapping.py`, `control.py` | TCP P gain·속도 변환·Servo latency 상수 | 사용하지 않는 경로와 상수 제거 |
| `tests/test_pose_targets.py` | Servo 궤적 관련 검사 | direct IK 결과·관절 범위·낡은 출력·release·재클러치·한쪽 거부 후 회복 검사 |

## 유지한 기본 조건

- 공식 home0, URDF 관절 origin/axis/범위는 바꾸지 않는다. 베이스 joint1은 ±2.8rad, joint2/3는 0~3.14rad.
- grip 시점 기준 상대 이동·회전은1:1이다. 공식 정렬 작업에서 임의 이동 배율.5를 제거했다. 별도 축 보정·시작 각도·위치 offset을 추가하지 않았다.
- IK는 공식 관절 속도 × 실행 시간20ms만큼의 consistency 범위 안에서 다음 위치를 계산한다. step 상한은1rad/s인 arm joint에서.02rad다. 이전에는10ms를 사용해 실행 시간보다 작은 이동량만 허용했다([수정 이유](arm-speed.md)). 기본 관절 위치 한계와 유한성 검사를 유지한다. 추가 Cartesian 속도/P 필터는 없다.
- exact query와 opt-in approximate query의 구분은 유지한다. 실시간 loop는 범위 안에서 목표 오차를 줄이는 해를 사용한다. 불가능한 목표를 완벽히 달성했다는 뜻은 아니다.
- grip 해제·입력 만료 시 현재 관절 위치를 유지한다. 새 입력/feedback/IK source timestamp 검사와 재클러치 조건을 유지한다.
- 한쪽 IK가 해를 못 주면 해당 팔만 현재 위치에 머문다. 다음 유효 결과로 회복하며, 한쪽 IK 실패를 양팔 영구 FAULT로 승격하지 않는다. 실제 관절 feedback 이상은 별도 오류다.
- 사용자 요청에 따라 mock 동작 경로의 충돌 검사는 없다. 공식 가속도 값은 모델에 남지만 제거한 Servo의 acceleration smoothing을 현재 보장한다고 표현하면 안 된다. 이 경로는 실물 실행 검증이 아니다.

## 집게

검지 trigger0 → .05m 열림, trigger1 → 0 닫힘 매핑은 그대로다. 따라서 트리거를 놓은 상태에서 grip 조작을 활성화하면 집게는 열린다. 사용자가 보고한 '벌어지기만 함'은 전체 FAULT 중이라 추가 확인을 못한 상태였으므로, 입력 값을 임의로 뒤집거나 새 버튼/자동 latch 규칙을 만들지 않았다. 기본 매핑의 열림·닫힘을 모의 테스트로 검사한다.

## 검사

- `tests/`: direct result의 source age, 관절 하한 위반 거부 후 회복, 입력 상실/재클러치 및 기존 XR decoder 등.
- `tools/check_home_motion.py`: 원점0 → 양팔 FK 기반 목표, 30초 왕복 포함38초, release hold.
- `tools/check_outward.py`: world 기준 양팔 바깥/안쪽 반복, 실제 JTC 출력의 관절 한계 전수 검사, trigger0 열림 후 trigger1 닫힘. 준비 자세나 관절 범위를 넓히지 않는다.

최종 숫자는 `evidence/home-motion.json`과 `evidence/outward-direct-pose.json`에 기록한다. 과거 Servo 검증 JSON/문서는 이전 구조의 기록이며 현재 구현의 근거로 혼용하지 않는다.

### 확인된 결과

다음은 직접 pose 경로 최초 버전의 검증 기록이다. 공식 정렬 후의 최신 검증과 파라미터는 [전체 대조 문서](configuration-audit.md)를 따른다. 최초 단위 검사55개 통과. 원점 출발38초 중30초 왕복에서 양팔 모두 tracking, 최종 TCP 오차 약0.005mm, grip 해제 drift0이었다(수치상 mock 결과). 이어 실제 관절 하한 가까이까지 안팎24초 반복한 시험에서는 JTC 범위 위반0, global FAULT0이었고, IK가 잠시 해를 못 준 양팔 각5개 상태 표본 뒤에도 tracking으로 회복했다. 집게는 모의 trigger0에서 .05m로 열리고 trigger1에서 거의0까지 닫혔다. 실제 Quest 검지 입력으로의 재확인은 이 합성 시험과 구분한다.

이전 `check_continuous.py`는 제거했다. Servo 상태/다점 속도 궤적을 전제로 한 오래된 runner였으며 `check_home_motion.py`와 `check_outward.py`가 현재 경로 검사다.
