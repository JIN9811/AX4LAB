# 실물 직접 티칭과 자세 저장

2026-11-13. 실제 팔을 손으로 움직여 자세를 저장하고, 그 자세를 MoveIt 목표로 사용하는 기능이다. 기존 플래닝 모터 제어기 안에 추가했으며 별도의 CAN 제어기를 띄우지 않는다. 실행 시 자동으로 티칭 모드에 들어가지 않는다.

## 사용

일반 `rebot-planning start`로 플래닝을 시작하면 RViz에 **Teaching** 패널이 함께 표시된다. 새 코드 최초 반영 뒤에는 기존 세션이 실행 중인 경우 정상 종료·시작이 필요하다.

1. 이동을 끝낸 상태에서 `Left arm`, `Right arm`, `Both arms`를 선택한다.
2. `Start teaching`을 누르고 실제 상태가 `ACTIVE`가 될 때까지 기다린다. 처음에는 현재 자세가 잠긴 상태다. 손으로 움직이기 시작하면 FOLLOW로 전환하며 0.5초 동안 부드러운 게인으로 바뀐다. 원하는 자세에서 움직임을 멈춘 채 지지하고, 패널의 `ACTIVE / LOCKING`이 `ACTIVE / LOCKED`로 바뀐 뒤 손을 놓는다. 조용한 상태 0.15초 확인 후 0.5초 동안 원래 HOLD 게인으로 돌아오므로 필터 지연을 포함하면 대략 0.7초 이상 걸릴 수 있다. 시간만 세기보다 실제 LOCKED 표시를 확인한다.
3. `Save current pose`를 누른다. 이름을 비우면 `pose_001`, `pose_002` 순으로 자동 지정한다. 기존 DB의 가장 큰 `pose_숫자` 다음 번호를 사용하므로 재시작 뒤에도 이어진다. 직접 입력한 이름은 그대로 사용하며 기존 이름을 덮어쓰지 않는다. 자동 저장 후 입력칸은 빈 상태를 유지하고, 결과 메시지에 저장된 이름을 표시한다.
4. `End teaching → Hold here`를 누르면 약 0.5초 동안 원래 MIT 게인으로 돌아가 현재 위치를 지지한다.
5. MotionPlanning의 **Stored States**에서 목록을 새로 고침하고 저장한 자세를 Goal로 불러와 `Plan`으로 경로를 확인한 뒤 `Execute`한다. 저장은 자동 이동·자동 반복을 실행하지 않는다.

### 집게 열기·닫기

Teaching 패널의 **Left gripper / Right gripper**에 각각 **Open / Close** 버튼이 있다. 위쪽 팔 선택과 무관하게 버튼에 적힌 팔의 집게만 조작한다. 여기서 Open/Close는 집게 열기/닫기이며 모터 토크 ON/OFF가 아니다. 팔 티칭·HOLD와 다른 집게는 그대로 유지하고, 기존 집게 임피던스·토크 한도를 사용한다. 요청 응답의 Accepted는 접수이며 실제 동작 완료를 의미하지 않는다. 화면의 실측 집게 상태 또는 실물로 확인한다.

버튼은 건강한 토크 ON 상태, 최신 실측과 준비된 서비스에서 사용할 수 있다. 실행 중인 trajectory, 티칭 진입/종료 전환, 오류·토크 OFF에서는 요청을 거절한다. 응답이 없으면 자동 재전송하지 않는다. 티칭 종료 버튼은 집게 응답 대기와 별개로 계속 사용할 수 있다.

연결은 `/hardware/teach_gripper/left`, `/hardware/teach_gripper/right`의 `std_srvs/srv/SetBool`이며 true=열기, false=닫기다. 기존 CAN owner가 대상 `GripperSession`의 목표만 갱신하고 다음 제어 주기에 전송한다. 기존 일반 플래닝 집게 경로는 티칭 중 차단을 유지한다. 별도 모터 연결이나 팔 재시작을 하지 않는다.

팔 선택은 **어느 팔을 손으로 움직일지** 정한다. DB에는 양팔과 양쪽 그리퍼가 모두 포함된 실측 스냅샷을 저장한다. 한 팔만 이동시키려면 그 팔의 planning group을 선택해 목표를 사용한다. RViz의 로봇 표시도 기존 `/hardware/joint_states` 실측 경로를 그대로 쓴다.

```bash
# 플래닝이 실행 중일 때 사용. 이 명령들은 모터를 자동으로 켜거나 리셋하지 않는다.
rebot-planning teach-start --arm left

# 손으로 맞춘 현재 실측 자세 저장. 같은 이름 덮어쓰기는 거절한다.
rebot-planning teach-save --arm left --name utm_entry

# 토크 OFF 없이 현재 위치 HOLD로 복귀. right 또는 both도 가능하다.
rebot-planning teach-stop --arm left

# 실제 ENTERING / ACTIVE / EXITING / HOLD 상태 확인
rebot-planning status
```

시작/종료 명령의 성공 응답은 **전환 요청 접수**다. 실제 전환 완료는 패널 또는 `status`의 `teaching`에서 확인한다. 통신 타임아웃 때 무조건 같은 명령을 재전송하지 않고 현재 상태를 먼저 확인한다.

## 제어 방식과 변경 이유

기존 구현은 ACTIVE에서 매 주기 실측을 새 목표로 사용하고 `Kp=2`, `Kd=1`로 낮췄다. 진입 전의 위치 오차가 만들어 주던 지지 토크도 없앴으므로, 중력보상 잔차로 처진 위치를 계속 새 목표로 받아들였다. 이 방식은 2026-11-13에 교체했다.

현재는 [Seeed 속도 잠금 예제 10, 고정 커밋 6415d431](https://github.com/Seeed-Projects/reBotArm_control_py/blob/6415d43130d1e143c70dc106096a857ac5556f81/example/10_gravity_compensation_lock.py)의 움직임/정지 판정을 사용한다. 두 팔은 독립된 상태와 타이머를 가진다.

| 상태 | 목표·게인 |
|---|---|
| ACTIVE / LOCKED | 목표각을 고정하고 진입 직전의 팔별 HOLD 게인으로 지지 |
| ACTIVE / FOLLOW | 실측을 따라가며 Kp 8, Kd 1로 0.5초 smoothstep 전환 |
| FOLLOW → LOCKED | TCP 속도가 0.02m/s와 0.04rad/s 미만으로 0.15초 유지되면 목표각을 고정하고 원래 HOLD 게인으로 0.5초 전환 |
| End teaching | 현재 자세의 지지 토크를 보존하며 원래 게인으로 복귀 |

LOCKED에서 TCP 속도가 0.04m/s 또는 0.08rad/s를 넘으면 FOLLOW로 바뀐다. 재잠금 게인 전환 중에는 다시 잠금을 풀지 않는다. RS의 `mechVel` 대신 기존 `MeasuredKinematics`의 실제 TCP 위치·회전을 샘플 시간으로 차분하고 0.03초 저역통과 필터를 적용한다. TCP 원점에서의 속도 크기를 사용하므로 양팔 베이스 위치/고정 45° 회전에 영향을 받지 않는다. 0.1초보다 큰 샘플 간격은 손으로 미는 동작이나 정지 시간으로 계산하지 않으며, 적분도 진행하지 않는다.

공식 예제와 다른 점은 **LOCKED에서 기존 HOLD 게인을 복원하는 것**이다. 공식의 낮은 Kp 8을 정지 중에도 유지하면 가상 모델에서 0.2Nm 잔차를 손으로 민 동작으로 오인해 FOLLOW가 됐다. 기존 HOLD 게인을 사용하면 같은 검사에서 ±0.2/±0.6Nm의 잔차가 추가돼도 LOCKED가 유지됐다. 이는 해당 가상 모델 검증이며 실제 전체 작업영역의 하중 검증을 대신하지 않는다.

진입 시 `Kp × (이전 목표−실측)`를 지지 보정분으로 보존한다. LOCKED에서만 위치 오차에 Ki 1을 적용하고 추가 적분은 축당 ±0.3Nm로 제한한다. FOLLOW에서는 적분을 멈추되 갑자기 제거하지 않는다. 적분에는 지지 보정 오프셋을 포함하지 않아 오프셋 자체가 누적되지 않는다. 지지 보정·적분·전환의 일시적 저항은 동등한 `torque/Kp` 목표 오프셋으로 표현한다. 따라서 기존 부분 CAN 전송 실패/종료 복구가 마지막으로 실제 전송한 MIT 값을 그대로 보존한다. DB에는 오프셋이 아닌 실측 자세만 저장한다.

중력 모델과 배율, 일반 플래닝 게인, 집게 제어는 변경하지 않았다. 이 보정분은 티칭 진입 자세의 기존 위치 지지를 유지하는 값이며 **실측 질량/무게중심 보정값이 아니다**. 속도만으로 손의 힘과 모든 외란을 완전히 구분할 수는 없다. 초기 움직임에는 기존 HOLD의 저항이 있다. **FOLLOW 중 손을 놓으면 보상 잔차에 따른 움직임이 FOLLOW를 계속 유지할 수 있으며 자동 정지를 보장하지 않는다.** 따라서 원하는 자세에서 먼저 멈춘 채 지지하고 패널의 `ACTIVE / LOCKED`를 기다리거나, `End teaching → Hold here`로 종료한 뒤 실제 `HOLD` 표시를 확인한다. `LOCKING`은 아직 원래 게인을 복원하는 중이다.

티칭 중에는 외부 arm/gripper 이동 요청을 막고, 다른 팔과 집게는 기존 지지를 유지한다. 집게의 기존 파지 오차와 임피던스 상태를 초기화하지 않는다. 종료 후에는 기존 목표를 비우고 플래닝의 idle 상태를 새로 확인한 뒤 새 요청만 받는다. 이전 trajectory를 자동 재개하지 않는다.

## 파일과 인터페이스

| 경로 | 추가된 역할 |
|---|---|
| `src/rebot_vr_mock/rebot_vr_mock/teaching.py` | ENTERING → ACTIVE → EXITING → HOLD 전환과 지지 항 보존 |
| `tools/hardware_sink.py` | 기존 모터 owner의 `/hardware/teach/{left,right,both}` SetBool, 전제 조건·명령 분리·상태 보고 |
| `src/rebot_vr_mock/rebot_vr_mock/hardware_hold.py` | 관절별 마지막 전송 MIT tuple 기록. 티칭 도중 일부 전송만 실패해도 미전송 게인으로 복구값을 계산하지 않음 |
| `src/rebot_rviz_controls/src/teaching_panel.cpp` | RViz 시작·실측 저장·종료 및 실제 상태 표시 |
| `src/rebot_rviz_controls/src/teaching_store.cpp` | `/teaching/save`에서 실측 RobotState와 출처 저장 |
| `tools/physical_planning.launch.py` | 기존 모델·warehouse 설정으로 저장 노드 실행 |
| `config/planning.rviz`, `config/grasp-search.rviz` | 기존 화면에 Teaching 패널 추가 |
| `tools/planning.py`, `tools/planning_ros.py` | `teach-start`, `teach-save`, `teach-stop` 명령 |

`/teaching/save`는 `rcl_interfaces/srv/SetParameters`이며 `state_name:string`, `arm:string` 두 항목을 한 저장 요청으로 받는다. `state_name`이 빈 문자열이면 저장 서비스가 기존 이름을 조회해 다음 순번을 결정한다. 실제 저장은 MoveIt `RobotStateStorage`의 공개 API를 쓴다. 설정은 `config/warehouse.yaml`, DB는 컨테이너 `/workspace/.runtime/warehouse/moveit.sqlite3`, 실제 작업공간에서는 `.runtime/warehouse/moveit.sqlite3`다. 기존 Stored States와 같은 DB다.

새 이름만 허용하며, 최근 250ms 이내의 완전한 실측 관절값·그리퍼값을 요구한다. 목표값인 `/hardware/accepted_targets`를 저장하지 않는다. `teaching_snapshots`에는 선택 팔, 원본 토픽, 측정·저장 시각, 모델 URDF/SRDF 해시, 모터 상태를 함께 기록한다. 저장 직후 DB에서 다시 읽어 일치 여부를 확인한다. 다른 외부 warehouse 작성자까지 원자적 중복 방지가 되는 것은 아니므로 동일 이름을 동시에 만들지 않는다. 자세 저장 뒤 메타데이터 쓰기만 실패하면 이미 저장된 사실을 응답에 명시한다.

## 오류·종료와 검증 범위

티칭 시작은 기존 플래닝 owner, 정상 ON 상태, 이동 종료, 최신 실측, 준비된 최신 중력보상이 필요하다. 토크 ON·오류 리셋·영점 설정을 대신 실행하지 않는다. 시작 전에 정상 HOLD 복원 스냅샷에서 티칭 팔을 제외해, 비정상 종료 뒤 낮은 게인의 목표를 정상 게인으로 잘못 복구하지 않게 한다.

중력 입력 오류나 모터 오류는 기존 오류 경로로 처리하고 건강한 관절은 HOLD 복귀를 시도한다. 토크 OFF 명령은 보내지 않는다. 일부 CAN 전송 실패 때에는 관절별 마지막 전송값으로 복구 전환을 계산한다. 전송 함수 반환은 버스 제출을 뜻하며, 별도 응답 검사는 기존 HoldSession에서 수행한다. ACTIVE/HOLD 완료 상태는 전송 성공 뒤에만 게시한다.

정상 프로세스 종료 때에도 최신 실측으로 원래 게인을 복원하고 CAN을 닫는다. 피드백이나 전송이 실패하면 완료로 기록하지 않고 해당 팔의 정상 복원 스냅샷도 저장하지 않는다. 강제 종료·전원 차단은 이 정리 절차를 실행할 수 없다. 통신 상실 자체를 소프트웨어가 물리적으로 지지해 줄 수 있다는 뜻은 아니다.

개발 검증은 실물·VR 없이 수행했다: 가짜 CAN의 실제 MIT 인수와 실패 경로, 기존 토크/플래닝 회귀, 격리된 ROS/Qt 패널과 SQLite 저장·재조회. 실물 손 안내의 가벼움, 설치·툴 질량에 따른 중력모델 오차는 아직 검증하지 않았다. 직접 티칭 중 손으로 만드는 경로에는 MoveIt 충돌 검사가 개입하지 않으며, 저장한 자세로 자동 이동할 때는 기존 MoveIt 경로 계획을 거친다.

## 2026-11-13 실물 확인: 표시 오류와 티칭 중 드리프트

티칭 ACTIVE 진입 후 외부 관절 목표를 무효화하면서 `lease.reference_time=-inf`가 된다. 이를 상태 JSON의 `reference_age_ms=Infinity`로 그대로 발행해 Qt JSON 파서가 메시지 전체를 거절했다. 실물은 ACTIVE인데 RViz의 저장·종료 버튼과 상태 표시가 멈추는 원인이었다. 이제 출력 경계에서는 해당 진단값을 `null`로 보내며, 내부 lease 무효화와 모터 제어는 변경하지 않는다. readiness와 broker도 null을 처리한다. 재현 회귀는 실제 티칭 진입의 파일·ROS payload를 엄격한 JSON 파서로 검사한다.

RViz의 Teaching 패널이 저장된 도킹 배치에 없어서 자동으로 세로로 쌓이며 창 최소 높이가 1012px가 됐다. 1920×1080 화면의 작업영역은 (0,32)–(1920,1022), 타이틀바를 뺀 본문 최대 높이는 953px다. Teaching을 오른쪽 Views와 같은 탭 그룹에 넣어 최소 높이를 771px로 낮추고, `config/grasp-search.rviz`에 본문 1920×953 배치를 저장했다.

사용자가 오른팔 2번의 자발적 움직임, 왼팔 하중 자세의 처짐을 보고했다. 이는 표시 오류와 별개다. 당시 ACTIVE는 매 주기 실측을 목표로 사용하므로 중력모델·마찰·하중 오차에 따른 이동도 새 목표로 받아들인다. 따라서 손을 놓았을 때의 위치 잠금 기능은 없다. 양팔 티칭을 종료해 원래 게인의 현재 자세 HOLD로 복귀했고 토크 OFF·오류 리셋은 보내지 않았다.

HOLD에서 3초 동안 기존 CAN 명령/응답을 수동 수신했다. 각 축 150개 명령과 150개 응답이 관측됐으며, 오른팔 J2/J3의 feedforward는 0.712/7.223Nm, 보고 토크는 0.778/7.450Nm였다. 왼팔 J2/J3는 -2.619/7.069Nm와 -3.220/7.729Nm였다. 이 차이는 위치 유지 항·마찰·추정 오차 등을 포함하므로 질량 오차나 보상 배율로 바로 환산하지 않는다. HOLD 관측 구간의 각도 범위는 해당 축들 모두 약 0.022°였고 fault=0이었다. 원시 근거는 작업공간 `work/teaching-diagnosis-20261113/hold-passive-can.json`이다.

표시 오류 수정은 기존 지지 목표/토크를 보존한 owner 정상 재연결로 반영했다. 재연결 전후 12축 실측 차이는 최대 약 0.009°였고, RViz와 MoveIt은 재시작하지 않았다. 티칭 게인·중력 모델·자동 잠금 알고리즘은 이 수정에서 바꾸지 않았다. 실물 티칭 드리프트 해결 및 하중별 보정 완료를 의미하지 않는다.

이후 구현의 비교 기준은 같은 [Seeed 고정 커밋의 속도 잠금 예제](https://github.com/Seeed-Projects/reBotArm_control_py/blob/6415d43130d1e143c70dc106096a857ac5556f81/example/10_gravity_compensation_lock.py)다. 이 예제는 정지 중 목표각을 유지하고 움직일 때 추종하며, 정지 중 제한된 적분 보상을 사용한다. 속도만으로 사용자의 힘과 중력 오차에 의한 이동을 완전히 구분할 수는 없으므로, 실물 보정 없이 적용하면 처짐이 해결된다고 단정하지 않는다.

### 잠금 검증의 범위

1축 가상 모델에서 새 자세를 손으로 지지한 상태를 모사해 잠금 게인을 모두 복원한 뒤, ±0.2/±0.6Nm의 추가 잔차를 적용했다. 해당 모델에서는 잠금을 유지했고, 3초 변위는 최대 약 0.076°/0.228°였다. 이는 실물 예측값이나 작업영역 전체의 보정 완료를 뜻하지 않는다. 반대로 FOLLOW 중 바로 손을 놓는 모델에서는 0.2Nm 잔차만으로도 추종이 계속돼 이 동작을 지원 가능한 자동 잠금으로 취급하지 않는다. 소스의 `motion=LOCKED`는 복원 시작부터 나타날 수 있으므로 `lock_ready=true`가 된 경우에만 RViz에 LOCKED로 표시한다.

### 이번 수정의 반영 결과

실제 실행 작업공간과 배포 저장소의 해당 소스·문서를 일치시켰다. 관련 Python 회귀 187개와 격리된 Qt/ROS 패널 검사(7/7)가 통과했다. 실물 제어기는 기존 HOLD 스냅샷을 보존해 재연결했으며 토크 OFF·리셋·자동 티칭 시작을 보내지 않았다. 전후 12축 각도 차이는 최대 약 0.0073°였고 양팔 HOLD·fault 없음·중력 입력 준비 상태를 확인했다. 새 상태 표시를 위해 RViz만 한 번 다시 열었으며 MoveIt 프로세스는 유지했다. 실물 손 안내와 새 자세에서의 잠금 동작은 아직 사용자가 검증하지 않았다. 근거 로그: `work/teaching-lock-20261113/`.

반영 후 외부에서 티칭이 시작된 상태를 읽기 전용으로 관측했다. 왼팔 자세가 변경된 뒤 약 5초 동안 양팔 ACTIVE/LOCKED 및 lock_ready=true가 유지됐고 fault는 없었다. 관절값 범위는 왼팔 최대 0.0242°, 오른팔 최대 0.0132°였다. 이때 사용자가 손을 놓았는지 여부는 확인하지 않았으므로 손 안내·손을 놓은 상태의 하중 검증 완료로 해석하지 않는다. 원시 상태 기록: `work/teaching-lock-20261113/live-teaching-observation.json`.


## 실측 트래젝토리 녹화와 다른 GUI (2026-11-17)

Teaching 패널의 이름과 팔을 선택하고 **Record**를 누른다. 실제 티칭은 기존 Start/End teaching 버튼을 사용한다. **Stop & save**는 녹화를 저장하고, **Cancel recording**은 진행 중 녹화만 폐기한다. 둘 다 팔 이동·토크·티칭 모드를 변경하지 않는다. 현재 포즈 저장은 녹화와 별개로 사용할 수 있다.

녹화 노드는 RViz와 별개로 플래닝 launch에서 실행한다. `/hardware/joint_states`를 읽고 선택 팔의 6개 관절과 두 집게 변수를 모두 보관한다. 각 관절의 모델 단위를 기록하며 음수 값을 자르지 않는다. 소실·오류가 있는 구간을 임의 보간해 정상 녹화로 만들지 않는다. 패널을 다시 열어도 노드의 현재 녹화 상태를 조회한다. 저장 위치·한도·재생 조건은 [task-console.md](task-console.md), 웹/CUI/Python 연동은 [gui-connector.md](gui-connector.md)를 따른다.
