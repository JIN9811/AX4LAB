# 조건부 모터 오류 복구와 Home

자동 복구는 기본 **OFF**다. RViz의 기존 **Go Home** 패널에서 `Automatic recovery`를 켜면 이후 새로 발생한 오류에만 한 번 시도한다. 이미 있던 오류에는 `Recover & Home`을 명시적으로 누른다. 완료 후에는 중단했던 BT/MTC 작업을 재개하지 않는다.

## 실행 흐름

1. 현재 오류의 식별자와 시도 여부를 기록하고 다른 실행 요청을 차단한다.
2. 진행 중인 BT/MTC·MoveIt·탐색 작업을 취소하고 실제 제어 경로가 유휴 상태인지 확인한다.
3. 기존 CAN owner가 오류 모터 하나의 상태를 확인한다. 정상 모터의 목표·게인·지지 토크는 유지한다.
4. 조건을 만족하면 해당 모터에만 오류 clear를 한 번 보내고 새 응답을 확인한다. 현재 실측 위치와 지지 명령을 준비한 뒤 해당 모터만 enable한다.
5. 정상 피드백이 확인되면 기존 충돌 검사와 실측 도착 확인을 사용하는 양팔 Home을 실행한다. 그리퍼 상태는 유지한다.
6. Home 완료 후 HOLD한다. 취소·실패·통신 지연으로 결과가 불명확하면 추가 reset/enable/Home을 반복하지 않는다.

자동 전체 토크 OFF는 없다. 오류 때문에 모터 자체가 이미 토크를 차단한 경우, 이 기능이 그 순간의 낙하를 막는 것은 아니다.

## 최초 복구 허용 조건

현재 구현은 단일 팔 관절 1–6의 제한된 오류만 대상으로 한다. 신선한 CAN 응답, 실제 STOP 상태, 0.5초 동안 위치 변화 0.02rad 이내, 보고 온도 60°C 미만, 확인된 과전류/과부하 비트 조합(0x02, 0x10, 0x12)을 요구한다. 온도·인코더·전압·미확인 오류, 여러 모터 오류, 응답 없음, RUNNING 상태는 자동 복구하지 않는다. 집게 오류도 대상에서 제외한다.

이 시간·온도·위치 조건은 이 프로젝트의 보수적 정책이며 제조사 정격이나 자동 재시작 보증값이 아니다. RS type-2의 fault 비트와 상세 fault 레지스터 비트는 서로 다르다. 프로토콜 참고: [RobStride RS06 공식 매뉴얼](https://files.seeedstudio.com/products/RobStride/Product%20Literature/RS06/RS06User%20Manual251112.pdf).

## 설정과 상태

설정 파일은 실행 작업공간의 `config/error-recovery.json`이다.

```json
{"enabled": false}
```

프로세스 시작 시 읽으며, 실행 중 변경은 RViz나 API를 사용한다. 성공한 설정만 파일에 원자적으로 저장한다. 실행 중 파일을 직접 편집하는 방식은 실시간 반영하지 않는다. ON 설정을 저장해도 재시작 때 이미 존재하는 오류에는 자동 복구를 시도하지 않는다.

모터 owner의 기존 상태 파일에는 오류 식별자·시도 기록을, `.runtime/planning/error-recovery-attempts.json`에는 coordinator의 시도 기록을 보관한다. 기록 삭제로 같은 오류의 재시도를 강제하지 않는다. 기존 수동 `reset-errors` 절차는 그대로다.

복구 또는 Home이 실패하면 `Recovery incomplete` 오류를 남겨 일반 이동을 계속 차단한다. 기존 명시적 토크 OFF·오류 리셋 절차로 해제하며, 실패 처리 자체가 토크를 풀지는 않는다. 정리 응답까지 불명확하면 실행 허가를 닫은 상태로 남기고 재시작 전 상태 확인이 필요하다고 표시한다.

RViz의 체크박스는 확인된 설정만 표시한다. `Recover & Home`은 명시적 1회 요청, `Cancel`은 다음 복구 동작/이동을 중단하고 지지를 유지하는 요청이다. 응답 지연 시 같은 명령을 재전송하지 않고 상태를 확인한다. 제어기 또는 coordinator가 끊기면 이동 허가는 만료되며 토크 OFF를 보내지 않는다.

## API

기존 웹 콘솔의 동일 호스트·Origin·`X-Rebot-Token` 검사를 사용한다. ROS와 HTTP는 같은 coordinator를 호출한다.

| HTTP | 본문 | 의미 |
|---|---|---|
| `GET /api/recovery` | 없음 | 설정과 복구 상태 |
| `PATCH /api/recovery/config` | `{"enabled":true}` 또는 `false` | 영구 ON/OFF. OFF는 진행 중 복구도 취소 |
| `POST /api/recovery/start` | `{}` | 현재 오류에 명시적 Recover & Home |
| `POST /api/recovery/cancel` | `{}` | 진행 중 복구 취소 |

응답 상태에는 `enabled`, `available`, `busy`, `phase`, `message`, `incident_id`, `attempt_id`, `timestamp`가 들어간다. `available=false`는 현재 시작할 수 없다는 뜻이며 설정 OFF와는 다르다. 요청 수락은 완료가 아니다. `DONE`과 Home 결과까지 확인한다.

```bash
# 상태 조회: 움직임 없음
curl -s http://127.0.0.1:8787/api/recovery

# 기존 콘솔의 세션 토큰을 가져온 후 설정만 켠다.
# 이미 발생한 오류의 복구를 시작하지 않는다.
recovery_token=$(curl -s http://127.0.0.1:8787/api/session | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
curl -s -X PATCH http://127.0.0.1:8787/api/recovery/config \
  -H "X-Rebot-Token: $recovery_token" -H 'Content-Type: application/json' \
  -d '{"enabled":true}'

# 자동 복구 OFF + 진행 중 복구 취소. 토크 OFF 아님.
curl -s -X PATCH http://127.0.0.1:8787/api/recovery/config \
  -H "X-Rebot-Token: $recovery_token" -H 'Content-Type: application/json' \
  -d '{"enabled":false}'
```

ROS 서비스: `/planning/recovery/config` (`SetBool`), `/planning/recovery/status`, `/planning/recovery/start`, `/planning/recovery/cancel` (`Trigger`). 상태 topic은 `/planning/recovery/status` (`String` JSON)다. 하위 `/hardware/recovery/*`와 `/planning/recovery/gate`는 coordinator 전용이며 상위 에이전트는 공개 planning/API 경계를 사용한다.

## 변경 범위와 검증

기존 전역 수동 reset을 자동 호출하던 방식과 분리했다. 새 `motor_recovery.py`와 owner 서비스가 한 모터만 복구하고, `error_recovery.py`가 기존 Home worker에 연결한다. `planning_execution.py`는 복구 시도에 연결된 Home 궤적만 허용한다. 일반 텔레옵·게인·좌표 매핑·보간 설정은 변경하지 않는다.

fake CAN의 정상·거절·누락 응답·취소·단일 시도, 격리 ROS의 coordinator/Home 연결·이동 허가, API 인증과 입력 검사, RViz 컨트롤을 점검한다. 실물의 오류 발생·토크 재인가·Home은 이 구현 작업에서 실행하지 않았다. 실행 중 프로세스도 재시작하지 않으며 새 코드와 패널은 다음 시작 때 로드한다.
