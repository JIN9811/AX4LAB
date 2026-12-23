# MoveIt 실행 시작 시 HOLD 명령 유지

## 현재 동작: 2026-10-30 실물 실행 판정 연결 변경

아래 과거 기록보다 이 절이 최신 동작이다. **모터 정확도 튜닝/중력보상 적용과는 별개의 실행 판정 수정**이다.

### 확인한 원인과 수치

`START_STATE_INVALID`는 오른팔 joint3의 HOLD 목표 0.3016984 rad와 실측 약 0.2496554 rad의 차이가 기존 0.05 rad 검사를 넘어서 발생했다. 같은 시점 가상 JTC 끝값과 실제 전송 목표의 차이는 약 0.01도 이하였고, 실측은 오른팔 joint3 약 2.98도, joint4 약 2.64도 부족했다. 따라서 큰 미도달은 해당 시점 보간값 누락이 아닌 목표–실측 추종 오차다. 현재 MIT 위치 비례 제어/하중 및 마찰이 원인일 수 있으나, 이 측정만으로 중력·마찰·기구 접촉을 분리 확정할 수 없다. 자동 게인 증가나 적분 보정은 하지 않았다.

### 변경 파일과 전후 차이

- `src/rebot_pinocchio_kinematics/src/held_start.hpp`, `measured_start_bounds.cpp`: 기본 동작은 유지. `planning_physical_execution=true`인 새 물리 실행 경로만 실측과 HOLD의 0.05 rad 비교를 사용하지 않는다. 신선하고 유효하며 모델 범위 안에 있는 HOLD 목표를 그대로 계획 시작값으로 사용한다. 계획 시작 사본만 바꾸며 실제 관측은 보존한다.
- `src/rebot_vr_mock/rebot_vr_mock/planning_execution.py`: 시작 검사를 실측 비교에서 **현재 유지 명령과 궤적 첫 값의 일치**로 대체하는 계약. 명령 일치 허용치는 0.0001 rad. 피드백과 명령의 유효성 및 최종 도착 검사를 포함한다.
- `tools/planning_execution.py`: `/physical_left_arm_controller/follow_joint_trajectory`, `/physical_right_arm_controller/follow_joint_trajectory` action 서버. 실행 직전에도 현재 유지 명령 일치를 재검사한다. 가상 JTC에는 궤적 계산을 맡기고 실제 모터 출력 승인은 이 서버가 관리한다. 가상 JTC 성공 후에도 최종 목표 전송을 유지하며 실측 도착을 확인한다. 기본 실제 도착 허용치 `goal_tolerance_rad=0.08726646259971647`(5도, 2026-12-02 사용자 지정), 연속 0.1초 도착 확인, `settle_timeout_s=2.0`. 미도달은 `GOAL_TOLERANCE_VIOLATED`이며 마지막 MIT 목표는 유지한다. 토크 OFF/리셋/게인 변경은 하지 않는다.
- `physical_execution_config`: MoveIt 제어기를 위 실제 확인 서버에만 연결한다. MoveIt의 별도 실측 시작 비교(`allowed_start_tolerance`)는 0으로 설정하지만, 시작 검사를 없앤 것이 아니라 action 서버의 신선한 현재 명령과의 일치 검사로 대체한다. **이 설정만 떼어 기존 가상 JTC에 적용하면 안 된다.** 실물 도착 확인 2초를 위해 duration margin은 3초다. 이 경로는 양팔 6축을 지원하며 집게 action은 등록하지 않는다.
- 현재 적용 launch: `.runtime/planning/physical-planning.launch.py`; 보존/배포본은 `tools/physical_planning.launch.py`. 기존 세션의 `/workspace/.runtime/planning/recovery-hold.json` 및 `planning.rviz`를 사용한다. 이 launch가 새 실행 서버를 띄운다. 과거 독립 `execution_gate.py`는 중지했다. VR/LeRobot launch는 변경하지 않았다.

### 검증과 남은 한계

ROS domain 89에서 실물/CAN 없이 가상 성공·실측 미도달, 현재 명령 불일치 거부, 실제 도착 성공을 검증했다. 관련 Python 테스트 65개 및 C++ 회귀/82개 FK·IK 사례 통과. 실행 환경에 반영하고 현재 유지 자세에서 양팔 Plan 성공을 확인했다. 모터 owner는 재시작하거나 토크 OFF 하지 않았으며 오류 없는 HOLD 상태다. 이 변경에서 새 실물 이동은 지시하지 않았다. 실제 Execute 및 정확도 개선까지 검증됐다는 뜻이 아니다.

MIT의 정상 상태 위치 오차가 계속되면 새 실행은 정직하게 미도달을 반환한다. 자세별 중력 보상 및 실제 하중 확인이 필요하며, 이 변경은 추가 힘을 넣어 목표 도착을 강제하지 않는다. Seeed의 관련 중력보상 구현은 `work/vr-upstreams/seeed_control_reference/reBotArm_control_py/controllers/gravity_compensation.py`에서 확인했다. 해당 클래스 시작 코드에는 전체 disable/enable이 포함되어 있으므로 현재 세션에 그대로 실행하지 않았다.


## 2026-10-30 수정

이전 구현은 Execute 첫 tick에 기존 위치 목표를 계획 시작값으로 즉시 바꾸고,
`old_ff + Kp*(old_target - new_reference)`를 feedforward로 보내 이론상 순간 토크를
유지했다. 사용자는 이 시점에 실물 팔의 지지력이 풀리는 현상을 보고했다.
그 순간 CAN 캡처는 없어 이 수식이 물리 증상의 유일한 원인이라고 확정하지 않는다.
다만 위치 목표를 즉시 바꾸고 별도 토크로 상쇄하는 전환은 제거했다.

변경 경로:
- `tools/hardware_sink.py`: `--preserve-planning-support` 실행의 첫 tick은 기존
  HOLD 목표 그대로 반환한다. 현재 목표에서 계획 목표로 보간기를 초기화하고,
  두 번째 tick부터 설정된 linear/quadratic 보간을 적용한다.
- `src/rebot_vr_mock/rebot_vr_mock/hardware_hold.py`: `rebase_support` 제거.
  기존 연결에서 쓰던 feedforward는 갑자기 0으로 만들지 않고 유지한다.
  새 실행마다 추가 토크를 계산하거나 누적하지 않는다.
- `tests/test_planning_support.py`: 첫 MIT 패킷의 위치/속도/Kp/Kd/토크가 기존 HOLD와
  같고, 이후 각도가 보간되며, 입력 종료 시 마지막 명령을 유지하는지 검사한다.

`none` 선택 시 첫 tick은 기존 HOLD이고 다음 tick부터 직접 목표를 적용한다.
현재 MoveIt 세션은 linear, 1/30초를 사용한다. VR·Star Arm의 기본 경로에는
이 전환 분기가 적용되지 않는다. 원점/좌표계/기존 Kp/Kd/토크 한도는 변경하지 않았다.

## 검증 및 현재 한계

관련 테스트 50개 통과. 기존 구현에서는 첫 명령이 위치 0.3→0.1, 추가 토크
0→10으로 변하는 회귀 테스트가 실패했고, 수정 후 위치 0.3/추가 토크 0을 유지했다.

프로세스 재연결은 마지막 목표/실측/추가 토크를 저장한 뒤, 기존 RUNNING 상태를
확인하고 그대로 재사용했다. 토크 OFF/오류 리셋/영점 설정은 하지 않았다.
재연결 구간의 CAN 캡처에서 type 3(enable), type 4(disable), type 18(write parameter)는
없었고, 양팔 팔 관절의 MIT Kp/Kd는 유지됐다. 이는 Execute 순간의 실물 동작 시험과는
다르며, 실제 Execute 시작 시 지지력 개선은 아직 별도 확인이 필요하다.

MoveIt의 가상 JTC 완료와 실물 목표 도착을 동일시하는 기존 실행 연결의 한계는
별도 문제다. 이번 변경으로 실물 추종 오차나 도착 성공을 검증했다고 주장하지 않는다.

## 후속 비교: VR의 마지막 목표 보존을 계획 시작에도 적용

`3b4933b`의 `docs/release-hold.md`와 당시 sink를 비교했다. VR 수정의 핵심은
마지막 목표각을 실측각으로 치환하지 않는 것이었다. 위 첫 tick 보존 수정만으로는
약 33ms 뒤 실측 시작각으로 보간하므로 지지 위치 오차를 다시 없앨 수 있다.
따라서 위 수정만으로 처짐을 해결했다고 해석하면 안 된다.

- `src/rebot_pinocchio_kinematics/src/measured_start_bounds.cpp`의 opt-in
  `planning_hold_start=true`: 신선한 `/hardware/accepted_targets`를 수신해 **계획
  요청 사본**의 해당 그룹 시작각을 현재 HOLD 명령각으로 지정한다. RViz/scene의
  실측 관측, motor gain, feedforward, 영점은 바꾸지 않는다.
- `src/held_start.hpp`: 모든 그룹 관절이 유효하며 요청 시작과 0.05rad 이내이고
  공식 모델 범위 내일 때만 채택한다. 범위 밖 HOLD 목표를 자동 투영하지 않는다.
- 실제 물리 planning launch에만 이 옵션을 켰다. VR와 standalone GraspNet의
  기본 설정은 바꾸지 않았다. 요청과 실제 실행 사이 HOLD가 바뀌는 문제 및
  가상 JTC 완료와 실물 완료 판정 차이는 여전히 별도 과제다.

회귀 테스트는 실측0.10rad/지지 목표0.14rad일 때 계획 시작이0.14rad인지 검사한다.
기존 어댑터에서 실패한 후 수정본에서 통과했다. 82 FK/IK 사례 및 기존 adapter
검사도 통과했다. 별도 domain89에서 테스트해 물리 그래프와 격리했다.

현재 실제 시작값으로 Plan-only 검사: 왼팔 성공(11 points), 오른팔 거절.
오른팔 joint2의 기존 HOLD 목표 약 -0.0278rad가 공식 모델 하한0보다 낮기 때문이다.
이 목표를 몰래0으로 바꾸면 동일한 시작 불연속을 다시 만들므로 거절 상태로 남겼다.
오른팔 원점/관절 범위를 임의 수정하지 않았다. 최종 실물은 fault 없음, torque 유지,
명시적 HOLD 상태이며 새로운 Execute 시험은 하지 않았다. 양팔 동작 해결 완료 아님.

## 하한/상한 밖에서 안쪽 복귀 허용 (사용자 요청 후 적용)

이전 문단의 오른팔 시작 거절은 아래 조건부 복귀로 대체했다.

- `planning_home.recovery_planning_model`: 물리 planning 세션의 URDF 사본에만
  현재 실측/유지 목표가 이미 차지하는 초과 구간을 포함한다(기존 0.05rad 시작
  허용 범위 이내). 공식 URDF, 모터 영점, 전역 관절 한계 파일은 그대로다.
  원래 한계를 `planning_recovery_*` 파라미터로 최종 검증기에 전달한다.
- `home_contact_validation.cpp` + `recovery_bounds.hpp`: 최종 궤적의 모든 검사
  표본에서 한계 밖 관절은 이전 표본보다 더 밖으로 갈 수 없다. 안으로 들어온
  이후에는 원래 한계를 다시 벗어날 수 없다. 충돌 검사도 계속 적용한다.
- `hardware_sink.OutputLease.reference(..., recovery_from=...)`: MoveIt 모드에서
  마지막 실제 목표를 기준으로 위 방향 조건을 검사한다. 일반 VR/Star Arm 기본
  참조 검사는 바꾸지 않는다.
- `tools/hardware_sink.py`: 보간 후 실제 송신 직전에도 동일 방향 조건을 검사한다.
  잘못된 바깥 방향 참조는 기존 HOLD를 유지한다. 토크 OFF로 처리하지 않는다.

예: 하한0, 현재-0.028rad일 때 -0.020rad/0rad 방향은 허용, -0.030rad 방향은
불허한다. -0.020rad에서 다시 -0.025rad로 후퇴하는 것도 불허한다. 정상 범위
진입 후에는 일반 한계 검사를 적용한다. 상한 초과는 반대 방향으로 같은 규칙이다.

검증: Python 관련57개 통과 후 실제 출력기의 음수 시작/안쪽 보간/바깥 요청 시
HOLD 보존 회귀 테스트 추가 통과. C++ 방향 검사 및82 FK/IK 사례 통과.
실측 HOLD에서 양팔 Plan-only 성공(left11/right12 points). 오른팔 바깥 목표
요청은 MoveIt이 한계로 정규화해1점(이동 없는) 경로를 반환했으며, 새 바깥 방향
모터 명령을 허용한 결과가 아니다. 방향 거절 자체는 단위 테스트에서 확인했다.
실물 Execute를 자동 실행하지 않았다.

## 2026-10-30: inactive arm rejected the entire command frame

Physical status showed `references=0` while the virtual JTC reported successful Execute. The idle right controller published joint2=-0.0280803572 rad, below its retained HOLD target -0.0278246943 rad. The recovery validator treated that idle seed as an outward command and rejected the entire two-arm frame, including the executing left arm.

`src/rebot_vr_mock/rebot_vr_mock/hardware_sink.py` now accepts an optional active-side set. `tools/hardware_sink.py` passes execution-authorized sides only in physical planning mode. Inactive sides are omitted from the command lease and keep their existing HOLD; active sides retain inward-only recovery validation. VR/LeRobot default validation is unchanged.

Regression coverage reproduces the captured right-arm values, checks that the left target advances with the right HOLD unchanged, and verifies that an active outward command is still rejected. 60 related tests passed. Runtime owner reloaded without torque OFF/reset; status is fault-free, enabled, and receiving fresh references. No physical Execute was issued for this verification; virtual execution success still does not constitute measured physical completion.

## 2026-10-31: MoveIt 피드백 지연 허용

사용자 요청으로 physical planning proxy의 `feedback_timeout_s` 기본값을 0.1초에서 0.25초로 조정했다. 메시지 원본 timestamp와 수신 후 경과시간을 합쳐 판단하므로 두 구간에 각각 250ms를 더 주는 방식은 아니다. ROS 피드백 지연으로 Execute가 취소되는 경우에만 영향을 준다. 모터/CAN watchdog, 중력보상 신선도 100ms, 목표 도달 허용오차 0.01rad, 최종 도달 대기 2초는 그대로다. 원복은 proxy 시작 인자 `--ros-args -p feedback_timeout_s:=0.1`. 설정은 시작 시 읽는다. 관련 검사 12개 통과. 실제 중단 감소 여부는 다음 동작에서 확인한다.


2026-10-31: 사용자 요청으로 양팔 실제 도착 허용오차를 1도로 변경했다. 최종 명령 일치 검사(1e-4 rad), 0.1초 연속 도착, 2초 대기, MIT 게인과 보간은 유지한다.

2026-11-03: 사용자 요청으로 양팔 최종 실측 도착 허용오차를 3도로 변경했다. 1.036°·1.23° 오차에서 집기 접근이 중단되던 1도 조건을 변경한 것이다. 최종 전송 목표 일치, 0.1초 연속 확인, 2초 대기, MIT 게인·보간·충돌 검사는 유지한다. 3도는 관절 도착 기준이며 저울 안착 직전 위치/방향·짐판 여유 검사를 대체하지 않는다.
