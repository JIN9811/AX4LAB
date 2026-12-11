# MTC 실행 준비와 복구 API

`GET /api/status`의 `backend.execution_recovery`와 `GET /api/mtc/recovery`는 같은 현재 상태를 반환한다. 읽기 요청은 로봇 명령, 토크 변경, 프로세스 재시작을 하지 않는다. 현재 `/hardware/output_status`의 발행·수신 시각을 모두 확인하며, 캐시는 필요한 상태 필드만 보관한다.

```json
{"state":"hold","recoverable":true,"message":"제어기가 HOLD 상태입니다. 복구하면 현재 자세를 유지한 채 실행 대기로 돌아갑니다.","recovery_api":{"method":"POST","path":"/api/mtc/recover","body":{}}}
```

`state`는 `ready`, `hold`, `torque_off`, `fault`, `stale`, `busy` 중 하나다. `recoverable`은 현재 자세를 유지하는 기존 MTC 복구를 사용할 수 있다는 뜻이다. 양팔 토크가 켜져 있고, 상태가 최신이며, 오류·활성 작업·교시·미확정 실행이 없는 HOLD 또는 중단된 작업 상태에서만 참이다. 정상 교시 대기 단계인 `HOLD`는 교시 중으로 처리하지 않는다. 실행 준비가 되어 있으면 `ready`, `recoverable:false`다. 계획 준비 여부와 `recovery_required`는 기존 의미를 유지한다.

복구는 기존 `POST /api/mtc/recover`에 `{}`를 보내며 `X-Rebot-Token` 헤더가 필요하다. 토큰은 `GET /api/session`에서 받는다. 기존 check → 필요한 경우 rearm → search/native reconcile 절차를 사용한다. 이미 실행 준비 상태면 서비스 명령 없이 현재 상태를 반환한다. 복구 후 작업을 자동 재시작하거나 HOME·그리퍼·경로 명령을 보내지 않는다. 토크 OFF는 자동으로 켜지 않고 모터 오류를 자동 리셋하지 않는다. 실패·응답 대기는 해당 단계 메시지로 반환한다.

Python 클라이언트: `ConnectorClient().mtc_recovery_status()`, `ConnectorClient().recover_mtc()`. GUI·AX4LAB 등 모든 작업에서 동일 API를 사용한다.

CLI에서 `No fresh retained target; model not refreshed`가 나온 경우에는 읽기 전용 모델 상태 조회만 한 번 자동 재시도한다. 토크 ON/OFF나 rearm 명령을 반복하지 않는다.
