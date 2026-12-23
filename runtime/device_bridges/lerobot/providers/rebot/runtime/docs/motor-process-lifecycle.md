# 모터 연결을 세션과 1회 명령에 한정 — 2026-10-15

## 2026-12-02 리셋 요청 거부와 집게 회전수 수정

`reset_errors`는 선택 모터의 실제 OFF 확인을 모두 끝낸 뒤에만 HOLD/수동 활성화 상태를 변경한다. ON/HOLD라서 거부한 요청은 응답만 실패하며 새로운 모터 fault를 기록하지 않는다. 실제 상태 응답 오류·모터 오류는 기존 오류 처리로 남긴다. 다른 팔의 오류를 단일 팔 리셋으로 지우지 않는다.

집게 Reader는 신선한 피드백에서 엔코더 표현이 2π 경계를 지날 때 기존 연속 회전수 기준을 유지한다. 이전 코드는 raw 차이가 π 이상이면 기준을 버려, 한 바퀴 이상 열리는 집게의 완전 개방 근처를 모호하게 만들었다. 1초 이상 피드백이 끊긴 경우의 재식별과 실제 모호한 위치 거부는 유지한다. 모터 영점·벌림 범위를 바꾸지 않는다.

실물 CAN을 사용하지 않는 domain181의 관련 검사71개 통과. 사용자 진행 승인 후 기존 서비스에서 양팔 torque OFF 확인→오류 리셋 성공을 받고 모터 owner만 PID1163986으로 교체했다. MoveGroup·RViz는 유지했다. 새 owner에서 양팔 토크 OFF, fault/feedback_errors 없음, 관절 및 집게 피드백 정상을 확인했다. 작업 궤적 실행이나 토크 ON은 하지 않았다. 실물 적용 증거는 `.runtime/task-console/lightweight-displays-20261202/controller-apply/`에 있다.

## 바꾼 이유

이전 `hardware_sink.py`는 SIGINT/SIGTERM을 받아도 활성 세션이 있으면 종료 대신 HOLD를 계속했다. LeRobot을 꺼도 모터 제어기가 남았고, USB-CAN을 다시 꽂으면 기존 SocketCAN 소켓이 이전 인터페이스 인덱스에 묶인 상태로 남을 수 있었다. 같은 `can0` 이름이 다시 나타나도 이전 소켓이 새 장치에 자동 연결되는 것은 아니다. PC 재부팅을 넘어 프로세스가 살아남았던 것은 아니다.

사용자가 승인한 동작은 수동 명령은 1회 전달하고 종료하며, 연속 제어는 텔레옵 실행 중에만 유지하는 것이다. 종료와 토크 OFF를 분리한다.

## 현재 동작

| 명령/이벤트 | CAN 연결 | 모터 명령 |
|---|---|---|
| `lerobot-teleoperate` / `rebot-vr start` | USB 시리얼로 새 소켓을 열고 세션 동안 사용 | 기본값은 카메라 준비 후 현재 자세 ON, 이후 기존 VR 경로 추종 |
| `rebot-vr stop` / Ctrl-C | 카메라 정리 후 모터 프로세스 종료, 소켓 닫음 | 자동 disable/OFF 없음. 마지막 MIT 명령을 남김 |
| 세션 프로세스 비정상 종료 | 세션 파일의 실제 flock 해제를 감지하고 CAN 제어기도 종료 | 새 목표/자동 OFF 없음 |
| `rebot-vr restart` | 이전 연결 정리 → 새 연결 | 새 시작 기본 ON; 모터 fault 자동 삭제 없음 |
| 수동 `torque on/off`, `reset-errors`, 텔레옵 실행 중 | 기존 owner의 ROS 서비스 사용 | 기존 응답 확인 절차를 사용 |
| 같은 수동 명령, 텔레옵 꺼짐 | 선택한 팔의 CAN 열기 → 명령/응답 → 닫기 | 배경 루프 없이 한 번 실행. 실패해도 닫고 결과를 오류로 보고 |

RViz, IK/JTC, Quest 입력 SDK와 중계기는 재사용할 수 있다. 이들은 모터 CAN을 소유하지 않는다. `rebot-vr start` 자체는 편의상 native 텔레옵을 배경 실행하지만, 그 세션이 종료된 뒤 모터 제어기만 남기는 동작은 제거했다.

## HOLD의 의미와 한계

팔 1~6번 모터에는 MIT 위치 목표와 기존 공식 게인을 보낸다. PC 소켓을 닫는 것은 모터 disable이 아니며 종료 코드에서 토크 OFF/zero/clear를 전송하지 않는다. 모터 전원·펌웨어 보호 기능·통신 watchdog 설정까지 무시하고 유지된다는 보장은 아니다.

7번 집게는 다르다. PC가 위치·속도로 임피던스 토크를 계산해 보내므로 PC가 종료되면 이 외부 계산도 멈춘다. 단독 ON은 기존 초기화처럼 현재 자세의 팔 MIT 및 집게 zero-feedforward/damping 명령을 보낸 후 종료한다. 지속적인 집게 힘 조절이나 물체 파지를 단독 ON/종료 후까지 보장하지 않는다. 임의의 새 게인·모드·펌웨어 파라미터를 추가하지 않았다.

## 수정 경로와 전후 차이

기준 소스 루트는 `outputs/rebot-vr-moveit/`, GitHub 보관본은 `vr-moveit/`다.

| 경로 | 이전 | 변경 |
|---|---|---|
| `tools/hardware_sink.py` | 활성 상태에서 종료 신호를 HOLD로 바꿔 무시 | 종료 플래그를 세우고 진행 중인 트랜잭션 반환 후 루프를 끝냄. transport-only close 사용 |
| 같은 파일 `one_shot` | 서비스만 존재, 상주 owner 필요 | `--command torque-on\|torque-off\|reset-errors --arm ...`; 명령 1회 후 finally에서 CAN 정리 |
| `src/rebot_vr_mock/rebot_vr_mock/motor_lifecycle.py` | 프로세스별 CAN 배타 잠금 없음 | 세션/단독 명령이 같은 `can-owner.lock`을 사용. 살아 있는 native 세션의 flock만 인정 |
| `tools/physical.py` | owner 재사용, 수동 명령은 ROS 서비스만 | 새 세션에서 새 owner, idle 명령은 foreground child. stop이 native cleanup과 교착하지 않도록 잠금 순서 분리 |
| `lerobot_plugin/lerobot_teleoperator_quest3/runtime.py` | 마지막 detach도 CAN owner 유지 | 마지막 참조가 해제될 때 `_close-lerobot`, 그 후 세션 잠금 해제. 실패 시에도 잠금을 풀어 owner가 종료 감지 |
| `tools/lerobot_broker.py` | 최근 status만 있으면 owner 사용 | `controller_running=false`면 종료된 owner 상태를 거부 |
| `tools/native.py` | 종료 시 owner 유지 메시지 | 실제 새 종료 동작에 맞게 메시지 변경 |

`PositionReader.close()`는 기존처럼 `controller.close_bus()`를 먼저 실행한 다음 motor/controller handle을 해제한다. MotorBridge `Controller`의 context manager / `shutdown()`은 disable을 보낼 수 있으므로 사용하지 않는다. 로컬 MotorBridge 0.5.6 `motor_core/src/controller.rs`에서 `close_bus()`가 `close_inner(false)`인 것을 확인했다.

## 오류·OFF 이력 보존

`work/rs-observer/motor-control-state.json`에 `side_schema`, 명시적 OFF 요청 팔, fault 및 side_errors를 원자적으로 저장한다. 모터나 CAN 어댑터의 플래시에 쓰는 파일이 아니다. 새 프로세스가 이 기록을 읽으므로 재시작으로 fault를 우회하거나 OFF 요청 이력을 잃지 않는다. OFF 기록만으로 리셋을 성공 처리하지 않으며 실제 모터 stopped/fault-free 응답을 다시 확인한다. `reset-errors --arm both`의 전체 성공만 전역 latch를 지운다.

`hardware-sink-status.json`은 마지막 관측 기록이다. owner가 없으면 이를 현재 토크 측정값으로 표시하지 않는다. `enabled` 역시 소프트웨어 세션 상태이지 센서로 판정한 토크 상태가 아니다.

## USB 재연결과 OS 설정

운전 중 케이블 재연결을 무조건 자동 복구하지 않는다. `stop`으로 이전 연결을 정리한 다음 CAN이 1Mbps UP인지 확인하고 명시적으로 복구·시작한다. 이 변경은 네트워크 포트를 자동 UP하는 root/systemd 설정을 설치하지 않는다. 인터페이스 DOWN, 모터 전원·배선 문제까지 이 수명 변경으로 해결됐다고 해석하면 안 된다.

## 검증

가짜 CAN/모터로 종료 뒤 추가 setpoint/disable 없음, SIGINT 및 세션 종료 시 active owner 종료, 프로세스 간 CAN 잠금, 단독 명령 실패 시 close, OFF→다음 명령의 reset 이력 보존을 검사한다. 기존 토크·오류 응답 검사도 유지한다. native 마지막 detach에서 owner 종료가 session unlock보다 먼저 실행되는지, 종료 실패 시 잠금이 해제되는지, idle 명령이 배경 프로세스를 만들지 않는지도 검사한다.

ROS domain174의 가짜 모터 검사 **49개**, native 플러그인·시작 관리 검사 **45개**가 통과했다. 모의 테스트 통과만으로 실제 과부하·낙하 방지나 Quest 전체 추종을 검증했다고 보지 않는다.

### 실물 적용

기존 native PID73898을 정상 종료한 뒤, 구버전 owner PID72204가 HOLD·tracking=false·fault 없음인 것을 확인했다. 구버전은 종료 신호를 무시하므로 사용자 승인에 따라 이 한 번만 SIGKILL로 종료했다. MotorBridge shutdown/disable을 호출하지 않았고, 종료 구간에 양쪽 CAN에서 수집한 568개 프레임 중 Type4(disable/clear)는 0개였다. 이 강제 종료는 배포를 위한 일회성 조치이며 새 `stop` 코드의 기본 동작이 아니다.

새 native 세션은 `--robot.enable_torque_on_connect=false --teleop_time_s=3`으로 실행했다. 실제 카메라 3대와 기존 그래프를 연결하고 루프를 실행한 뒤 exit0으로 종료했으며, owner PID 목록은 비어 있고 마지막 상태는 `controller_running=false`였다. 준비·종료 전체 구간에서 양쪽 CAN 각각 Type17 위치 파라미터 프레임 18,382개만 관찰했고 Type1(MIT 목표), Type3(enable), Type4(disable/clear)는 0개였다. 종료 후 `rebot-vr stop`도 정상 완료했다.

구버전 종료 직전과 새 세션의 마지막 실측 표본을 비교한 1~6번 관절 최대 차이는 left 0.0073°, right 0.0088°였다. 두 표본 사이 순간 움직임, 장시간 부하 유지, 실제 Quest 추종을 검증한 수치는 아니다. 수동 ON/OFF/리셋은 이번 변경 검증에서 실제 모터에 보내지 않았고 가짜 모터의 응답·정리 검사로 확인했다. 검증 종료 후 native/CAN owner는 꺼진 상태로 두었으며 자동 OFF는 보내지 않았다.

로컬 증거: `work/rs-observer/session-lifecycle-migration.json`, `session-lifecycle-native-check.json`, `work/lerobot-vr/lifecycle-no-enable.log`. 개인 장비의 원시 runtime 로그는 저장소에 포함하지 않는다.


## 2026-11-06 제어 주기 지연과 실제 피드백 지연 분리

실물 로그 `planning-motor.log`에 `left: Stale hold loop/feedback`가 남은 뒤 정상 수신 중에도 전역 fault가 유지됐다. 해당 메시지는 기존 `HoldSession.tick`에서 (1) 콜백 간격 100ms 초과 또는 (2) 현재 위치 조회 시작 이후 100ms 초과 중 어느 경우인지 구분하지 않았다. 발생 순간 수치가 기록되지 않았으므로 최초 지연 원인을 특정 OS 작업이나 케이블로 단정할 수 없다.

이후 20초 동안 송신 없이 CAN을 수신한 결과 양팔의 1~6번 모터 type-2 응답 간격은 중앙값 약19.9ms, 최대 약28.8ms였고 커널 수신부터 관측 프로세스까지 최대 약0.325ms였다. 버스 bus-off/통신 오류 카운터는 0이었다. 이는 현재 수신이 정상임을 보여주며 최초 지연 시점의 무손실을 증명하지는 않는다. 7번 모터는 위치/속도 응답이 계속 와도 기존 임피던스의 과거 sample time이 갱신되지 않아 `Stale gripper feedback`가 반복되고 있었다.

| 수정 파일 | 이전 | 변경 |
| --- | --- | --- |
| `src/rebot_vr_mock/rebot_vr_mock/hardware_hold.py` | 루프 간격과 현재 피드백 나이를 함께 검사해 동일 오류로 latch | 새 피드백이 100ms 이내이고 콜백만 늦으면 해당 주기에 기존 목표·게인·지지 토크를 유지하며 목표 속도만0으로 보냄. 새 이동 목표나 실측각 재설정 없음. 실제 피드백이 오래되면 기존처럼 거부하고 나이/간격을 메시지에 기록 |
| `src/rebot_vr_mock/rebot_vr_mock/hardware_gripper.py` | 이전 계산 이후 100ms가 지나면 이전 시각 갱신 전에 예외가 나서 다음 정상 표본도 계속 실패 | 현재 표본 나이 검사는 유지. 새 표본이 정상이고 계산 이력만 오래되면 이전 차분 이력을 버리고 현재 속도값으로 재개. 목표·댐핑·토크 한도 유지 |
| `tools/hardware_sink.py` | 루프/조회 지연 수치가 상태에 없음; 늦어진 뒤 기존 보간 구간을 끝까지 따라잡을 수 있음 | `control_timing`에 gap/read/work ms 및 팔별 feedback age/late_callbacks 기록. 지연 주기의 보간 이력을 비워 다음 정상 목표는 마지막 전송각에서 다시 보간 |

모터의 실제 오류, 오래된 위치/속도 표본, ACK 누락, 중력보상 원본 검사, 충돌 검사, 토크 OFF/리셋 조건은 변경하지 않는다. 기존에 기록된 fault를 자동 지우지 않으며 실제 모터 통신 장애가 절대 발생하지 않는다고 보장하지 않는다. 정상 상태의 MIT 게인·좌표·입력 경로·100Hz 타이머 요청값·보간 기간을 변경하지 않는다.

검증은 실제 `MotorSink`와 모의 CAN 경계에서 수행했다. 250ms 늦은 콜백 후 신선한 피드백으로 유지/재개, 새 목표 적용 생략, 오래된 표본 거부, 집게 차분 이력 복구, 재개 시 보간 점프 방지 및 자동 토크 OFF 없음 등 관련110개 검사가 통과했다. 별도 중력보상 회귀 검사는 기존 테스트가 S2 Kd10을 기대하지만 이미 설정된 값이15여서 실패했다(`test_gravity_changes_only_feedforward_then_freezes_on_source_loss`); 수정 전 LIVE 코드에서도 동일 실패를 재현했다. 이 작업에서 게인은 변경하지 않았다.

근거: 작업 루트 `work/feedback-stall-20261106/passive-can.json`, `red.log`, `control-tests-final.log`, `baseline-gravity.log`. 소스 배포 후 실행 중 구버전 owner의 fault는 남아 있으므로, 기존 명시적 복구 절차와 새 owner 시작이 완료되기 전에는 실물 적용/복구 성공으로 보고하지 않는다.


### 2026-11-06 실물 복구 및 적용 확인

사용자가 받침 후 복구 진행을 승인했다. 기존 CLI로 양팔 토크 OFF 응답과 실제 stopped/fault-free 리셋 응답을 확인한 다음, 구버전 owner PID514689를 정상 종료하고 수정된 owner로 교체했다. 현재 자세에서 토크 ON 후, 기존 MoveIt 복구가 오른팔 joint2 목표(-0.032469rad)가 이전 모델 하한(-0.032341rad) 밖임을 발견해 현재 유지 목표로 모델을 다시 생성했다. 이 모델 재시작에는 추가 토크 OFF를 보내지 않았다.

최종 owner PID586006에서 수정 코드의 `control_timing` 출력을 확인했다. 약30초/120개 상태 표본에서 fault 없음, feedback_errors 없음, 양팔 enabled, gravity_ready, tracking=false를 유지했다. 프로세스에 기록된 최대 루프 간격은32.409ms, 표본에서 관측한 위치 피드백 나이 최대는 왼팔10.630ms·오른팔11.094ms였다. 해당 감시 구간의 late callback은0회다. 실제100ms 초과 스톨을 강제로 주입하지 않았으며, 늦은 콜백 복구 동작은 모의 CAN 검사로 검증했다. 전체 부하/집기 동작의 장시간 무중단 보장은 아니다.

탐색 worker PID575875는 IDLE, recovery_required=false였고 Search/place RViz 연결도 재사용됐다. 새 집기 또는 이동 궤적은 실행하지 않았다. 근거는 작업 루트 `work/feedback-stall-20261106/live-recovery.json`과 `live-source-tests.log`다.


## 2026-11-11 제어 경로의 발행 대기와 양팔 조회 의존성 개선

재시작 때 `Stale motor position feedback: age=338.8 ms, loop_gap=20.2 ms`가 양팔에 기록됐다. 기존 코드는 양팔 조회를 모두 기다린 뒤 ROS 관절 상태를 발행하고 나서 모터 명령을 전송했다. 나이 값은 각 CAN 수신시각이 아니라 공통 루프 시작 이후의 경과시간이었다. 모의 CAN에서 조회가 즉시 성공해도 ROS 발행에 338.8ms를 추가하면 같은 오류가 발생했고, 한쪽 조회만 지연시켜도 양쪽이 같은 오류로 묶이는 것을 재현했다. 실제 사건의 지연 단계는 당시 기록이 없어 확정하지 않았다.

수정 경로는 `tools/hardware_sink.py`, `src/rebot_vr_mock/rebot_vr_mock/latest_telemetry.py`다. 기존 두 팔 worker가 각각 **자기 위치 조회 → 자기 MIT/집게 명령**을 수행하도록 바꿨다. 각 팔의 조회 시작 이전 시각을 보관하므로, 늦은 값을 조회 완료시각으로 다시 찍어 신선하게 보이게 하지 않는다. 관측 메시지는 포함된 팔 중 가장 오래된 조회 시작시각을 사용한다.

상태·관절·목표·접촉 알림 발행과 상태 파일 저장은 최대 8개 대기 항목을 가진 별도 전달 worker로 옮겼다. 같은 종류의 아직 발행되지 않은 값은 최신 값으로 교체하며, 모터 CAN 명령은 이 worker에서 실행하지 않는다. 발행이 지연되어도 이미 읽은 관절값의 제어가 발행 완료를 기다리지 않는다.

종료 시에는 먼저 마지막 지지 목표·토크를 유지하면서 속도 입력을 0으로 정리하고 CAN 연결을 닫는다. 그 뒤 발행 대기 항목을 버리고 진행 중인 발행이 끝날 때까지 기다린 후 최종 종료 상태를 저장하고 ROS 노드를 파괴한다. 발행이 2초 이상 막히면 경고를 남기고 계속 기다리므로, DDS가 영구 정지한 경우 종료가 완료되지 않을 수 있다. 이때도 자동 토크 OFF를 보내지 않으며, 종료됐다고 허위 보고하거나 CAN 소유자를 중복 실행하지 않는다. 오래된 상태 발행이 최종 종료 상태를 덮어쓰는 경쟁도 방지한다.

현재 범위에서는 각 주기 말에 양팔 worker가 모두 끝난 후 ROS/토크 서비스 콜백을 처리하는 기존 직렬화는 유지한다. 따라서 한쪽 장애가 다음 주기 전체를 늦출 가능성까지 없앤 독립 실시간 제어기는 아니다. 외부 중력보상 소스의 실제 유실·지연 검사, 100ms 피드백 나이 검사, 모터 오류 및 리셋 조건을 유지한다. MIT 게인, 좌표, IK, 보간, 집게 토크 설정을 바꾸지 않았다.

`control_timing.phases`는 팔별 조회·dispatch·제어 단계 시간을 기록한다. `first_fault_timing`은 첫 오류의 시각·단계·시간·발행 대기 상태를 저장하고 이후 정상 주기나 다른 오류로 덮어쓰지 않는다. 이 기록은 `motor-control-state.json`에도 저장되고, 실제 OFF 확인을 거친 양팔 오류 리셋에서 지워진다.

플래닝 `start`/`restart`는 기본적으로 조건부 자동 리셋을 사용한다. 새 owner는 기존 `startup_reset()`을 한 번 호출하며, 이미 실행 중인 오류 owner는 기존 `reset_errors()` 서비스를 사용한다. 모두 신선한 실제 모터 OFF 보고가 전제다. ON/HOLD, 응답 누락, 일부 모터만 OFF이면 자동으로 토크를 끄거나 오류 검사를 생략하지 않는다. `--no-auto-reset-errors`로 끌 수 있다.

검증은 실물 CAN과 분리된 모의 장치 및 ROS domain 181에서 수행한다. 소스 적용과 실제 로봇 재시작 검증은 별개이며, CAN 응답이 없는 현재 실물에 강제 OFF/리셋을 보내지 않는다. 재현·검사 로그는 작업 루트 `work/restart-latency-20261111/`에 보관한다.
