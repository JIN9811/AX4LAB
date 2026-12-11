# MTC 중단 복구 API

MTC 작업판 상단의 준비 상태 옆에 `복구 필요` 칸을 표시한다. 모든 작업이 같은 버튼과 API를 사용하며 작업 정의·리비전을 수정하지 않는다. 기존 `재연결`은 연결 복원, `복구`는 연결된 실행기의 중단 상태 해제다.

## POST /api/mtc/recover

MTC 콘솔 주소 `http://127.0.0.1:8787` 기준이다. `GET /api/session`에서 받은 토큰을 `X-Rebot-Token` 헤더로 전달하고 JSON 본문은 `{}`로 보낸다. 기존 동일 출처·로컬 접속 규칙을 적용한다.

정지된 비전 워커 상태 확인 → 필요한 경우 기존 `/planning/rearm`으로 현재 목표를 유지한 HOLD 해제 → `/grasp_search/reconcile` → `/bt_console/reconcile` 순서로 호출한다. 이미 HOLD가 해제됐으면 rearm을 생략한다. 양팔 토크 OFF 상태에서도 중단된 소프트웨어 상태를 복구하며 토크는 OFF로 유지한다. 실행 준비 상태는 토크 ON 이후 별도로 갱신된다. 모터 오류나 진행 중 동작은 원인을 반환한다. 이 API는 토크 ON, HOME, 그리퍼 명령, 실패 작업 재실행을 하지 않는다. 부착 시편과 실패 실행 기록은 유지하고 중단된 실행의 준비 캐시는 버린다.

놓기 응답이 끊겨 `placement-release-pending.json`이 남은 경우, MoveIt에서 작업 시편이 world에 존재하고 로봇에는 부착되지 않은 상태를 확인해 완료된 분리 기록을 정리한다. 시편 충돌체·점군과 그리퍼 에셋은 삭제하지 않는다. 이 조회는 객체 이름과 부착 정보만 요청하며 전체 장비 메쉬를 다시 가져오지 않는다. 결과가 불명확하면 임의로 놓았다고 처리하지 않고, 실제 시편 회수 후 기존 시편 리셋 기능으로 정리할 수 있다. 명시적 시편 리셋은 제거 완료를 확인한 뒤 놓기 대기 기록도 함께 지운다.

성공은 HTTP 200이며 기존 `/api/status`의 `backend`, `active_run`에 다음을 추가한다.

```json
{"recovery":{"motion_executed":false,"message":"복구 완료. 현재 자세와 시편 상태를 유지합니다."}}
```

`GET /api/status`의 `backend.recovery_required`, `recovery_supported`, `ready`로 상태를 확인한다. 실행/정지 처리가 아직 진행 중이면 409, 연결·복구 응답 실패는 503, 비어 있지 않은 요청 본문은 400이다. 응답이 실패해도 버튼과 이유를 남겨 원인을 해결한 뒤 다시 시도할 수 있다. 타임아웃 중인 복구 요청은 중복 전송하지 않는다.

## 2026-12-02 적용

놓기 기록 잔류 복구도 실제 작업판의 `POST /api/mtc/recover`로 확인했다. 응답은 0.44초, HTTP 200이며 `ready`, `plan_ready`, `native_plan_ready`가 true이고 `recovery_required`는 false로 바뀌었다. 제어기 PID·토크 상태와 7개 저장 작업은 유지했다. 양팔 토크 OFF에서 소프트웨어 복구만 허용하는 경로는 테스트로 확인했고, 실장비의 토크를 껐다 켜는 시험은 하지 않았다.

모터 오류가 없는 `Other arm moved during pick` 중단에서 소프트웨어 복구 래치가 남던 경로를 수정했다. 실제 GUI 버튼 → HTTP API → ROS 서비스로 ready/plan_ready/native_plan_ready=true, HOLD 해제, attached 시편 유지와 실패 기록 유지까지 확인했다. 모터 제어기·MoveGroup·RViz 프로세스와 7개 저장 작업의 내용·리비전은 유지했다.

## 시편 표시·충돌체 리셋

`POST /api/grasp/specimen/reset`에 빈 JSON `{}`와 `X-Rebot-Token`을 보낸다.
토큰은 기존 `GET /api/session`으로 얻는다. RViz의 **Clear task specimen (no robot motion)**와 같은 리셋이며,
`/grasp_search/reset_specimen`의 실제 제거 완료 응답을 기다린다.

성공 응답은 `{"cleared":true,"motion_executed":false,"message":"..."}`다.
작업 시편 충돌체·부착 상태와 D405 파지용 점군·후보를 함께 정리한다. D555 실시간 추적,
등록 STL, 장비 충돌 형상은 유지한다. 모터·토크·그리퍼 명령은 보내지 않는다.
실제 시편을 회수한 뒤 중단 작업의 가상 시편을 정리할 때도 사용할 수 있다.
진행 중 작업은 먼저 중지해야 하며, 리셋은 MTC 오류 복구/재무장 API를 대신하지 않는다.
