# 실물 MoveIt 관리 명령

2026-10-31 추가. 호스트 진입점 `~/.local/bin/rebot-planning`은 실제 작업공간의 `tools/planning.py`를 가리킨다. conda 활성화나 cd 없이 사용한다. `rebot-vr`와 별개이며 두 제어 세션을 동시에 켜지 않는다.

```bash
rebot-planning start       # 실제 OFF일 때 조건부 오류 리셋 → 실측·MoveIt·중력보상·RViz 시작
rebot-planning status      # 실행 여부, 모터 PID, 상태 나이, 오류, 중력보상, HOLD 확인
rebot-planning logs        # MoveIt·모터·실행 프록시 최근 로그
rebot-planning hold        # 이동을 막고 현재 지지 목표 유지. 다시 조작하려면 아래 torque on
rebot-planning torque on --arm both   # 양팔 ON/HOLD 복구 후 플래닝 실행 허용
rebot-planning stop        # HOLD → MTC·비전·RViz 정리 → CAN·MoveIt 종료. 토크 OFF 명령 없음
rebot-planning restart     # 위 stop → start; 같은 조건부 리셋 포함, 자동 토크 OFF 없음
rebot-planning start --no-auto-reset-errors  # 이번 시작에서는 자동 리셋 생략
rebot-planning rviz        # 같은 검색/놓기 화면·메뉴 복구. 이미 있으면 재사용

# 팔을 받쳐둔 상태에서만 명시적으로 토크 해제
rebot-planning torque off --arm both
# --arm left / right로 한쪽만 지정할 수도 있음
rebot-planning reset-errors --arm both  # Route to the current motor owner and retain healthy torque
```

`start`는 정상 세션이 이미 실행 중이면 모터를 다시 켜지 않고 전체 구성요소의 준비 상태를 다시 확인한다. 실행 중인 검색 worker와 RViz는 재사용하고, 없는 것만 시작한다. `stop`은 자동 토크 OFF/리셋을 하지 않는다. 종료 시 마지막으로 확인된 목표각·지지 토크를 저장하고, 모터 소켓을 닫은 뒤 중력보상 프로세스와 컨테이너를 종료한다. 컴퓨터가 종료 후 계속 명령을 갱신한다는 뜻은 아니다.

리셋 또는 명시적 토크 OFF 뒤에도 모터 프로세스와 MoveIt이 살아 있다면 `start`는 **준비 확인 → 기존 현재 자세 토크 ON → 중력보상 준비 → 플래닝 재개**를 수행한다. 양팔이 이미 켜진 정상 세션에는 ON 명령을 다시 보내지 않는다. 2026-11-11부터 오류가 있으면 기존 `reset-errors` 서비스를 먼저 호출한다. 서비스가 양팔 14개 모터의 실제 OFF를 확인한 경우에만 리셋하고 계속한다. ON/HOLD 또는 상태 응답 누락이면 시작을 중단하며 자동 토크 OFF는 보내지 않는다. 2026-11-06 수정 전에는 이 상태를 이미 켜진 세션으로 오인해, 아직 존재하지 않는 유지 목표값을 조회하다 `No fresh retained target; model not refreshed`로 실패했다. 수정은 `tools/planning.py::Manager.start()`의 기존 세션 분기에만 추가했다.

새 owner를 시작할 때는 `--startup-reset-if-off`로 기존 `startup_reset()`을 먼저 실행한다. 양팔 모두 실제 OFF이면 기존 리셋 절차를 실행하고, ON/HOLD이면 리셋을 생략한다. 상태 응답이 없으면 실패로 종료한다. 이후 자동 enable 없이 실측을 읽는다. 그 값과 저장한 지지 목표로 모델을 준비하고, MoveIt 파이프라인·양팔 trajectory action이 준비된 후 기존 토크 ON 경로를 호출한다. 이미 RUNNING인 모터는 기존 HOLD 복원 검사를 거치며 disable/reset을 보내지 않는다. 정상 자세의 실측값으로 기존 지지 목표를 덮어쓰지 않는다. 리셋이 필요한 오류가 ON/HOLD 상태로 남아 있으면 자동 해제하지 않고 중단한다. `start`/`restart --no-auto-reset-errors`로 조건부 자동 리셋을 생략할 수 있다.

For a manual reset, the CLI first uses the active controller or native StarArm loop. A CAN feedback retry retains HOLD. A single eligible planning joint can recover without Home. The native loop and standalone command only clear confirmed stopped drives in a mixed bank. No reset issues a torque OFF command. A full bank reset requires that bank to be stopped. See [reset behavior by owner](../../README.md#reset-errors-while-retaining-support).

## 전체 구성요소 기동·종료 (2026-12-09)

`start`는 양팔·그리퍼 제어기의 active 상태, MoveIt/OMPL, 장면·복구·티칭 노드, MTC 편집기/백엔드, 검색 worker와 선택한 모델·상주 플래너, 설정상 연결된 D405와 활성화된 D555, RViz·브라우저·호스트 복구 서비스를 확인한 뒤 ready를 표시한다. 카메라의 disabled/auto 선택은 유지하며, UTM/저울 시리얼이 끊겨 있어도 마지막으로 적용된 모델 상태는 사용할 수 있다. 실패한 구성요소와 진행 상태는 `.runtime/planning/services.json` 및 `rebot-planning status`에 남는다.

꺼져 있던 MTC 컨테이너는 다음 시작에 현재 `rebot-tasks:jazzy` 이미지로 다시 생성하고, 저장 작업·기존 모드·ROS 도메인·데이터 경로는 유지한다. 실행 중인 다른 모드/작업공간 컨테이너를 자동 교체하지 않는다.

`stop`은 먼저 기존 HOLD/정지 확인을 수행하고, MTC → 검색·카메라·모델·상주 플래너·RViz → 브라우저·복구 서비스 → 이번 세션이 시작한 게이트웨이/장면 서버 → CAN owner·ROS 순서로 정리한다. 이미 별도로 실행 중이던 공유 AX4LAB 서비스는 유지한다. 자식 프로세스는 PID와 시작 시각/명령을 확인해 정리하며, 한 자원 종료가 실패해도 나머지 정리는 시도한다. 남은 자원이 있으면 완료로 표시하지 않고 HOLD/ROS를 유지한다. `stop` 재시도는 기록된 실제 잔여 프로세스를 확인하므로 과거 오류 메시지만으로 계속 막히지 않는다. D555 사용 설정도 다음 시작을 위해 보존한다.

토크 재개 과정에서 필요한 내부 모델 새로고침은 전체 종료와 구분한다. 이때 검색/RViz와 ROS 모델만 다시 준비하고 MTC 편집기·브라우저·공유 서버·호스트 복구 서비스는 유지한다.

검증 범위와 제한: [기동·종료 검증 기록](planning-lifecycle-2026-12-09.md).

## 직접 티칭 — 손으로 움직여 자세 저장 (2026-11-13)

플래닝 실행 후 RViz **Teaching** 패널에서 팔 선택 → Start teaching → 손으로 이동 → 이름을 넣고 Save measured pose → End teaching 순서로 사용한다. 같은 기능의 명령은 아래와 같다. 시작·종료 응답은 요청 접수이며 `status`에서 ACTIVE/HOLD 전환 완료를 확인한다.

```bash
# 기존 플래닝 모터 owner에서 왼팔 티칭 시작. right / both도 지원.
rebot-planning teach-start --arm left
# 현재 실측 양팔·그리퍼 스냅샷 저장. 새 이름을 사용한다.
rebot-planning teach-save --arm left --name utm_entry
# 토크를 풀지 않고 현재 위치 HOLD로 복귀
rebot-planning teach-stop --arm left
# 실제 티칭 상태와 기존 모터 상태 조회
rebot-planning status
```

저장 자세는 MotionPlanning **Stored States**에서 Goal로 불러온다. 자동 이동·반복은 하지 않는다. [동작·저장 위치·변경 경로·검증 범위](direct-teaching.md).

## CAN 복구 뒤 리셋의 `Network is down` 오류 (2026-11-06)

CAN 링크를 내렸다 올린 뒤 위치 조회는 정상인데 `reset-errors`만 `[Errno 100] Network is down`으로 실패하는 현상을 재현했다. 위치 조회와 실제 운전 상태 확인은 서로 다른 소켓을 사용한다. Linux CAN raw 소켓은 링크 DOWN 알림을 대기 오류로 남기므로, 상태 확인 소켓이 다음 수신에서 과거 오류를 받을 수 있다([Linux `raw_notify` 구현](https://github.com/torvalds/linux/blob/master/net/can/raw.c)).

`src/rebot_vr_mock/rebot_vr_mock/rs_status.py`에서 이 오류를 받으면 해당 소켓에 연결된 인터페이스가 실제 UP인지 조회하고, UP일 때만 한 번 같은 수신 기한 안에서 계속 기다리도록 수정했다. 실제 DOWN, 반복 오류, 장치 제거, 응답 시간 초과는 실패로 유지한다. 명령 이후의 커널 타임스탬프와 실제 모터 OFF 확인, 오류 확인은 그대로이며, 자동 토크 OFF/ON이나 오류 무시는 추가하지 않았다. 수정 전에는 사용자가 리셋을 재시도해야 했고, 수정 후에는 복구된 링크의 이전 알림 하나 때문에 정상 리셋이 실패하지 않는다.

실제 복구에서는 기존 리셋 재시도가 성공했고 양팔 14개 모터의 새 응답이 모두 `mode=0`, `fault_bits=0`이었다. 모터 토크는 OFF로 유지했다. 이전 링크 오류를 주입한 회귀 테스트로 복구와 실패 조건을 검증하며, 실제 CAN을 다시 내리는 재현은 하지 않는다.

## 플래너

### 탐색 영역 우클릭 메뉴의 이전 오류 잠금 복구 (2026-11-06)

스캔 도중 모터 오류가 발생하면 `tools/grasp_search.py`는 `recovery_required`를 설정한다. 기존에는 모터와 MoveIt을 복구해도 살아 있는 검색 프로세스를 그대로 재사용해서 이 잠금이 남았다. 메뉴 요청은 거절되지만, 영역을 드래그하면 화면 상태가 `EDITED / Preview required`로 덮여 실제 원인이 숨겨졌다.

- `tools/grasp_search.py`: 잠금 여부·worker PID·상태 시각을 `/grasp_search/status`와 `.runtime/grasp-search/status.json`에 게시한다. 잠금으로 메뉴를 거절할 때 `RECOVERY_REQUIRED` 상태와 `rebot-planning start` 안내를 기록하고, 영역을 움직여도 복구 필요 상태를 숨기지 않는다.
- `tools/grasp_search_cli.py::restart_search_worker()`: 검색 작업이 idle이고, 0.75초 이내 모터 피드백에서 양팔 ON·중력보상 준비·오류 없음·HOLD 잠금 없음·양팔 tracking=false인 경우에만 검색 프로세스를 SIGINT로 종료하고 다시 연다. 현재 드래그한 영역은 `session-region.json`에 보존하고 arm/backend도 유지한다. 새 PID의 정상 상태 게시까지 확인한다. 모터 리셋·토크 변경·RViz 종료는 하지 않는다.
- `tools/planning.py::Manager.rviz()`: `start`가 모터 복구를 마친 후, 복구 잠금이 남은 검색 프로세스만 위 함수로 갱신한다. 정상 검색 프로세스와 기존 RViz는 재사용한다. 스캔이나 집기는 자동 재실행하지 않으며 사용자가 메뉴에서 다시 선택한다.

현재 런타임의 이전 worker는 새 상태 필드가 없어서 최초 1회 검색 프로세스만 직접 갱신했다. 이후 `rebot-planning start`의 기존 세션 재사용을 확인했다. 관련 회귀 테스트 47개 통과. 실제 `/grasp_search/pick` 요청은 접수됐고, 오른팔 관측 위치 이동 → D405 RGB-D 촬영 → 검출 → 홈 복귀까지 완료됐다. 촬영 영상이 빈 상판이라 YOLO 검출과 집기 후보는 0개였으며, 그리퍼 집기는 수행하지 않았다. 마지막 모터 상태는 오류 없음·양팔 tracking=false였다. 실제 시편 집기 성공을 검증한 결과는 아니다.

검증 자료: 실제 작업공간 `.runtime/grasp-search/20261106-210246-3c2621/`의 `events.jsonl`, `view-0/color.png`, `view-0/yolo/detection.json`. 변경 전후 및 테스트 기록은 작업 루트의 `work/search-recovery-lifecycle-20261106/`에 보관한다.

Pilz PTP 시험 적용은 사용자 요청으로 철회했다. 기존 OMPL과 양팔 그룹 `both_arms`를 사용한다. MIT 게인·중력보상·기존 최종 선형 보간은 유지한다.

### 홈 경계의 수치 오차로 Plan이 거부되던 문제 (2026-11-06)

`HomeContactValidation`에서 오른팔 S2의 `-0.030707882200 → -0.030707886359 rad`, 왼팔 S2의 `0.000003843645 → -0.000014435594 rad`를 한계 바깥 이동으로 거부했다. 전자는 기존 목표보다 약 4e-9 rad 바깥으로 흔들렸고, 후자는 시간 보간 후 공식 하한 0을 약 1.4e-5 rad 넘었다. 모터 ON과 중력보상은 정상이었지만 `INVALID_MOTION_PLAN` 때문에 Execute에 도달하지 못했다.

- `src/rebot_pinocchio_kinematics/src/recovery_bounds.hpp`: 수치 이탈이 최대 `1e-4 rad`(약 0.00573°)일 때만 기존 목표 또는 공식 경계로 **안쪽 보정**한다. 한계나 기존 `allowed()` 판정 폭은 늘리지 않는다. 큰 이탈·비정상 값은 거부한다.
- `src/rebot_pinocchio_kinematics/src/home_contact_validation.cpp`: 첫 유지 목표는 그대로 두고, 이후 복구 관절의 경계 오차를 보정한 뒤 기존 전체 경로/충돌 검사를 수행한다. 보정된 지점의 해당 관절 속도·가속도는 0으로 만들며 나머지 시간 간격·위치는 유지한다.
- `src/rebot_vr_mock/rebot_vr_mock/hardware_sink.py`: 플래닝 전용 `recovery_from` 입력에 같은 보정을 적용하고 기존 엄격한 `recovery_step()`을 다시 통과시킨다. 따라서 컨트롤러 보간에서 다시 생긴 작은 오차도 바깥쪽 모터 목표로 전달하지 않는다. 매번 보정된 목표를 기준으로 삼아 작은 오차가 누적되어 한계를 계속 밀어내는 것도 막는다. 일반 VR/Star Arm 경로·IK·MIT 게인은 변경하지 않는다.

검증: Python 관련 테스트 70개, C++ 수치 보정/누적 이탈 검사, 기존 실제 MoveIt/FCL 홈 접촉 회귀 검사를 통과했다. 플러그인과 실행 코드를 반영하고 기존 HOLD 유지 절차로 재시작했으며 장면의 저울·시편을 복원했다. 실행 중인 MoveIt에서 왼팔·오른팔·양팔 홈 계획을 각 2회, 총 6회 성공했고 반환된 경로 모두 기존 엄격한 각도 검사를 통과했다. 실제 실행 연결은 현재 유지 목표각을 그대로 보낸 양팔 action으로 검증했다. 별도 이동 목표를 실행한 검증은 아니다.

## 구현과 검증 범위

- `tools/planning.py`: 프로세스 식별·수명 관리, 로그, 단발 명령 연결. CAN 소유자는 기존 hardware_sink 한 개다.
- `tools/planning_ros.py`: 제한 시간 있는 서비스 호출, action 준비 검사, HOLD→TELEOP 재개 신호.
- `tools/physical_planning.launch.py`: bind mount의 최신 Python 소스를 직접 import하여 새 파일이 설치본에 빠지는 문제를 방지한다.
- 정지 순서, HOLD 실패 시 종료 중단, 중복 owner 거부, 중복 start의 무동작, 준비 실패 시 토크 미인가 등 자동 테스트 8개 통과.
- 현재 실물 세션에서 `status`, 기존 실행 중 `start` 무동작, OMPL 및 action 준비 조회를 확인했다.
- PTP 철회 시 `rebot-planning restart` 전체 경로를 실제 실행했다. HOLD → CAN 종료 → 컨테이너 정지 → 실측 시작 → OMPL/action 준비 → 기존 지지 복원 → 실행 허용까지 성공했고, enabled/gravity_ready=true, hold_requested=false, fault 비어 있음을 확인했다. 토크 OFF/reset과 새 이동은 실행하지 않았다.

## 목표점 시간 간격 (2026-10-31)

사용자 요청으로 물리 플래닝의 `ompl.totg.resample_dt`만 기존 0.1초에서 0.01초로 줄였다. `tools/physical_planning.launch.py`에 영구 반영했고 현재 move_group에는 ROS parameter로 재시작 없이 적용했다. 기존 저장 계획은 자동 갱신되지 않으므로 **Plan을 다시 생성**해야 한다.

```bash
# 현재 계획 샘플 간격 조회 (초)
docker exec rebot-planning bash -lc 'source /workspace/install/setup.bash; ros2 param get /move_group ompl.totg.resample_dt'
```

별도 도메인의 S1 +0.05rad 비교에서 동일 조건의 계획은 기존 8개 점/100ms에서 65개 점/10ms로 바뀌었고 총 시간은 약 0.63246초로 유지됐다. 실행 중인 물리 세션에서도 왼팔·오른팔·both_arms 계획 성공과 최대 10ms 간격을 확인했다. 계획만 생성했고 실물 실행은 하지 않았다.

OMPL 탐색 및 충돌 검사 해상도, 속도·가속도 한도, MIT 게인, JTC/CAN 전송 주기, 33.3ms 최종 보간은 변경하지 않았다. 목표점 시간 간격 10ms는 실제 모터 전송 100Hz를 보장하지 않는다. Ruckig은 계속 비활성 상태다.

## 오른팔 S1 감쇠 시험 (2026-10-31)

사용자 요청으로 물리 플래닝 오른팔 S1만 Kd 3→10으로 변경했다. Kp 50, 왼팔 S1 Kd 3, 다른 관절 및 VR 기본값은 유지한다. `hardware_hold.py`의 세션별 gains를 사용하며 `tools/hardware_sink.py::attach_resume()`에서 planning-support 모드의 right만 재정의한다. HOLD 보존 재시작 후 SocketCAN MIT 프레임을 수신만 하여 오른팔 can0 Kd 약 9.9992, 왼팔 can1 약 2.9999를 확인했다(프로토콜 양자화). 관련 테스트 27개 통과. 새 이동은 실행하지 않았다.

후속 사용자 요청으로 오른팔 S1 Kd 시험값을 **10→6**으로 조정했다. 설정값은 6이며, 왼팔 S1은 3으로 유지한다. 다만 이번 재연결에서 오른팔 자세가 저장된 HOLD 실측 대비 약 1.6도 달라 `Pose moved since previous HOLD` 검사에 걸렸다. 실물 Kd 6 적용은 확인되지 않았고 현재 새 이동은 차단돼 있다. 자동 토크 OFF/리셋이나 검사 우회는 하지 않았다.

이후 양팔 지지 확인을 받고 명시적 OFF→양팔 리셋→ON 복구를 완료했다. 후속 요청으로 오른팔 S1의 별도 Kd 재정의를 제거하여 **양팔 S1 Kp 50 / Kd 3** 기본값으로 복원한다. Kp는 변경하지 않는다.

최신 감쇠 시험값: 사용자 요청으로 **오른팔 S1 Kd 5**, 왼팔 S1 Kd 3, 양팔 S1 Kp 50. HOLD 보존 재시작 후 실제 MIT 프레임에서 오른팔 Kd 4.999(양자화), 왼팔 3.000을 확인했다. 오류 없음, 중력보상 정상.

최신 추가 시험: **오른팔 S2 Kd 10→15**, Kp 150 유지. 오른팔 S1 Kd 5, 왼팔 S1/S2 Kd 3/10 유지. HOLD 보존 재시작 후 CAN MIT 프레임에서 네 값 모두 확인했고 오류 없이 중력보상 정상이다.

최신 요청: **양팔 S2 Kd 20**, Kp 150 유지. CAN MIT 프레임에서 양팔 Kd 20을 확인했다. S1은 왼팔 Kd 3, 오른팔 Kd 5로 유지된다. 재시작 중 `left: Stale hold loop/feedback` 오류가 발생하여 현재 토크 유지/HOLD 상태이며 이동은 차단됐다. 자동 OFF/리셋은 하지 않았고 지지 확인 후 복구 대기 중이다.

복구 완료: 양팔 지지 확인 후 명시적 OFF→리셋→ON 과정에서 이전 중력보상 blend 시작 상태가 리셋 후에도 남아, 직렬 모터 ON 조회 중 지연된 411ms 샘플을 기존 실행 세션의 데이터 손실로 판정하는 문제가 확인됐다. `tools/hardware_sink.py::reset_errors()`의 양팔 실제 OFF 확인 및 오류 리셋 성공 분기에서만 `GravityBlend`를 새로 생성하도록 수정했다. 이후 새 샘플로 0.5초 blend를 시작하며, 100ms 신선도 제한과 fault latch, 실행 차단 조건은 유지한다. 단일 팔 리셋은 변경하지 않았다. 모의 CAN 회귀 테스트에서 수정 전 실패/수정 후 통과를 확인했고, 관련 시작/저장 상태 테스트 포함 3개가 통과했다.

수정된 owner로 재시작 후 양팔 measured-position HOLD ON, 중력보상 ready, fault 없음, MoveIt 연결 복구를 확인했다. 실제 송신 MIT 프레임 수신 결과 S1 Kd는 left 3.000/right 4.999, S2는 양팔 20.000이며 Kp는 S1 약 50/S2 약 150이다. 새 이동은 실행하지 않았다.

후속 요청으로 오른팔 S1 Kd만 **5→8**로 변경했다. 토크 OFF 없이 HOLD 보존 재시작 후 실제 MIT 프레임에서 오른팔 S1 Kd 7.999(양자화)를 확인했다. 왼팔 S1 Kd 3, 양팔 S2 Kd 20, 모든 Kp는 유지한다. 오류 없음·중력보상 ready·MoveIt 실행 연결 정상이며 새 이동은 실행하지 않았다.

최신 요청으로 오른팔 S1 Kd만 **8→7**로 변경했다. 토크 OFF 없이 HOLD 보존 재시작 후 실제 MIT 프레임에서 Kd 6.999(양자화)를 확인했다. 왼팔 S1 Kd 3, 양팔 S2 Kd 20 및 Kp는 유지하며 오류 없음·중력보상 ready를 확인했다. 새 이동은 실행하지 않았다.

사용자 요청으로 모터 오류 리셋 및 플래닝 재시작을 수행했다. 기존 상태에는 left motor 2 fault 18과 양팔 timeout 기록이 있었으며, 리셋 서비스가 실제 양팔 stopped 응답을 확인한 뒤 오류를 초기화했다. 별도 토크 OFF 명령 없이 `rebot-planning restart` 완료 후 enabled=true, fault 없음, gravity_ready=true, 양팔 tracking=false를 확인했다. 현재 플래닝 게인은 오른팔 S1 Kd 7 / 왼팔 S1 Kd 3 / 양팔 S2 Kd 20이다. 호스트 핵심 테스트 44개와 컨테이너 중력보상 시작·리셋 회귀 테스트 3개가 통과했다. 새 궤적 실행은 하지 않았다.

최신 후속 요청: **양팔 S2 Kd 20→15**, Kp 150 유지. 사용자의 양팔 지지 확인 후 명시적 OFF→양팔 오류 리셋→새 코드로 owner 재시작→현재 자세 HOLD ON 완료. 오른팔 S1 Kd 7, 왼팔 S1 Kd 3 및 VR 기본값 유지. 새 탐색 이동은 실행하지 않았다.

## 리셋 후 Planning 모델 자동 동기화

`rebot-planning start`(기존 세션 포함)와 `torque on` 이후 재활성화 시 실제 `/hardware/accepted_targets`의 100ms 이내 목표와 MoveGroup이 로드한 URDF 관절 범위를 비교한다. 토크 OFF/리셋 중 달라진 HOLD 목표가 이전 세션 모델 범위 밖이면 기존 HOLD 보존 stop/start 절차로 실측·유지 목표를 다시 읽어 세션 모델을 생성한다. 검사 누락·낡은 피드백에는 자동 갱신하지 않으며, 한 번 갱신 후에도 불일치하면 HOLD에서 오류를 반환한다. 관절 제한 확대·목표 클램프·토크 OFF 명령 추가는 없다. 기존 0.05rad 이내 회복 모델 및 안쪽 방향만 허용하는 검증은 유지한다.

직접 ROS torque 서비스를 호출하는 외부 프로그램은 이 CLI 동기화 단계를 거치지 않는다. 해당 경로에서 세션이 바뀌었으면 `rebot-planning start`로 동기화한다. 새 명령어를 기억할 필요 없이 기존 CLI의 start/torque on에서 적용된다.

검증: 단위·라이프사이클 테스트 15건 통과. 실제 현재 HOLD와 로드된 모델의 일치를 read-only 검사했고, 재계획 5개 중 3개 관찰 자세 성공 확인. 자동 갱신 분기의 재현은 모의 테스트로 검증했으며, 실물 리셋을 다시 유발하지 않았다.

## 검색·놓기 창으로 시작 화면 통일 (2026-11-06)

`rebot-planning start`, `restart`, `rviz`가 모두 현재 사용하는 `config/grasp-search.rviz`를 연다. MotionPlanning·검색영역·시편·주황색 놓기 공·기존 Place·별도 면 지정 Place가 있는 창이다. 이전 일반 planning.rviz 창을 따로 열지 않는다.

- 물리 launch의 RViz 노드를 `grasp_search_rviz`와 검색 설정으로 통일한다. 다음 start의 기존 `prepare_snapshot()`이 수정된 launch를 런타임 위치에 복사한다.
- start 준비 완료 후 검색 메뉴 worker를 확인한다. 실행 중이면 유지하고, 없으면 직전 `status.json`의 팔/backend를 사용한다. 저장 이력이 없으면 right / yolo_foundationpose다. 촬영·집기·놓기는 자동 실행하지 않는다.
- launch에서 연 RViz는 CLI PID 파일이 없을 수 있어 `/proc`의 실제 argv에서 검색 설정을 확인한다. 찾으면 재사용하고 PID를 기록한다. 창을 닫은 뒤 `rebot-planning rviz`를 실행하면 MoveGroup의 모델 파라미터를 받아 같은 창을 다시 연다.
- 기존 motor owner·토크·HOLD·오류 리셋·모델 동기화·stop 순서는 변경하지 않는다. 기존 모터 오류 때문에 start가 거절되면 오류를 무시하고 재시작하지 않는다.

검증: 시작/중복 시작/모터 순서·기존 창 감지 테스트 15개 통과. 실제 화면 경로 확인은 `rviz`로 수행하며, 화면 변경을 검증하려고 실물 stop/start를 추가 실행하지 않는다.

## 2026-11-08 명시적 OFF 뒤 재시작 시 중력보상 상태 재사용 수정

살아 있는 플래닝 세션에서 양팔을 OFF한 뒤 `rebot-planning start`로 다시 ON할 때, 모터 상태 조회 동안 ROS 콜백이 약 414ms 지연되었다. 새 팔 제어 세션이 이전 실행의 `GravityBlend.starts`와 샘플을 재사용해서 첫 새 중력보상 입력을 받기도 전에 `Stale gravity feedforward` 오류를 기록했다. 이때 토크는 유지되었지만 Execute는 HOLD로 잠겼다.

`tools/hardware_sink.py::manual_torque()`에서 실제로 새로 활성화하는 팔의 이전 blend 시작값과 샘플만 제거한다. 이미 켜진 팔과 반복 ON 요청은 그대로 유지한다. 새 세션은 기존 시작 경로처럼 첫 fresh 샘플까지 현재 지지 입력을 유지한 뒤 0.5초 동안 중력보상을 연결한다. 100ms 데이터 신선도 제한, 운전 중 데이터 단절의 오류 잠금, 토크 OFF/리셋 조건은 바꾸지 않는다. 이 수정은 이미 걸린 오류를 자동 해제하지 않는다.

모의 모터에서 수정 전 OFF→ON의 동일 오류를 재현했고, 왼팔·오른팔·양팔 재활성화와 반복 ON 시 운전 중 보호 유지까지 확인했다. 관련 테스트 71개 통과. 기존 중력보상 테스트의 기본 Kd 가정은 현재 세션별 게인을 유지하는지 확인하도록 수정했으며 실제 게인은 변경하지 않았다. 실행 중 owner에는 재시작 후 적용된다.

실물 복구: 사용자가 양팔 지지를 확인한 뒤 기존 명령으로 양팔 OFF와 실제 stopped/fault-free 응답을 확인하는 리셋을 완료했다. OFF 상태에서 motor owner만 교체하고 기존 MoveIt·검색 RViz·탐색 worker를 재사용해 현재 자세 ON으로 복구했다. 새 owner에서 양팔 enabled, gravity_ready=true, hold_requested=false, fault 없음 상태를 연속 확인했다. 별도 이동 경로는 실행하지 않았다. 이 실물 확인은 리셋 후 재연결이며, 리셋 없는 OFF→ON의 재발 방지는 모의 회귀 테스트로 검증했다.

## Execute 전 가상 관절 제어기 동기화 (2026-11-08)

### 증상과 확인한 원인

`both_arms`의 계획과 가상 JTC 실행은 성공했지만 실물 실행 프록시는 `GOAL_TOLERANCE_VIOLATED`로 실패했다. 저장된 계획의 오른팔 S2는 −1.838°에서 −1.749°로, 원래 한계 안쪽으로 돌아오는 경로였다. 반면 모터가 받아들인 중간 목표는 이미 −0.698°까지 들어와 있었다. 이후 가상 제어기의 −1.749°를 받으면 다시 한계 바깥으로 가는 명령이 되므로, 기존 복귀 방향 검사가 거절했다. 한쪽 팔에서 거절되면 같은 양팔 메시지가 적용되지 않아 왼팔도 목표에 약 10.6° 미달했다.

기존 `tools/planning_execution.py::execute()`는 JTC가 목표를 접수하면 바로 실물 출력 허용을 열었다. 접수 응답은 `/joint_states`가 새 시작 자세로 바뀌었다는 확인이 아니다. 재사용한 가상 제어기에 이전 자세가 남아 있거나 이전 메시지가 늦게 전달되면, 이 값이 새 계획보다 먼저 모터 출력으로 들어갈 수 있었다. 기존 모델 범위 검사는 HOLD가 URDF 범위 안에 있는지만 확인하므로 이 문제를 막지 못했다.

### 변경 경로와 동작

`tools/planning_execution.py`에 `synchronize_sampler()`와 `/joint_states` 수신 검증을 추가했다. 각 팔의 Execute마다 다음 순서로 동작한다.

1. 그 팔의 실물 출력 허용은 닫아둔다. 기존 MIT HOLD는 계속 유지한다.
2. 새 계획의 첫 점과 현재 `/hardware/accepted_targets`가 일치하는지 검사한다.
3. 가상 JTC에 현재 HOLD 목표와 같은 두 점을 보내 이전 자세를 교체한다. 실측의 자중 처짐이나 0도 홈으로 목표를 바꾸지 않는다.
4. 가상 action 성공과 새 관절값의 일치(1e-4rad)를 함께 확인한다. 일치 상태를 100ms 유지해 기존 모터 입력의 100ms 유효기간 안에 남아 있을 수 있는 이전 메시지를 소진한다.
5. HOLD 목표가 그대로인지 다시 검사한 뒤 원래 계획을 보내고 실물 출력을 허용한다.

피드백 누락·지연·불일치, 동기화 도중 HOLD 목표 변경, 취소가 있으면 실행을 열지 않는다. 토크 OFF/reset, MIT 게인, 관절 제한, 원래 계획점, 최종 모터 보간, 3° 도착 허용값은 변경하지 않았다. VR 텔레옵 경로도 변경하지 않았다. 가상 동기화 단계 때문에 Execute 시작에 대략 0.15초와 통신 시간이 추가된다.

### 검증과 적용 범위

- 회귀 테스트: 수정 전 4개 실패 → 수정 후 통과. 새 가상 피드백 확인 없이 실제 계획이 전달되는 경우, 오래된 피드백, HOLD 변경을 검증한다.
- 실행·HOLD·범위 검사 관련 25개 테스트와 별도 ROS action 통합 테스트 1개 통과. 기존 ROS 테스트의 미도달 예제는 현행 3° 허용값 바깥인 0.053rad로 수정했다.
- 네트워크가 격리되고 CAN 장치가 없는 컨테이너에서 실제 ROS GenericSystem/JTC와 모의 모터 입력 계약으로 저장된 89점 양팔 경로를 비교했다. 관절 메시지 전달을 60ms 지연시키면 수정 전 양팔 action이 실패하고 292개 입력이 거절됐다. 수정 후 같은 조건에서 양팔 action 성공, 거절 0개, 최종 적용 목표가 계획 끝점과 일치했다. 모의 모터의 도착 성공은 실물 추종 성능 검증을 뜻하지 않는다.
- 증거: 작업공간 `work/planning-execute-20261108/`의 `planned-path.json`, `snapshot.json`, `jtc-before.json`, `jtc-after.json`, `check_real_jtc.py`.

실제 실행 작업공간과 배포 저장소에 동일 파일을 반영한다. 다음 planning 시작 시 새 프록시가 읽는다. 이번 수정 중 실물 세션은 종료 상태였으므로 실물 재실행 검증은 별도 진행해야 한다. 실패 이후 별도로 기록된 334ms 모터 피드백 지연 오류의 원인을 이 수정으로 해결했다고 판단하지 않는다.

## 자동 집기·놓기 이동을 공통 MoveIt 실행으로 연결 (2026-11-09)

### 목적과 변경 전후

RViz의 그리퍼 조작 공은 목표 TCP 자세를 지정한다. Plan/Execute는 MoveIt에서 경로를 만들고 같은 실행 관리자와 물리 실행 프록시로 전달한다. 자동 작업도 이 경로를 사용하되, 사람이 공을 옮기는 대신 인식 결과와 작업 단계가 목표를 정한다.

기존 자동 촬영·집기·놓기도 최종 모터 제어기는 같았지만, 목표 접수·취소·결과 대기 코드는 `scan_motion.execute()`와 `PickMixin.pick_run_trajectory()`에 중복되어 있었다. 이를 `tools/moveit_motion.py`로 모았다. RViz 자체를 이 Python 함수로 바꾼 것은 아니며, 자동 작업이 RViz와 동일한 MoveIt 실행 관리자에 요청하도록 정리한 것이다.

| 입력과 작업 단계 | MoveIt 요청 | 공통 처리 |
| --- | --- | --- |
| 관찰·집기 전 접근 등의 목표 TCP 자세 | `MoveGroup` 계획 및 실행 | `run_action()` |
| 충돌 검사를 통과한 직선 접근·들어올리기·내려놓기·후퇴 경로 | `ExecuteTrajectory` | `execute_trajectory()` → `run_action()` |
| 물체를 잡은 채 이동할 경로 계획 | `MoveGroup`의 `plan_only` | `plan_trajectory()` 이후 같은 실행 함수 |

`scan_motion.py`는 기존 호출을 유지하는 래퍼다. `grasp_pick.py`의 경로 실행을 공통 함수에 연결하므로 저울 놓기, 공으로 지정한 위치에 놓기, 면 지정·양팔 전달에서 이 함수를 사용하는 이동 단계에도 적용된다. `grasp_place.py`는 부착 물체와 충돌 장면을 그대로 담아 공통 계획 함수에 전달한다. 집게 열기·닫기·접촉 판정과 시편 부착·분리는 각 작업 단계에 남는다.

### 실행 결과와 취소 처리

- 두 요청 모두 action 접수, 실행 중 상태 확인, 취소 요청, 최종 MoveIt 결과, 실물 제어기의 정지 확인을 같은 순서로 처리한다. 집기 경로의 기존 정착 대기도 그 뒤에 유지한다.
- 목표가 명시적으로 거절되면 `moving`과 목표 핸들을 정리한다. 이전에는 거절된 요청도 실행 중으로 남아 바깥 오류 복구가 불필요하게 개입할 수 있었다.
- 접수된 작업이 실패하거나 취소되면 해당 action을 취소한다. 접수 응답이 늦으면 나중에 도착한 핸들도 취소한다. 취소 요청만 보냈다는 이유로 실제 정지가 확인됐다고 처리하지 않는다.
- 공통 함수는 CAN·토크·게인·관절 목표를 직접 쓰지 않는다. 명시적 Stop 및 실행 상태가 불확실할 때의 기존 상위 복구는 유지한다.

좌표계·좌우 매핑·IK·집기 포즈·충돌 장면·경로 점·시간·MIT 게인·최종 모터 보간·3° 도착 허용값은 변경하지 않았다. 자동 자세 요청의 기존 OMPL/RRTConnect, 속도·가속도 배율 0.15도 그대로다. RViz 화면에서 선택한 속도 배율이 자동 작업으로 새로 전달되는 기능은 아니다.

### 검증과 적용

- 공통 경로·기존 촬영·놓기·좌우 처리 테스트 **53개 통과**. 새 회귀 테스트는 수정 전 6개 실패에서 수정 후 통과했다. 요청 종류·원래 경로와 예약 태그 보존, 실행 중 실패의 취소, 목표 거절 후 상태 정리, 정지 확인 뒤 정착 순서를 검사한다.
- 네트워크가 격리되고 CAN 인터페이스가 없는 컨테이너에서 실제 MoveIt·GenericSystem/JTC·기존 물리 실행 프록시와 모의 모터 응답을 연결했다. 양팔 각각 목표 자세 이동, 4mm 직선 들어올리기, 놓기 위치 계획·실행의 **6단계가 모두 성공**했고 거절된 목표 샘플은 0개였다. 실물 추종·파지 성능을 검증한 결과는 아니다.
- 증거는 작업공간 `work/common-moveit-motion-20261109/`의 `check_virtual_motion.py`, `virtual.launch.py`, `result.json`, `virtual.log`에 있다. 단계 완료 후 격리 ROS 그래프를 SIGINT로 종료할 때 기존 프록시의 ROS context 종료 오류와 MoveGroup 종료 오류가 로그에 남았다. 이동 결과는 모두 성공이며 종료 문제는 이 변경에서 수정하지 않았다.
- 변경 파일은 `tools/moveit_motion.py`, `tools/scan_motion.py`, `tools/grasp_pick.py`, `tools/grasp_place.py`, `tests/test_common_moveit_motion.py`다. 개발 worktree, 실제 실행 작업공간, 배포 저장소에 동일 내용을 반영한다. 적용할 때 대기 중인 탐색 worker만 교체하고 RViz·MoveIt·모터 제어기와 토크는 유지한다. 실물 이동은 실행하지 않는다.

실행 적용 확인: 대기 중인 탐색 worker만 교체했다. 탐색영역·놓기 공 위치·선택 면을 보존했고, RViz·MoveGroup·실행 프록시·모터 owner PID는 모두 유지됐다. 적용 후 양팔 enabled/gravity_ready, fault 없음, tracking=false를 확인했다. 전후 상태는 `work/common-moveit-motion-20261109/reload.json`에 기록했다. 이번 작업 중 실물 이동이나 토크 변경은 실행하지 않았다.

## 집게 엔코더 회전수와 닫힘 기준 복구 (2026-11-09)

### 원인과 측정

실물 집게가 열려 있는데 RViz와 제어기가 닫힘으로 판단했다. 기존 `canonical_gripper()`는 원시 각도를 360°로 나눈 나머지 중 0~270°에 가까운 값을 선택했다. 이 때문에 한 바퀴 가까이 움직이는 집게의 회전수가 사라졌다. 사용자가 열림·닫힘 상태를 직접 확인한 뒤 수동으로 닫았을 때, CAN `mechPos`(0x7019) 응답을 수신만 해서 다음 값을 확인했다.

| 팔 / USB-CAN 시리얼 | 열린 상태 원시 각도 | 닫힌 상태 원시 각도 | 수정 전 닫힘 표시 | 수정 후 닫힘 기준 |
| --- | ---: | ---: | ---: | ---: |
| 왼팔 / `0044003E4646570E20323433` | −13.469° | −367.484° | 약 −7.486° | 0° |
| 오른팔 / `002A00174346570220333833` | −15.236° | −368.868° | 약 −8.864° | 0° |

### 변경 경로와 좌표 계약

- `src/rebot_vr_mock/rebot_vr_mock/hardware_sink.py::canonical_gripper()`는 유한한 각도인지 검사하고 회전수를 그대로 보존한다.
- `config/gripper-zero.json`은 팔별 닫힘 원시 각도를 USB-CAN 시리얼 기준으로 저장한다. CAN 인터페이스 번호가 바뀌어도 같은 어댑터의 기준을 사용한다. 이 값은 이 장비에서 측정한 값이며, 다른 장비나 모터 영점을 다시 쓴 장비에는 그대로 사용하면 안 된다.
- `gripper_coordinates.py`가 설정을 읽고, `tools/hardware_sink.py::Reader.read()`가 **열림 각도 = 원시 mechPos − 닫힘 원시 각도**로 변환한다. 내부 단위는 rad이며 설정 파일만 degree다. 회전수 절삭·비율 확대·모터 펌웨어 영점 쓰기는 하지 않는다.
- 표시, 집게 도착 확인, 접촉 판정, 임피던스의 목표−실측 오차는 이 상대 각도를 사용한다. 모터 7번 출력은 기존 토크 기반 MIT 명령이며, 로봇 팔 1~6번 관절의 값과 제어는 바뀌지 않는다.
- 새 열기/닫기 명령 범위는 기존 0~270°다. 위에서 관찰한 약 354°의 전체 이동량으로 목표 범위를 늘리거나 재비례하지 않는다. 기존 RViz 손가락 표시의 최대 0.05m도 유지한다.
- `hardware-sink-status.json`의 `raw[팔][6]`은 닫힘 기준 상대 rad다. `gripper_coordinates[팔].native_rad`와 `zero_native_rad`로 원시 각도와 기준을 별도 확인할 수 있다.
- `motor-hold-targets.json`의 집게 HOLD에 `zero_native`를 함께 저장한다. 다른 기준으로 저장한 실행 중 HOLD를 그대로 재사용하지 않는다. 기준이 맞지 않는 ON 요청은 세션을 바꾸기 전에 실패 응답을 돌려주며, 제어기나 반대 팔의 제어 루프를 종료하지 않는다. 정상 종료는 기존대로 토크를 풀지 않는다. 기존 토크·댐핑 한도와 자동 작업 흐름은 변경하지 않았다.

실행 작업공간은 `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit`이며, 배포 저장소의 `vr-moveit/`에도 같은 파일을 반영한다. 이미 떠 있는 motor owner는 코드 복사만으로 바뀌지 않으므로 교체가 필요하다. 이번 적용은 양팔 OFF 및 탐색 대기 상태에서 motor owner만 교체하고, 자동 ON·집기 재시도는 하지 않는다. RViz·MoveIt은 유지한다.

측정·회귀 테스트·적용 기록: 작업공간 `work/gripper-open-20261109/`. 실물 자동 여닫기와 파지 성공 여부는 이 소프트웨어 좌표 수정의 검증과 구분한다.

검증: 회전수·양팔 좌표 변환·HOLD 기준 저장/복원·수동 토크·종료·중력보상·집게 실행 관련 테스트 **85개 통과**. 모의 모터에서 기준 불일치 ON이 다른 팔을 중단시키지 않는 경우도 포함한다.

실제 적용 완료: 양팔 OFF 상태에서 motor owner만 `3122173` → `3232101`로 교체했다. RViz·MoveGroup·실행 프록시·탐색 worker PID는 유지됐다. 새 제어기의 닫힘 상대 각도는 왼팔 약 +0.0001°, 오른팔 약 −0.0002°였고, 연속 8개 상태 샘플에서 오류 없이 OFF가 유지됐다. 자동 ON·팔 이동·집기 재시도는 실행하지 않았다. 상세 상태와 파일 해시는 `work/gripper-open-20261109/reload.json`에 저장했다.

## 현재 닫힘 자세로 집게 기준 재측정 (2026-11-11)

사용자가 양팔 실물 집게가 닫혀 있음을 확인했으나, 이전 11월 9일 기준을 적용한 상대 각도는 약 5.6~5.7rad여서 화면은 최대 열림으로 표시했다. 현재 `mechPos`를 기존 CAN owner에서 15회 수집해 중앙값을 새 닫힘 기준으로 저장했다. 각 팔의 측정 범위는 약 0.00879°였다. 과거 기준과 달라진 원인 자체는 이 측정만으로 확정하지 않는다.

| 팔 / USB-CAN 시리얼 | 새 `closed_native_deg` |
| --- | ---: |
| 왼팔 / `0044003E4646570E20323433` | −46.25244621015515 |
| 오른팔 / `002A00174346570220333833` | −41.12622189842592 |

`config/gripper-zero.json`을 실행 작업공간과 배포 저장소에 함께 갱신했다. 모터 펌웨어 영점 쓰기나 토크 OFF는 하지 않았다. 제어기만 교체하면서 저장된 집게 HOLD의 목표와 실측에 각각 `이전 기준 − 새 기준`을 더하고 `zero_native`를 새 값으로 바꿨다. 따라서 원시 좌표의 유지 목표와 목표−실측 오차가 그대로다. 팔 1~6번의 유지 목표·중력 지지 토크도 그대로 보존했다. RViz·MoveIt 창은 유지했다.

적용 직후 양팔 상대 각도는 약 −0.0022°로 닫힘 0에 일치했다. 기존 0~270° 명령 범위, 손가락 모델 변환, 토크·댐핑 설정은 변경하지 않았다. 새 완전 열림 폭이나 실물 여닫기 동작을 측정한 보정은 아니다. 다음 전원 재시작이나 기구 교체 후 원시 기준이 달라지면 실제 닫힘을 확인해 다시 측정해야 하며, 임의의 현재 자세를 자동으로 닫힘으로 간주하면 안 된다.

원래 설정, 원시 샘플, HOLD 좌표 변환 및 적용 후 상태는 `work/gripper-closed-20261111/`에 보관했다.

### 재연결 후 회전수 변화와 실측 표시 (2026-11-11 추가)

이후 사용자가 양팔 집게가 실제로 열려 있음을 확인했다. 이전 열린 자세의
원시 값은 약 +223.394°/+230.882°, 재연결 후 값은 −136.593°/−128.927°였다.
각각 거의 −360° 변했지만 저장된 닫힘 기준은 같았다. 단순 뺄셈 결과
−90.34°/−87.80°가 생겼고, `positions_to_joints()`의 `max/min`이 이를
표시상 닫힘 0으로 잘랐다. 실측 업데이트가 멈춘 것이 아니었다.

- `Reader.native_gripper_position`과 상태의 `gripper_coordinates.native_rad`는
  수신한 음수 원시 각도를 그대로 유지한다. 모터 영점이나 설정 파일은 쓰지 않는다.
- `closed_relative_position()`은 닫힘 기준과의 차이에 정수 배의 360°만 더하거나
  빼서 이 집게의 한 바퀴 미만 기계적 이동에 대응한다. 현재 열린 자세는 약
  269.66°/272.20°가 된다. 기존에 측정했던 354° 열림도 보존한다.
- 회전수 선택 구간은 −3° 이상 357° 미만이다. 실제 사용 구간과 떨어진 곳에
  경계를 두어 닫힘 근처의 작은 음수 실측도 남긴다. 이는 모터 명령 한도나
  클램핑이 아니다. 여러 바퀴를 실제 이동하는 다른 기구에는 그대로 사용할 수 없다.
- `positions_to_joints()`에서 관측값의 상·하한 클램핑을 제거했다. 음수와
  모델 범위 밖 실측도 기존 rad→m 비율로 전달한다. URDF의 이동 한도와
  새 모터 명령의 0~270° 제한은 별개이며 바꾸지 않는다.
- 이전 기준으로 저장된 HOLD를 복원할 때 목표와 실측에 같은 정수 회전수를
  적용해 임피던스 오차를 보존한다. 기준 영점 자체가 다른 HOLD는 계속 거절한다.

재현 샘플, 변경 전 복사본과 검증 로그는 `work/restart-gripper-20261111/`에 있다.
관련 모의 모터·기존 제어·표시·집게 회귀검사 155개가 통과했다.

실행 중인 CAN owner만 기존 HOLD 인계 절차로 교체해 적용했다. 토크 OFF나
오류 리셋은 보내지 않았고, 팔 목표는 그대로 유지됐다. `/hardware/joint_states`와
MoveIt의 실제 robot state 모두 왼쪽 약 0.04706m, 오른쪽 약 0.04751m로
열린 상태를 전달했다. RViz·move_group 프로세스와 컨테이너 시작 시각은
변하지 않았다. 실제 여닫기 동작은 이 확인에서 실행하지 않았다.

## 놓기 메뉴 종료와 별도 경로계획 통신 복구 (2026-11-09)

14:23 실행은 집기 접촉·들어올리기·홈 복귀까지 성공했다. 14:24 `Plan all 6 UP faces`에서 별도 MoveIt의 `/get_planning_scene` 응답이 시간 초과했고, 이후 놓기 메뉴가 경고를 출력하다 탐색 worker가 종료됐다.

- `tools/place_target.py::place_menu_command()`와 동일 패턴의 `tools/scale_replay.py::pick_place_from_scale()`에서 INFO/WARN을 같은 호출 위치로 선택하던 구문을 각각의 호출로 분리했다. rclpy는 동일 로깅 호출 위치의 severity 변경을 금지하므로, 첫 요청 수락(INFO) 후 다음 요청 거절(WARN)이 `ValueError: Logger severity cannot be changed between calls`를 일으켰다. 요청 거절은 이제 경고만 남기며 메뉴 프로세스를 종료하지 않는다.
- `tools/held_route_runtime.py`의 계산용 컨테이너는 `--network host`에서 `--network none`으로 바꿨다. ROS domain 177만 지정해서는 같은 domain의 기존 미리보기와 격리되지 않는다. 계산 클라이언트와 MoveIt 서버는 모두 같은 컨테이너 안에 있고 결과는 공유 파일로 전달하므로 외부 네트워크가 필요 없다. 동일 seed 비교에서 host 모드는 서비스를 발견했지만 8초 안에 응답이 없었고, none 모드는 1.3ms에 응답했다. 실물 domain 73, 모터 연결, RViz 네트워크 설정은 변경하지 않는다.
- 계산 컨테이너 삭제 전에 `complete-route/moveit.log`를 저장한다. 진단 로그 저장 실패는 컨테이너 정리나 원래 작업 결과를 막지 않게 했다.

관련 회귀 테스트 31개 통과. 실제 격리 MoveIt에서 선택한 6번 면 계획은 서비스 호출 이후 기하·충돌 검사까지 진행했다. 이 데이터에서는 직접 놓기 IK가 실패하고, 전달 경로가 `HOLD overlap lacks fresh collision-free measured evidence`로 거절된다. 저장된 HOLD 기준 왼팔 link2–link5 겹침은 약 0.855mm이며 같은 모델의 실측 자세에는 겹침이 없다. 현재 격리 계획에는 실물 HOLD/실측 차이를 검증하는 입력이 없고, 기존 전체 경로 충돌 검사는 0.5mm까지만 허용한다. **통신·메뉴 복구와 6번 면 경로 성립은 별개이며, 이 패치에서 충돌 한계나 모터 목표를 바꾸지 않는다.**

증거: `work/place-failure-20261109/`의 `host-probe.log`, `none-probe.log`, `face6/planner.log`, `face6/moveit.log`, `contact-comparison.json`, `tests.log`. 실물 이동·집게 열기·토크 변경 없이 dead worker만 다시 띄워 기존 부착 시편·탐색 영역·놓기 점과 면을 복원한다.

## 홈 자세의 모델 겹침 여유 통일 (2026-11-09)

위 6번 면 놓기 실패에서 남은 원인은 시작 HOLD 자세의 `left_link2–left_link5` 모델 겹침 약 0.855mm였다. 기존 0.5mm 한계를 넘으면 실제 자세와 HOLD의 차이를 검증해야 했지만, 네트워크가 격리된 계산 컨테이너에는 실물 피드백이 없다. 사용자 요청에 따라 **시작부터 존재하는 알려진 홈 자세의 겹침 허용값을 0.5mm → 3mm**로 맞췄다. 물체 검출·파지 위치의 3mm 오차나 관절 도착의 3° 허용값과는 별개의 기준이다.

- `src/rebot_pinocchio_kinematics/src/home_contact_policy.hpp`에 기본값 `INITIAL_OVERLAP_TOLERANCE_M=0.003`을 정의한다.
- `src/rebot_pinocchio_kinematics/src/home_contact_validation.cpp`의 MoveIt 경로 검사와 `src/rebot_vr_mock/rebot_vr_mock/held_route.py`의 전체 놓기 경로 충돌 검사에 같은 3mm 기본값을 적용한다. 일반 MoveIt 계획과 면 지정·양팔 인계 계획에 모두 적용된다.
- 허용 대상은 시작 자세에서 이미 검출된 양팔 각각의 `link2–link5` 쌍이다. 경로의 겹침은 그 쌍의 **시작 깊이 이내**여야 한다. 예를 들어 시작이 0.855mm면 중간에 2mm까지 늘어나는 경로는 거절한다. 새 접촉 쌍, 다른 부품·물체·테이블 충돌은 계속 거절한다.
- 이 검사는 시작 깊이를 상한으로 삼는다. 3mm 이내 경로에 대해 매 단계 단조 감소나 분리 후 재진입 금지까지 새로 요구하지 않는다. 기존 3mm 초과 HOLD 복구 분기는 별도로 신선한 실측 증거, 접촉 감소와 최종 분리를 요구한다. 격리된 전체 경로 검사는 시작 겹침이 3mm를 넘으면 거절한다.
- C++ 검사기의 `planning_home_contact_tolerance_m` 파라미터는 기본 0.003m이며 0~0.003m 범위에서 더 엄격하게 설정할 수 있다. 이 값으로 다른 충돌 검사를 끄거나 실제 로봇 관절 목표를 바꾸지 않는다. Python 전체 경로 검사의 기본 한계도 0.003m다.

검증: Python 경계값·기존 경로 테스트 **12개 통과**. 실제 C++ 검사기는 기존 라이브러리에서 새 회귀 사례가 실패하고 새 라이브러리에서 통과했다. 신선한 피드백, 새 장애물, 겹침 증가 거절도 유지된다. 이전에 실패한 같은 저장 seed의 6번 면 놓기는 격리된 MoveIt에서 **양팔 인계 2회 → 내려놓기 → 후퇴 → 홈 복귀**까지 전체 경로 계획에 성공했다. 실물 실행 성공을 의미하지 않는다.

증거는 작업공간 `work/home-gap-20261109/`의 `tests.log`, `red-cpp.log`, `green-cpp.log`, `face6/face-6.json`, `face6/planner.log`다. 실행 적용 시 소스뿐 아니라 빌드한 `librebot_pinocchio_plugin.so`도 교체해야 한다. 플래닝을 한 번 재시작하며 기존 HOLD, 충돌 장면, 탐색 영역과 놓기 점·선택 면을 보존한다. 자동 실물 이동·집기 재시도·토크 OFF·오류 리셋은 하지 않는다.

실제 적용 완료: 진행 중이던 일반 놓기가 `PLACE_DONE`(해제·후퇴·홈 복귀)으로 끝난 뒤 적용했다. motor owner `3239058` → `3282656`, 탐색 worker `3255160` → `3283852`로 교체했고, 플래닝 화면은 한 번 다시 열었다. 양팔 기존 HOLD를 이어받고 저울 본체·짐판·시편 충돌 장면, 탐색 영역, 놓기 점과 선택 면 6을 복원했다. 새 실행 상태에서 `enabled=true`, `gravity_ready=true`, 양팔 `tracking=false`, `fault` 없음과 MoveIt 파라미터 `planning_home_contact_tolerance_m=0.003`을 확인했다. 자동 이동이나 토크 OFF 없이 대기 중이다. 적용 기록은 같은 증거 디렉터리의 `deploy.log`, `reload.json`, `scene.cdr`에 있다.

## 면 지정 놓기: 빈 복구 설정과 장면 비교 오류 수정 (2026-11-09)

16:01 우클릭의 면 지정 놓기는 3mm 충돌 검사 전에 실패했다. 이전 검증 seed는 하한 밖 관절 하나의 복구 설정이 있었지만, 이번 seed는 모든 관절이 범위 안에 있어서 `planning_recovery_joint_names/lower/upper`가 모두 빈 목록이었다. ROS Jazzy의 launch 파라미터 평가가 타입을 추론하지 못해 `Expected 'value' ... got '()' of type 'tuple'`로 별도 계획 프로세스를 종료했다.

- `tools/held_route.launch.py`: 복구 목록이 모두 비어 있으면 launch override를 생략하고 C++ 검사기가 선언하는 타입이 지정된 빈 배열 기본값을 사용한다. 복구 관절이 있으면 기존 이름과 상·하한을 그대로 전달한다. 관절 한계와 겹침 정책은 변경하지 않는다.
- `tools/held_route_runtime.py`: 조기 종료된 컨테이너가 `--rm`으로 사라져 원인 로그까지 없어지던 문제를 수정했다. 종료 로그를 먼저 저장한 후 stop/remove한다. 네트워크 격리와 실물 실행 비활성 상태는 유지한다.
- `tools/held_route_bridge.py::environment_signature()`: ROS CDR 바이트를 직접 해시하던 비교를 정규화된 필드 값의 JSON 해시로 교체한다. 같은 장면을 연속 조회했을 때 모든 필드와 역직렬화 결과가 같은데도 CDR 정렬용 패딩 바이트가 달랐다. 이 때문에 경로 실행 전에 `Environment changed since whole-route planning`으로 거절될 수 있었다. 기존의 로봇 상태·시편·타임스탬프 제외 범위는 유지하며, 다른 장애물의 위치·치수 변경은 계속 감지한다.

빈 복구 목록의 실제 launch 평가와 CDR 패딩 회귀 사례는 수정 전에 실패하고 수정 후 통과했다. 방금 실패한 seed를 실제 격리 계획 함수로 재실행하여 6번 면 놓기 전체 경로(인계 2회, 충돌 샘플 7,772개)를 생성했다. 실행 환경에서는 탐색 worker만 `3283852` → `3462920`으로 교체했고 motor owner `3282656`, 기존 HOLD·RViz·MoveIt·부착 시편·영역·놓기 점·선택 면을 유지했다.

실물 재시도 `20261109-161022-3bd1ed`에서는 이전 두 오류를 통과하여 전달 이동·받는 팔 접근의 세 MoveIt 실행이 성공했다. 그러나 집게를 닫기 직전 양팔 실측 손끝 기준 상대 위치 오차가 약 **4.15mm**, 회전 오차가 **0.43°**여서 기존 3mm 인계 정렬 검사에 걸렸다. 실측 관절 오차는 최대 약 0.52°였다. 실제 자세로 계산한 파지 깊이 비율은 약 72%, 닫힘을 가정한 손가락 간 보수적 여유는 약 6.95mm였다. 시편은 원래 오른팔에 유지했고, 추가 수정 전에 기존 충돌 검사 경로로 왼팔·오른팔 순서로 홈 복귀했다.

사용자의 갭 여유 요청에 따라 `PhysicalRoute.close()`의 **인계 전 위치 정렬 허용만 3mm → 5mm**로 변경했다. 공통 `geometry_close()`의 기본값은 3mm로 유지해 인계 후·해제 직전 검사를 함께 느슨하게 만들지 않는다. 회전 허용 3°, 실측 집게 닫힘 sweep, 접촉 폭, 파지 깊이·집게 간 여유 검사는 유지한다. 경계값 회귀 테스트를 포함한 관련 테스트 **33개 통과**. 적용 후 탐색 worker는 `3484373`, motor owner는 계속 `3282656`이다.

**실물 면 지정 놓기는 아직 성공하지 않았다.** 두 번째 경로 `20261109-161801-f018a6`도 전달·접근 실행까지 성공했지만 인계 직전 상대 위치 오차가 **10.71mm**, 회전 오차가 **1.71°**여서 5mm 검사에서 멈췄다. 이때 각 팔 관절의 목표−실측 차이는 최대 약 0.89°로 작아도 양팔 손끝에서는 누적된다. 허용값을 더 늘리지는 않았다. 받는 집게는 닫지 않았고, 오른팔의 기존 시편 HOLD를 보존해 다시 양팔 홈으로 복귀했다. 로그상 복귀 후 관절 영점 오차는 모두 약 1° 이내, 모터 오류 없음이다. 현재 경로는 관절별 도착 뒤 두 손끝의 실측 정렬을 검사하지만 오차를 보정하는 동작이 없다. 따라서 시작·장면 비교 오류 수정과 실제 인계 정확도 문제를 구분해야 한다.

증거: 작업공간 `work/place-launch-20261109/`의 `startup.log`, `container-state.json`, `environment-probe.log`, `red.log`, `environment-red.log`, `tests.log`, `replay/face-6.json`, `reload.json`, `live-retry.log`.

실물 오차와 복귀 증거: 같은 디렉터리의 `handover-error.json`, `handover-5mm-error.json`, `home-return.log`, `home-return-5mm.log`, `live-retry-5mm.log`. 새 경로를 반복 실행하며 실제 인계 정확도가 해결됐다고 보고하지 않는다.

### 인계·면 지정 놓기의 MoveIt 손끝 목표 계획 (2026-11-09)

기존 전체 경로는 최초 스냅샷에서 계산한 관절 경로를 그대로 실행했다. 관절 도착 판정은 성공해도 실측 양팔 TCP의 상대 오차가 10.709 mm까지 남아 `receiver_close` 전에 멈췄다. 단순히 허용 간격을 넓혀도 위치 오차는 없어지지 않는다.

- `tools/held_pose_motion.py`: 각 팔의 이동을 기존 `moveit_motion.request` → MoveGroup plan-only → 기존 예약 토큰을 가진 ExecuteTrajectory 경로로 계획·실행한다. RViz 큰 공과 같은 손끝 위치·방향 목표를 쓰며, 모터 쓰기 경로는 기존 제어기 하나다. 홈 복귀만 공식 관절 영점 목표를 사용한다.
- `src/rebot_vr_mock/rebot_vr_mock/held_route_rebase.py`: 인계 전 접근 목표는 실측 donor TCP × 현재 시편 부착 변환 × 시편 기준 receiver TCP로 계산한다. 놓기 목표는 원하는 시편 월드 자세와 실제 파지 변환으로 구한다. 인계 뒤에도 이전 IK 해를 재생하지 않고 현재 시작 상태에서 남은 경로를 재계획한다.
- 시작 자세에는 기존 MIT 지지 목표를 유지한다. 실측 위치로 HOLD를 덮어쓰거나 토크를 껐다 켜지 않는다. 인계 접근·최종 하강의 실측 오차는 최대 4회 MoveIt 계획/실행으로 확인하며, 보정은 15 mm/5° 이내로 제한한다. 실패 시 집게를 임의로 열지 않는다.
- 전체 경로 사전 검증, 실제 집게 접촉 확인, 인계 후 남은 경로 충돌 검사, 놓기 면·높이 확인은 유지한다. 일반 Place 메뉴와 VR/LeRobot 모터 설정은 변경하지 않는다.

오프라인 확인: 실제 실패 스냅샷의 인계 후 관절/파지 변환을 변경해 남은 18단계를 재계획했고 6,140개 충돌 검사 표본을 통과했다. 관련 회귀 테스트 40개 통과. 실물 결과는 아래 실행 기록에 추가한다.


### 인계 진입 시 받는 집게 완전 열림 (2026-11-09)

기존 `VirtualPlanner.handover()`의 `receiver_open`은 `시편 한 변 + 25mm`로 목표 폭을 계산했다. 25.6mm 시편에서는 모터 약 119°가 되어, 수동 완전 열림 270° 상태에서 오히려 집게를 좁힌 뒤 진입했다.

- `src/rebot_vr_mock/rebot_vr_mock/bimanual_reorient.py::receiver_open_positions()`와 `tools/reorient_planner.py::fingers()`에서 **receiver_open만 기존 수동 열기와 동일한 270°**로 계획한다. 격리된 MoveIt 충돌 검사에도 벌어진 손가락 형상을 동일하게 반영한다.
- `tools/held_pose_motion.py`는 `receiver_pre`·`receiver_approach` 전에, 실행 중에, 실행 직후에 신선한 실측 집게 각도가 완전 열림 목표 ±0.08rad 안인지 확인한다. 기존 `tools/grasp_pick.py::pick_run_trajectory()`의 실행 검사 콜백을 통해 확인하며, 토크 OFF나 별도 모터 제어기는 추가하지 않는다. 닫기는 접근 완료 뒤 기존 `receiver_close` 단계에서만 한다.
- `tools/held_route_bridge.py`는 목표 각도와 실제 도착 각도를 기록하고, 열림 도착은 명령 이후 수신한 피드백으로 확인한다. 물체를 쥔 팔의 집게 목표와 게인은 변경하지 않는다.

검증: 관련 테스트 46개 통과. 현재 저장 장면의 면 6 놓기는 완전 열림 형상을 반영한 격리 MoveIt에서 인계 2회·놓기·홈 복귀까지 계획 성공(충돌 검사 9,948 표본). 이는 실물 인계 성공 판정과 별개다. 증거: `work/held-pose-20261109/open-tests.log`, `full-open-plan/face-6.json`.

실물 재시도 `20261109-170342-fb66a9`에서는 `receiver_open` 목표 270°·실측 271.09°, 접근 전·중 271.12° 유지가 확인됐다. 접근 끝 위치 오차는 기존 MoveIt 자세 재계획 후 1.656mm였다. **이후 닫기 단계에서 빈 집게가 끝까지 닫혔으므로 실제 인계/놓기는 아직 실패다.** 왼손목 촬영에는 시편이 받는 손가락 옆에 보인다. 미보정 카메라/실물 파지 기하의 불일치 원인은 별도 확인이 필요하며, 단순 허용값 확대나 토크 변경으로 해결됐다고 간주하지 않는다.

빈 받는 집게를 기존 수동 열기 서비스로 다시 열고, 기존 MoveIt 경로로 양팔 홈 복귀를 확인했다(각 관절 오차 1° 이내). 시편은 오른팔에 유지했고 motor owner PID 3282656 및 토크 유지, 오류 없음이다. 증거: `work/held-pose-20261109/full-open-home.log`, `full-open-empty-capture/color.png`, 실제 실행 작업공간의 `.runtime/grasp-search/20261109-170342-fb66a9/events.jsonl`.

## RViz Go Home (2026-11-10)

화면의 **Robot Home** 패널에서 `Left arm` / `Right arm` / `Both arms`를 고르고 **Go Home**을 누른다. 양팔은 왼팔, 오른팔 순서로 기존 MoveIt 경로 계획·충돌 검사·실물 전송 경로를 통해 홈으로 복귀한다. 집게 열림, 시편 부착 정보, 토크와 MIT 설정은 유지한다. 첫 팔이 실패하면 다음 팔을 실행하지 않는다.

클릭 요청 수락은 완료가 아니다. 패널의 `HOME_DONE`이 실측 홈 복귀 확인 결과이며, 기존 기준인 관절 오차 3도 이내를 확인한다. 실행 중 중복 요청은 거부하며, worker 연결이 없거나 상태가 오래되면 버튼을 비활성화한다. 기존 관절 범위/충돌/오류 잠금은 우회하지 않고 실패 이유를 표시한다. 창을 여는 것만으로 복귀하거나 모터를 켜지 않는다.

구현: `src/rebot_rviz_controls` RViz 패널 → `/grasp_search/home_left`, `/grasp_search/home_right`, `/grasp_search/home_both` (`std_srvs/Trigger`) → 기존 `tools/grasp_search.py` 작업 큐와 `return_scan_home()`. 별도 CAN 제어기를 만들지 않는다. 패널이 닫혀도 이미 수락된 이동을 자동 취소하지 않는다.

## 플래닝 S1·S2 Kd 10 (2026-11-10)

사용자 요청으로 양팔 S1·S2의 Kd를 모두 10으로 변경했다. S1 Kp 50, S2 Kp 150과 나머지 관절·집게 설정은 유지한다. `tools/hardware_sink.py::attach_resume()`의 `preserve_planning_support` 분기에만 적용하므로 일반 VR/Star Arm 기본 게인은 바뀌지 않는다. 실행 중 프로세스는 값을 메모리에 유지하므로 새 제어기 시작과 세션 생성 후 반영된다. 변경 당시 기존 owner에는 `left: motor 2 fault 16` 및 양팔 2번 제어 제외가 남아 있었으며, 이 변경에서 토크 OFF/ON·오류 리셋·모터 이동은 수행하지 않았다.

실물 적용 완료: 양팔 지지 확인 후 왼팔 CAN 링크·USB 드라이버·USB 장치를 재초기화했으나 모터 응답이 없어, 사용자가 왼팔 본체 전원 재시작과 CAN 연결 확인을 수행했다. 이후 기존 리셋 명령이 양팔 실제 stopped/fault-free 응답을 확인했고 리셋에 성공했다. 별도 토크 OFF 명령은 보내지 않았다. 새 owner PID 187681로 현재 자세 HOLD ON, 양팔 오류·제어 제외 없음, 중력보상 ready를 확인했다. 양팔 S1·S2 송신 MIT 패킷 모두 Kd 필드 6553(`0x1999`)으로 일치하며 새 플래닝 세션 설정은 Kd 10이다. Kp는 S1 50/S2 150 유지. MoveIt은 현재 유지 목표에 맞춰 기존 재준비 경로로 갱신됐으며 새 궤적은 실행하지 않았다. 증거: `work/planning-kd10-20261110/recovery/`.

후속 요청: 양팔 S2 Kd만 10→15로 복원하고 양팔 S1 Kd 10은 유지한다. Kp·다른 관절·집게 및 모터 내부 전류/토크 제한값은 변경하지 않았다. 변경 당시 실행 중 owner에는 `right: motor 2 fault 18`이 남아 있어, S2 복원값의 실물 적용은 다음 정상 재시작/세션 생성 때 이뤄진다.

S2 복원값 실물 적용 완료: 기존 리셋이 양팔 실제 stopped/fault-free 응답을 확인한 뒤 성공했다. 별도 토크 OFF 없이 새 제어기에서 현재 자세 HOLD를 재개했고, 양팔 S1/S2 송신 MIT Kd 필드는 각각 6553/9830(Kd 10/15), Kp 필드는 655/1966(기존 50/150)으로 확인했다. 오류 없음·중력보상 ready·양팔 tracking=false이며 모터 리밋 변경이나 새 궤적 실행은 하지 않았다.

## 2026-11-12 — 실물 RS 프로필과 모델 관절 범위 통일

기존 MoveIt URDF와 모터 출력 guard는 Seeed ROS URDF 범위(S1 ±2.8 rad, S2·S3 0~3.14 rad, S4·S5 ±1.57 rad, S6 ±3.14 rad)를 사용했다. 실제 Star Arm/LeRobot RS 프로필의 소프트웨어 제한과 달라 S3는 실물 텔레옵이 허용하는 180~200° 구간을 계획하지 못했다. 사용자 요청에 따라 기존 실물 프로필과 같은 값으로 통일했다. 이 값은 기계적 스토퍼를 실측한 결과가 아니다.

기준은 실제 editable 소스 `/home/jin/rebot_lerobot/lerobot-main/src/lerobot/robots/rebot_b601_follower/motor_family.py`의 `RS_PROFILE.joint_limits` 및 `joint_directions`(-1)이다. LeRobot public degrees를 native motor radians로 부호 반전하고 상·하한을 재정렬한다.

| 관절 | 기존 ROS 모델(°) | 적용 native/ROS 범위(°) | LeRobot public 범위(°) |
|---|---:|---:|---:|
| S1 | −160.43 ~ 160.43 | −145 ~ 145 | −145 ~ 145 |
| S2 | 0 ~ 179.91 | 0 ~ 170 | −170 ~ 0 |
| S3 | 0 ~ 179.91 | 0 ~ 200 | −200 ~ 0 |
| S4 | −89.95 ~ 89.95 | −80 ~ 90 | −90 ~ 80 |
| S5 | −89.95 ~ 89.95 | −90 ~ 90 | −90 ~ 90 |
| S6 | −179.91 ~ 179.91 | −90 ~ 90 | −90 ~ 90 |

`src/rebot_vr_mock/rebot_vr_mock/joint_limits.py`에 프로필과 변환을 두고, `model.py`가 생성 URDF에 적용하며 `hardware_hold.py`의 `BOUNDS`도 같은 값을 참조한다. RViz, MoveIt, IK 및 최종 출력 guard가 같은 범위를 사용한다. 원본 vendor URDF는 보존했다. 위치 부호/영점, 실측값, MIT 게인, 속도 제한, 집게 범위, 충돌 설정은 변경하지 않았다. 기존 범위 밖 시작점의 안쪽 방향 회복 처리는 유지한다.

검증: 모델·모터 gate·HOLD·보간·홈 회복 관련 62개 테스트 통과. S3 190°가 모델과 출력 gate를 통과하고 S6 91°는 거절됨을 확인했다. 설치된 LeRobot RS 프로필을 직접 로드해 여섯 관절의 부호 변환 결과와 모두 일치함을 확인했다. 소스 수정만으로 실행 중인 RobotModel은 바뀌지 않으므로 적용 시 세션을 정상 재시작해야 한다.

실행 적용 확인: 기존 HOLD를 보존하는 `rebot-planning restart --no-auto-reset-errors`로 한 번 재시작했다. MoveGroup과 `grasp_search_rviz`의 실제 `robot_description`을 각각 조회해 양팔 12개 관절 모두 표와 일치함을 확인했다. 기존 장면을 복원했고, 적용 후 `enabled=true`, `gravity_ready=true`, 양팔 `tracking=false`, `fault` 없음이다. 자동 이동·토크 OFF·오류 리셋은 실행하지 않았다. 증거: 작업공간 `work/rs-joint-limits-20261112/`의 `loaded-limits.json`, `restart.log`, 적용 전후 상태.

RViz 공 이동은 손끝 방향을 유지한다. 자동 방향 변경은 사용자 요청으로 비활성화했으며, 시험 기록은 [RViz 위치 우선 IK](rviz-position-ik.md)에 남겼다.


## 2026-11-17 시작 자세 각도 여유: 0.1°

`src/rebot_vr_mock/rebot_vr_mock/planning_home.py::recovery_planning_model()`의
시작 관측 여유를 1mrad(약 0.0573°)에서 **0.1°**로 맞췄다. 관절이 원래 한계
안에 있더라도 한계에 가까우면 같은 여유를 세션 URDF에 넣는다. 이후 ON 때 읽힌
각도가 최초 관측에서 바깥쪽으로 0.1° 이하 달라져도, 해당 세션 모델 범위 안에서
처리할 수 있다. 기존 회복 상한 0.05rad는 유지한다.

이 여유를 Python의 재시작 판정에만 더해서 건너뛰지 않는다. 실제 MoveIt이 읽는
세션 URDF에도 같은 값이 들어가므로, 라이프사이클 검사는 통과하고 내부 시작
상태 검사는 다시 거절하는 불일치를 피한다. `check_held_bounds()`는 생성된
범위를 그대로 검사한다. 원본 URDF와 원래 범위로 돌아오는 방향만 허용하는
최종 경로·모터 검증은 유지한다.

이는 시작 자세의 샘플 차이에 대한 기준이다. 관절 도착 허용값, MIT 게인,
모터 피드백 시간 제한을 함께 바꾸지 않는다. 양팔·상한/하한의 0.0355°, 0.0999°,
0.1° 통과와 0.1001° 거절, 기존 재시작 절차를 포함한 관련 테스트 48개 통과.
검증 자료는 작업 루트 `work/start-angle-tolerance-20261117/`에 저장했다.


## MTC 집게 시작 실측과 명령 범위 분리 (2026-11-17)

웹 `Teaching_Replay`는 저장 자세 이동과 왼팔 집게 열기를 완료한 뒤 오른팔 열기에서 반복 실패했다. 실행 프록시의 `Gripper motor target outside 0..270 degrees` 경고와 실패 시각이 일치했다. 오른팔 집게 실측은 약 272.24°이고 열기 명령은 270°였다. MTC가 실측 위치를 경로 첫 점에 넣었는데, 기존 코드는 이 시작점까지 새 명령처럼 검사했다.

- `src/rebot_vr_mock/rebot_vr_mock/planning_gripper.py`: 실측을 보존하는 두 손가락 좌표 변환 `trajectory_position()`과 명령 범위를 검사하는 `trajectory_target()`을 분리했다.
- `tools/planning_gripper_execution.py`: 일반 집게 실행은 원래부터 마지막 열림 목표 하나만 기존 CAN owner에 보낸다. 경로 전체의 유한값·손가락 결합·시간 검사는 유지하고, 0~270° 명령 범위 검사는 실제 전송하는 마지막 목표에 적용한다. 시간에 따라 모든 점을 전송하는 티칭 궤적 재생의 범위 검사는 변경하지 않았다.
- `tools/hardware_sink.py`: 중력 입력 대기 중 기존 집게 HOLD를 새 목표로 재전송하면 같은 범위 오류가 발생했다. 이때 집게의 추종 상태만 해제하고 목표·감쇠·토크를 유지하여, 범위 밖 실측 HOLD의 재검사나 현재 위치 재캡처를 막았다. 중력 입력이 돌아온 뒤에도 새 명령이 없으면 기존 HOLD를 유지한다.

실측값을 자르거나 영점을 변경하지 않으며, 새 목표의 0~270° 범위와 기존 모터 보호는 유지한다. 오른팔 실측 272.24°→270°, 닫힘 부근 음수→0°, 잘못된 최종 목표 거절을 재현한 실행 테스트 20개와 중력 대기·HOLD·토크 유지 회귀 테스트 55개가 통과했다. 증거와 변경 전 파일은 `work/gripper-mtc-start-20261117/`에 있다. 이 검증은 모의 CAN/서비스 기반이며 실물 전체 작업의 성공을 의미하지 않는다.

## MTC 재현 후 추가 수정: 작은 집게 이동·양팔 경로·UTM 확인 (2026-11-17)

위 시작점 검사 수정만으로 실제 작업은 해결되지 않았다. 실제 MTC 솔버와 현재 로봇 모델·PlanningScene·저장 자세로 다시 재현하여 다음 원인을 확인했다.

### 집게 최종 목표가 시작점으로 바뀌던 문제

`src/rebot_bt_console/src/motion.cpp`의 `JointInterpolationPlanner` 기본 시간 파라미터화는 `min_angle_change=0.001`을 사용한다. 손가락 좌표는 rad가 아니라 m라서, 열린 위치 근처의 1mm 미만 이동이 생략됐다. 오른쪽 실측 0.047514293m에서 열기 0.047123890m를 요청해도 시작 위치 하나만 결과에 남았고, 최종 모터 목표가 272.24°가 되어 실행기가 거절했다. 왼쪽도 같은 생략 현상이 있었지만 시작 위치가 명령 범위 안이라 성공처럼 보였다.

`include/rebot_bt_console/gripper_planner.hpp`의 공통 생성 함수를 열기/닫기 및 저장 집게 복원 단계에 사용한다. 집게 전용 TOTG 설정은 `path_tolerance=1e-6`, `resample_dt=0.01`, `min_angle_change=1e-8`이다. 작은 이동도 요청한 끝점까지 남긴다. 모터 각도 범위·영점·감쇠·토크 설정은 그대로다. `test/gripper_planner_test.cpp`는 실제 MTC 경로를 생성하며 수정 전에는 1점 경로로 실패하고 수정 후에는 두 실측 사례 모두 시작점·끝점 검사를 통과한다.

### 양팔 계획과 후처리의 충돌 검사 일치

저장 자세 1·2·3·HOME 자체는 현재 장면에서 충돌이 없었다. 하지만 기존 양팔 OMPL 설정이 없어서 기본 설정으로 계획했고, 이후 TOTG의 `path_tolerance=0.1` 경로 변경 뒤 최종 검증에서 UTM 상부–오른쪽 카메라 마운트 또는 양팔 집게끼리의 새로운 겹침으로 거절됐다. 이는 모터 오류나 관절 도착 오차와 별개다.

`src/rebot_vr_mock/rebot_vr_mock/planning_home.py::measured_home_planning()`에 `both_arms`의 RRTConnect 설정과 `longest_valid_segment_fraction=0.001`을 명시하고, 계획 후 TOTG의 `path_tolerance`를 `0.001`로 줄였다. 전자는 관절 공간 최대 범위에 대한 검사 간격 비율이며 1mm라는 뜻이 아니다. 후자는 팔 회전 관절 공간의 경로 변경 허용량이다. 기존 `HomeContactValidation`과 `ValidateSolution`은 유지한다. RViz 플래닝과 웹 MTC는 같은 설정을 사용하며 VR 제어 설정은 바꾸지 않는다.

`console/runtime/planning_parameters.py`는 기존 MoveGroup에서 모델·OMPL 설정과 함께 `planning_physical_execution`, `planning_home_contact_tolerance_m`, `planning_recovery_*`도 읽는다. 복구 한계와 홈 접촉 검증이 웹에서 다른 기본값으로 실행되지 않도록 한다. MTC의 각 단계는 현재 `/get_planning_scene`를 조회한다. MoveGroup의 `planning_hold_start`는 복사하지 않는다. MTC는 이미 현재 유지 목표로 시작 장면을 구성하며, 내부 연결 단계까지 외부 현재 상태로 덮어쓰면 안 된다.

### UTM 갱신 확인 및 남은 실측 보정

현재 `/utm/status`의 serial 간격 273.68mm, 화면에 적용한 간격, `/get_planning_scene`의 충돌 메시 6개를 비교했다. 예상 좌표와 실제 충돌 메시 정점 오차는 부동소수점 수준이었다. UTM은 큰 바운딩박스 하나가 아니라 부품별 표면 메시를 사용한다. 홈 복귀도 최신 MoveGroup 장면과 최종 충돌 검증을 거친다.

다만 `placement_calibrated=false`이다. 플래튼 **간격** 갱신이 맞는 것과 UTM **전체 설치 위치·형상**이 실물과 맞는 것은 다르다. 현재 테이블과의 10mm 틈 등은 배치 가정값이며, 이번 수정에서 실측 없이 모델을 이동하거나 충돌 형상을 축소하지 않았다.

검증 자료: 작업 루트 `work/mtc-failure-20261117/`. 현재 장면을 복제한 별도 ROS 도메인에서 저장 자세 `1→2→3→HOME→1`을 계획하고, 실행 이미지를 빌드해 집게 실제 MTC 회귀 검사를 수행했다. live MoveGroup의 계획 서비스는 시작점을 실제 유지 목표로 치환하므로, 서비스 계획 성공을 저장 자세 사이의 이동 성공으로 간주하지 않는다. 이번 확인에는 실물 궤적 실행·토크 OFF·오류 리셋이 포함되지 않는다.


## 이동 구간 충돌 여유 — 2026-12-02

현재 기본값은 사용자 요청에 따라 `planning_transit_clearance_m: 0.0` (**추가 여유 비활성화**)이다. 2026-12-02에 추가했던 10mm 여유를 같은 날 제거했다. 원래 충돌 형상·충돌 검사와 최종 경로 검증은 유지하며 속도·파지/배치 목표·저울 및 UTM 놓기 간격은 바꾸지 않는다. 새로 Plan하는 경로부터 반영되며 이전 계산 경로에 소급 적용되지 않는다.

2026-11-18에도 추가 여유가 0으로 비활성화되어 있었다. 아래는 추가 여유 기능과 검증 이력이며, 현재 일반 이동 구간의 추가 여유는 0mm다.

플래닝 전용 OMPL 경로에 `planning_transit_clearance_m: 0.020`(20mm)을 적용했었다.
공간상의 표면 간 최소 간격을 검사하며 관절각, 속도, MIT 게인, 토크 처리,
시작·목표 자세를 변경하지 않는다. RRTConnect가 경로를 탐색하는 동안 적용하고,
시간 보간 이후에도 기존 경로 검사에서 같은 규칙을 검증한다.

- 대상: UTM·저울 등 월드 물체, 테이블·바닥 같은 고정 모델 링크, 반대쪽 팔.
  장착된 소프트 집게와 파지 물체도 포함한다. 기존 ACM의 명시적 허용은 유지한다.
- 같은 팔 내부의 고정 간격에는 추가 20mm를 강제하지 않는다. 기존 자기충돌 및
  접힌 홈의 제한적 복구 규칙은 그대로 적용한다.
- 시작 또는 목표에 가까운 상태에서는 추가 여유를 smoothstep으로 0→20mm 또는
  20→0mm로 전환한다. 0은 **추가 여유가 0**이라는 뜻이며 실제 충돌 허용이 아니다.
- 전환 거리는 `planning_clearance_transition_rad: 0.15`(약 8.6°),
  직선/위치 제약은 `planning_clearance_transition_m: 0.05`이다. 관절 목표에서는
  제약 관절의 최대 정규화 거리로 판단한다. 경로 시간이나 마지막 몇 개 점으로
  판단하지 않아 샘플 수 변경에 영향을 받지 않는다. 짧은 이동은 전 구간이
  전환 구간일 수 있다.
- 목표 허용오차는 중심점 오차를 갑자기 0으로 자르지 않고, 허용 영역을 벗어난
  거리로 계산한다. 관절은 위·아래 허용각, 회전은 축별 허용각을 각각 뺀다.
  위치 목표는 구·박스·원기둥 영역까지의 정확한 최단거리 중 최소값을 사용한다.
  위치 목표 영역으로 mesh/cone를 지정하면 명시적으로 계획을 거절한다.
  이는 충돌 물체의 형상 제한이 아니며 UTM·집게 등의 충돌 메시는 그대로 지원한다.
- `planning_transit_clearance_m: 0.0`은 추가 여유만 비활성화한다.
- MoveGroup과 웹 콘솔 MTC가 같은 파라미터를 사용한다. VR 구성에는 추가하지 않는다.

구현: `src/rebot_pinocchio_kinematics/src/transit_clearance.hpp`,
`clearance_ompl_planner.cpp`, `home_contact_validation.cpp`; 구성은
`src/rebot_vr_mock/rebot_vr_mock/planning_home.py`에서 설정한다.
공유 PlanningScene 자체는 변경하지 않고 요청별 복제 장면에
StateFeasibilityPredicate를 설정한다.

근거: [MoveIt PlanningScene 추가 상태 유효성 검사](https://moveit.picknik.ai/main/doc/examples/planning_scene/planning_scene_tutorial.html),
[MoveIt Jazzy OMPL validity checker](https://github.com/moveit/moveit2/blob/jazzy/moveit_planners/ompl/ompl_interface/src/detail/state_validity_checker.cpp),
[MoveIt Jazzy FCL distance callback](https://github.com/moveit/moveit2/blob/jazzy/moveit_core/collision_detection_fcl/src/collision_common.cpp).

10mm 설정 당시 검증: 정책 회귀 검사 22개와 관련 Python 검사 46개를 통과했다. 복제한 실제 장면에서
저장 자세 `1→2→3→HOME→1`의 네 경로가 모두 성공했으며, 반환 경로 총 3,471개 점을
검사했다. 시작 자세는 그대로이고 최종 관절 오차는 각 경로에서 0.0001rad 미만이다.
완전한 10mm 여유가 적용되는 점과 양끝 전환 구간을 따로 검사했다.
검증 중 실물 궤적 실행이나 토크 OFF는 하지 않았다.
자료: 작업 루트 `work/transit-clearance-20261118/verification.json` 및 `transit-audit.log`.

이후 사용자 요청으로 이동 경로 여유만 10→20mm로 변경했다. 시작·목표의 전환 규칙과 전환 거리, 형상 및 제어값은 유지한다. 당시 MoveGroup과 MTC의 파라미터에도 적용했다. 위 경로 검증 수치는 변경 전 10mm 결과다. 이후 추가 여유를 0.0으로 비활성화했으며, 현재 적용 상태는 이 절의 첫 문단을 따른다.


## 그리퍼 실측 개폐 폭

`rebot-planning gripper-calibrate show|sample|fit|apply|clear-samples --arm left|right`로 관리한다. `sample`만 `--width-mm`를 받는다. 측정하는 두 면, 명령 예시, 적용 시점은 [그리퍼 실측 환산](gripper-assets.md#2026-11-18-실측-개폐-폭-환산)과 [명령 치트시트](commands-cheatsheet.md)에 정리했다. 모터를 자동으로 움직이지 않으며 실제 측정 없이 보정을 적용하지 않는다.


## 2026-12-01: 공통 MTC 시작값과 중복 검사 제거

그리퍼 끝단 측정값이 모델 한계를 약 0.0049 mm 넘는 것 때문에 반대쪽 팔의
네이티브 MTC 실행과 그리퍼 닫기가 거절되던 문제를 수정했다. 사용자가 지정한
**0.1 mm**를 그리퍼의 계획 시작 상태에만 적용한다. 경계 밖 오차가 이 범위
이내이면 계획용 복사본을 경계로 맞추며, 원시 엔코더 값·팔 관절·저장 목표·
모터 명령 한계는 변경하지 않는다. 기존 MoveTo/그리퍼와 GraspNet 플래너도
같은 함수를 사용한다.

추가된 네이티브 실행기의 전체 관절 범위 검사, 측정값/유지 목표 이중 비교,
계획 후 장면 재조회와 전 구간 재검사, 재검사 도중 값 변경 거절을 제거했다.
기존 노드처럼 MTC가 계산한 해를 기존 실행 액션에 전달한다. 사용자 작성
장면 변경만 전달하는 처리와 0.1 mm 시작값 정규화는 유지한다.

MoveIt 플래너의 기본 관절 한계·충돌 검사, 명시한 keepout과 작업 데이터 형식
검사, 실행기의 취소·모터 오류 정지는 유지한다. 기존 작업 정의·순서·속도·
보정값은 바꾸지 않는다. 이 수정 확인은 격리된 모의 실행기로 수행하며 실제
팔 동작과 구분한다.

파지 후 raw 변화 0.11 rad 중단 검사도 테이블/프린터 경로에서 제거했다. 현재 남은 검사와 실행기 적용 내역은 [전체 검사 목록](mtc-execution-checks-2026-12-01.md)을 참조한다.
