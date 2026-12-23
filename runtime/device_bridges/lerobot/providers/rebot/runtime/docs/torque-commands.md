# AX4LAB manual torque and error reset

The hardware owner handles CLI, RViz and one-shot requests. The following behavior supersedes the historical notes below.

- OFF inhibits commands to the selected arm immediately. Only a fresh stopped report from every selected drive confirms release. A stopped drive can still report a motor fault. This remains visible until reset.
- A missing acknowledgement triggers a status read only. The controller never resends a power or reset command on a timeout. Unconfirmed arms appear in `off_unconfirmed` and are excluded from `released_sides`. The session flag `enabled` alone does not prove release.
- Reset checks actual modes across the entire selection before any clear. A failed status query leaves the original incident intact. A single-arm reset clears a uniquely attributed latch after all its drives report stopped and clean. Unattributed or multi-arm incidents require a both-arm reset.
- Physical planning starts the owner with `--measured-start`. The MoveIt model starts from fresh feedback. Explicit ON samples the joints and grippers again. Already-running joints get gravity compensation computed for that pose. The old HOLD file is optional and never supplies planning startup targets.
- After a communication interruption, `measured_ready` means the owner has recovered feedback and can accept ON. The reader sends no motion or power commands during this transition. Real motor faults remain separate.
- RViz and the planning CLI wait for an updated controller status before planning rearm. A missing planning service leaves the acknowledged HOLD visible. Reset never requests torque ON.

## Historical notes

### 수동 토크 명령과 HOLD — 2026-10-11

**2026-10-15 최신 동작:** 수동 명령은 텔레옵이 실행 중이면 기존 owner를 사용하고, 꺼져 있으면 선택한 CAN을 열어 한 번 실행한 뒤 닫는다. stop/Ctrl-C도 CAN owner를 종료하며 자동 OFF는 없다. [변경 이유·소스 경로·집게 제약](motor-process-lifecycle.md). 아래 날짜별 검증은 당시 이력이다.

**좌우 이름 v2:** 실행 중인 구형 제어기는 아직 이전 이름일 수 있다. `status`의 `side_schema=operator_left_right_v2`를 확인한다. 전환 전 한 팔 토크/리셋 명령은 거부된다. [교환·적용 절차](side-renaming.md).

> 2026-10-12 후속: 수동 ON/OFF와 양팔 오류 리셋을 실물에서 확인했다. 최신 [실물 구성](placo-physical-output.md)과 [버튼 해제 HOLD](release-hold.md)를 따른다. 아래 사고 직후 미검증 설명은 개발 이력이다. 최종 사용자 요청으로 양팔·집게 토크 OFF를 확인했다.

**2026-10-14 시작 동작 변경:** 새 `lerobot-teleoperate`/`rebot-vr start` 세션은 카메라 준비 후 아래 ON 서비스를 한 번 호출한다. 현재 자세 HOLD에서 시작하며, 종료/단절/오류에 자동 OFF를 호출하지 않는다. 실행 중 수동 OFF는 Quest 재연결/X로 취소되지 않는다. 새 세션에서는 기본 자동 ON이 적용된다. 생략 옵션은 `--robot.enable_torque_on_connect=false`다. [변경 경로와 실패 처리](lerobot-vr-integration.md#시작-시-현재-자세-토크-on--2026-10-14).

## 당시 상태와 목적

사고 후 실물 제어기와 Quest 입력 bridge는 정지했다. 이번 명령은 **코드와 모의 테스트만 추가했고 실물에서 실행하지 않았다.** 단일 모터 과부하 뒤 정상 모터까지 해제하여 양팔이 떨어졌던 원인과 제거 범위는 [감사 문서](torque-release-audit.md)에 기록한다.

자동 이벤트(Quest 끊김, 입력 만료, 오류, stop)는 새 움직임을 차단하고 가능한 정상 모터의 HOLD를 유지한다. 사용자가 명시적으로 `torque off`를 실행할 때만 선택한 팔의 7개 모터에 disable을 보낸다. **OFF는 지지력을 없앤다. 팔을 받친 상태에서 사용해야 한다.** 다른 팔에는 disable을 보내지 않으며, 그 팔도 새 이동은 멈추고 HOLD로 전환한다.

## 명령

현재 PC의 `~/.local/bin/rebot-vr`는 개발 소스의 `tools/physical.py`를 가리킨다. Conda 활성화나 cd 없이 다음 명령을 사용할 수 있다. 상주 모터 제어기가 없어도 단독 실행된다.

```bash
rebot-vr torque on --arm left
rebot-vr torque off --arm left
rebot-vr torque on --arm right
rebot-vr torque off --arm right
rebot-vr torque on --arm both
rebot-vr torque off --arm both
```

`left` = adapter serial `0044003E4646570E20323433`(현재 can1), `right` = `002A00174346570220333833`(현재 can0). 화면의 시점에 따른 좌우가 아니라 이 식별자 기준이다. 시작 시 USB serial로 CAN 이름을 다시 찾는다. 2026-10-13 이름 교환 후 VR 입력은 왼손→left, 오른손→right다. 어댑터 이름도 함께 교환했으므로 실제 손→팔 연결은 유지된다.

텔레옵 실행 중에는 `/hardware/torque/left|right|both`의 `std_srvs/srv/SetBool` 서비스를 호출한다. 꺼져 있으면 foreground child가 동일한 명령 처리를 한 번 실행하고 CAN을 닫는다. CAN 잠금으로 중복 제어를 거부한다. `both`는 양팔에 순차 적용되며 원자적 일괄 연산이 아니다. 한 팔 ON이 실패하면 다음 팔 ON은 하지 않고 이미 켜진 정상 모터를 해제하지 않는다.

- ON: 실제 위치 조회 → 기존 native MIT 모드 확인 → 현재 위치에서 활성화. 텔레옵 실행 중에는 지속 HOLD, 단독 명령은 응답 후 소켓을 닫는다. 영점 쓰기·홈 이동·고장 삭제 없음. 같은 owner에서 이미 활성화된 팔은 재초기화 없이 HOLD만 요청한다. 새 단독 명령은 새 연결에서 측정 자세를 사용한다. 집게의 PC 임피던스 루프는 단독 명령 종료 후 지속되지 않는다.
- OFF: 대상 팔을 후속 목표 송신에서 먼저 제외 → ID 1~7에 disable → 각 모터의 새 stopped 응답 확인. 하나가 실패해도 선택한 나머지 모터의 명시적 OFF는 시도한다. 실패는 실패로 보고하고 자동 재활성화하지 않는다.
- Fault가 latch된 상태에서는 ON을 거부한다. 자동 `clear_error`는 하지 않는다. 명시적 고장 리셋은 아래 절차로 분리한다. OFF는 fault 상태에서도 요청할 수 있지만 고장 응답이 남으면 성공으로 보고하지 않는다.
- 수동 명령 이후 입력에 의한 자동 enable은 차단된다. 켤 팔마다 ON을 명시하거나 새 LeRobot 세션을 시작한다. 켜진 팔로 VR 조작을 재개하려면 기존 VR에서 Y로 HOLD/reset 후 양손 grip을 놓고 X를 누른다. `off`한 팔은 X로 켜지지 않는다.
- 서비스는 10초, 단독 명령은 12초 안에 응답이 없으면 결과는 **미확인**이다. 서비스 클라이언트 종료는 서버 요청 취소가 아니다. 자동 재시도하지 않고 상태를 확인한다.

## 출력 제어기가 꺼진 경우

현재는 위 `rebot-vr torque ...` / `reset-errors ...`를 그대로 쓴다. 다음 수동 owner 실행은 2026-10-11 개발 이력이며 일상적인 실행에 필요 없다.

아래는 **향후 실물 상태 확인 후 사용하기 위한 실행 구문**이다. 이번 작업에서는 실행하지 않았다. LeRobot teleoperate, 기존 `hardware_vr.py`, 별도 실물 조회 도구와 동시에 실행하지 않는다. 두 CAN은 1 Mbps UP, ROS Jazzy와 기존 MotorBridge venv가 필요하다.

```bash
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
export PYTHONPATH=/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/src/rebot_vr_mock${PYTHONPATH:+:$PYTHONPATH}
/home/jin/Documents/Codex/2026-10-08/w/work/rs-observer/venv/bin/python \
  /home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/tools/hardware_sink.py \
  --drive --manual-enable
```

`--manual-enable`은 Quest X가 와도 자동으로 모터를 켜지 않는다. 과거에는 활성 모터가 있으면 Ctrl-C/SIGTERM을 무시하고 HOLD를 계속했다. 이 동작은 제거했다. 현재 Ctrl-C/SIGTERM은 CAN 연결만 닫고 토크 OFF를 보내지 않는다. 통신 장애·전원 상실·펌웨어 보호 상태에서 토크를 보장하는 기능은 아니다.

현재 `rebot-vr start/restart`는 domain73의 native LeRobot 경로를 시작한다. `stop`은 native 세션과 CAN을 정리하며 토크 OFF가 아니다. 기존 `hardware-vr-dual.md`의 domain75 예시는 이전 경로의 설명이다.

상태 확인은 같은 ROS 환경에서 다음 명령을 사용한다.

```bash
ros2 topic echo /hardware/output_status --once
ros2 topic echo /hardware/joint_states --once
```

`enabled`는 소프트웨어 세션 존재 여부이며 전 모터의 실제 토크를 보증하는 센서값이 아니다. `released_sides`도 송신 차단 요청 상태이며 OFF 성공 여부는 서비스 응답을 함께 봐야 한다. `fault`, `side_errors`, `isolated_motors`를 같이 확인한다.

## 변경한 경로와 전후 차이

| 파일 | 이전 | 이후 |
|---|---|---|
| `tools/hardware_sink.py` | 수동 torque 서비스 없음; 양팔 동시 시작만 가정 | SetBool 3개 서비스, 측정 자세 ON, 선택 팔 OFF, 한 팔만 활성화된 상태 지원, 해제한 팔 재송신 방지, `--manual-enable` |
| `tools/physical.py` | start/stop 계열만 있음 | `torque on|off --arm left|right|both`; 기존 단일 출력 제어기에 요청, CAN 중복 소유 안 함 |
| `tests/test_manual_torque.py` | 해당 수동 계약 검사 없음 | 한 팔 OFF, 재송신/재활성화 방지, 현재 위치 ON, fault 거부, 부분 실패, 읽기 전용 거부, CLI 경로 검사 |

서비스와 tick은 기본 단일 스레드 ROS executor에서 직렬 실행하며, tick의 CAN worker 작업은 완료 후 반환한다. 수동 ON/OFF의 CAN 확인 동안 정상 tick 간격이 늘어날 수 있다. 이 시간과 실제 토크 응답은 아직 실물 측정하지 않았다. 별도 실시간 안전 제어기로 검증한 것이 아니다.

## 검증

ROS domain 174/localhost에서 가짜 CAN/모터로 VR 전체 139개 테스트 통과. 실제 모터 송신 없이 ON/OFF·고장 리셋 계약 15개를 확인했다. 기존 자동 오류·끊김·close 경로의 disable 금지 검사도 함께 통과했다. 사고 원본은 변경하지 않았다.

## 명시적 에러 리셋

```bash
rebot-vr reset-errors --arm left
rebot-vr reset-errors --arm right
rebot-vr reset-errors --arm both
```

대상 팔의 모든 모터가 실제 OFF로 확인되어야 한다. 저장된 OFF 요청 기록은 필요하지 않으며, 기록이 있어도 현재 ON/HOLD이면 거부한다. 상태 조회가 실패하거나 불명확해도 리셋하지 않는다.

1. 활성 보고를 잠시 요청해 fresh Type-2 응답의 실제 mode를 조회한다. 조회 중 fault bit는 허용하지만 모든 선택 모터가 mode 0이어야 한다. 조회 후 활성 보고를 끈다. 이 확인 과정에서는 disable을 보내지 않으며, 하나라도 ON/HOLD이거나 상태를 확인하지 못하면 clear를 전혀 보내지 않는다. 모두 OFF이면 내부 OFF 기록을 실제 상태와 맞춘다.
2. 각 모터에 MotorBridge `clear_error()`를 한 번씩 호출한다. 설치된 0.5.6 구현은 RobStride Type-4 `Byte0=1`이다. 이 자체도 disable 계열 명령이므로 운전 중 오류만 지우는 기능으로 사용하지 않는다.
3. clear 호출 직전 timestamp보다 새로운 mode 0/fault 0 응답을 확인한다. 기존 캐시/`0x3022=0`만으로 성공 판정하지 않는다. 실패한 지점에서 중단하고 fault를 유지한다.
4. `--arm both` 전체 성공만 제어기의 fault latch, side_errors, 이전 세션을 비운다. 한 팔 리셋은 그 팔의 하드웨어 오류만 처리하고 전역 latch는 유지한다. 다른 팔의 오류를 잘못 지우지 않기 위한 정책이다.
5. 리셋 후에도 HOLD와 수동 활성화 모드를 유지한다. 토크 ON은 별도 명령이며 자동 실행하지 않는다.

서비스는 `/hardware/reset_errors/{left,right,both}`, 타입은 `std_srvs/srv/Trigger`다. 요청 실패·시간 초과는 미확인 상태로 보고하며 무한 재시도/전원 재설정/영점 쓰기는 하지 않는다. 선택하지 않은 팔에는 disable/clear를 보내지 않는다.

SDK 구현 확인: MotorBridge 0.5.6의 `motor_vendors/robstride/src/motor.rs` (`disable`, `clear_error`), `motor_abi/src/motor_control_ffi.rs`. RobStride의 공통 `request_feedback()`는 **no-op**이라 정지 판정에 사용하지 않는다. 위의 활성 보고/clear 응답을 직접 확인한다. 패키지 Python API는 `motorbridge/core.py`다. 이 기능 역시 모의 테스트만 통과했으며 실제 모터 고장을 삭제하지 않았다.
