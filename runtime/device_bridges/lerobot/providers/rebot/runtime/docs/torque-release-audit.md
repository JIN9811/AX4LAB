# 일괄 토크 해제 제거 감사 — 2026-10-11

## 범위와 사고 기록

사용자 보고: 한 모터 오류 뒤 양팔의 토크가 해제되어 두 로봇이 떨어지고 충돌했다. 사고 로그는 `motor 2 fault 16` 뒤 기존 `MotorSink.tick()` 예외 처리 → `stop_motors()` → 양팔 `HoldSession.stop()`/`GripperSession.stop()` → 각 모터 `disable()`을 확인한다. 기존 구현이 정상 모터까지 해제한 잘못된 처리였다.

현재/이전 VR 실행 경로, 종료·시그널·실행기·실물 시험 도구, `/home/jin/rebot_lerobot/lerobot-main`의 단일/양팔 B601 연결 경로, MotorBridge 핸들 정리 경로, setup 저장소의 진단 도구를 조사했다. 사고 원본은 `evidence/incident-20261011-081118/`, 수정 전 소스는 `evidence/torque-audit-before/`에 보존한다. 이 사본은 실행 경로가 아니다. 제3자 SDK 원본과 다른 종류 로봇의 드라이버는 수정하지 않았다. SDK의 `disable_all`/컨텍스트 매니저 `shutdown` API가 존재한다는 사실과, B601 실행 코드에서 해당 API를 호출하지 않는다는 사실을 구분한다.

## 경로별 변경

| 경로 | 변경 전 | 변경 후 |
|---|---|---|
| `tools/hardware_sink.py` | 한 오류에서 양팔 세션 중지·삭제, 이후 제어 반환 | 새 이동 목표 차단, 세션 유지, 유효한 피드백이 있는 모터의 HOLD tick 지속. 한쪽 읽기 실패가 다른 쪽 tick을 막지 않음 |
| `tools/hardware_vr.py` | 이전 VR 경로에서도 `trip()`/`close()`가 전체 stop | fault는 HOLD 전환. 종료에서 모터 disable/zero 명령 없음 |
| `hardware_hold.py` | `stop()`이 활성화한 여섯 모터를 순회하며 disable | 다음 신선한 피드백에서 HOLD 목표를 잡음. 정상 모터의 MIT 명령 지속. `MotorFault`가 식별한 모터만 후속 송신에서 제외 |
| `hardware_gripper.py` | stop에서 zero-effort 후 disable | 다음 tick에서 현재 벌림 위치를 잡아 impedance HOLD. 고장 난 집게는 추가 송신에서 제외 |
| `rs_status.py` | 다른 모터의 고장 응답도 현재 호출을 중단할 수 있음 | 현재 확인 대상 motor ID만 처리; 격리 모터가 정상 모터 상태 확인을 막지 않음 |
| 두 VR 실행기의 SIGINT/SIGTERM | 제어 종료 → finally → 전체 disable | 활성화한 세션이 있으면 HOLD 요청 후 프로세스 유지. 세션이 없는 프로세스만 정상 종료 |
| `tools/physical.py` | stop/restart가 어댑터 종료·토크 해제·컨테이너 종료 | stop/restart는 HOLD 요청. 활성 제어 소유자를 죽이지 않음. 응답 실패에도 kill fallback 없음. 살아 있는 제어기가 있으면 restart는 코드 재로딩을 하지 않음 |
| `tools/check_arm_hold.py`, `tools/probe_left_base.py` | 일회성 시험 종료·오류 후 disable | 실물 시험 진입점을 폐기. 제어기를 계속 유지하는 주체 없이 enable 후 종료하지 못하도록 모터 생성 이전에 종료 |
| LeRobot `rebot_b601_follower.py` 피드백 오류 | 집게 zero-effort 및 `bus.disable_all()` | 오류만 전파. 정상 모터를 포함한 해제/zero/clear-error 명령 없음 |
| LeRobot configure/calibrate | 구성·영점 설정 시 전체 disable | configure의 전체 disable 제거. 기존 단일 모터 mode API 유지. 일괄 해제 기반 새 영점 캘리브레이션은 실행 차단; 기존 보정 파일 재사용 가능 |
| LeRobot disconnect/config | 기본값 true로 전 모터 disable 및 clear_error | 기본값 false, true 설정 거부. CAN transport를 먼저 닫고 핸들 해제. 고장 자동 삭제 없음 |
| LeRobot `disable_torque()` | 인수 없이 전체 모터 해제 | 하나의 유효한 `motor_name`을 명시한 경우만 해당 모터 해제; 전체 해제 요청은 거부 |

`hardware_hold.py` 등 짧은 이름의 모듈은 `src/rebot_vr_mock/rebot_vr_mock/` 아래에 있다. LeRobot 파일은 `src/lerobot/robots/rebot_b601_follower/` 아래에 있으며 양팔 래퍼도 이 구현을 공유한다. 시작 시 한 모터에 보내는 기존 pre-enable 초기화 명령은 오류·끊김·종료의 일괄 해제 경로와 별개이며 이번 변경으로 제거했다고 주장하지 않는다.

## 확인한 범위와 한계

실물 CAN 명령/오류 해제/재가동 없이 가짜 모터 전송 계층으로 검사했다. 단일 모터 고장, 한쪽 CAN 응답 실패, 부분 활성화 실패, 입력/목표 만료, close, HOLD 요청, 실행기의 stop/실패 응답에서 정상 모터 disable 호출이 없는지 확인했다. 수동 명령 추가 후 VR 전체 테스트 139개, LeRobot B601 테스트 50개 통과.

이 수정은 **프로그램이 정상 모터에 일괄 해제 명령을 보내던 문제를 제거한 것**이다. 모터 펌웨어의 자체 과부하 차단, 전원 상실, 호스트 종료/SIGKILL, CAN 전체 단절 시 토크 유지를 보장한다는 뜻은 아니다. 특히 transport를 닫는 LeRobot disconnect는 지속적인 HOLD 제어기 자체가 아니다. 한 팔에서 완전한 관절 피드백을 못 받으면 그 팔의 새 명령은 보내지 못하며, 독립적으로 피드백을 받는 반대편 루프는 유지한다. 고장 모터를 자동 clear/re-enable하지 않는다.

사고 후 실물 검증을 하지 않았고, 수정된 제어기를 실물에 시작하지 않았다. 비활성 fault 상태였던 이전 프로세스와 Quest 입력 연결만 종료했다. 소프트웨어 테스트 결과를 실물 안전성 검증으로 표현하지 않는다.

## 명시적 수동 OFF 예외

후속 사용자 요청으로 `tools/hardware_sink.py:manual_torque()`에 선택한 팔의 `motor.disable()`을 추가했다. 후속 수동 `reset_errors()`도 이미 OFF 요청한 대상만 OFF 응답 재확인 후 `clear_error()`를 수행한다. 명시적 OFF/리셋 서비스 요청에서만 호출하며 자동 오류·끊김·close 경로에서는 호출하지 않는다. 따라서 “해제 API가 전혀 없음”이 아니라 “자동 일괄 해제를 없애고 명시적 수동 해제만 제공”이 정확하다. 사용법과 상태 확인은 [수동 토크 명령](torque-commands.md)을 따른다.
