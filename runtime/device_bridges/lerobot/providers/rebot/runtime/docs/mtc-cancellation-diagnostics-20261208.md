# MTC 취소 사유 보존 — 2026-12-08

## 현장 증상

오른팔 printer-scale-utm-right r9 작업의 16:01:29 및 16:05:02(KST) 실패는 관측/D405 검출 뒤, 네이티브 계획 중 `Native pick planning canceled`로 기록됐다. 실제 파지는 시작되지 않았다. 최초 취소 발신 원인은 기존 로그로 확정할 수 없다.

## 수정 범위

- MTC coordinator가 취소 후 RECOVERY_REQUIRED 응답을 받으면 worker의 후속 오류로 최초 취소 사유를 덮어쓰던 버그를 수정했다. 실행 결과, GUI/API 메시지, 복구 상태가 원인을 함께 유지한다.
- 취소 시 job/run/phase/heartbeat age를 한 번 기록한다. owner 상태는 토크 해제, hold, 오류, gravity 준비, owner/accepted-target 수신 지연으로 구분한다.
- 기존 상태 유효시간·정지·복구 기준, 경로/파지 알고리즘, 속도, 보정값, 저장 작업은 변경하지 않았다. 자동 재실행이나 새 움직임은 추가하지 않았다.

## 검증

- 수정 전 격리 ROS domain 178에서 원인 소실을 재현했다. 기존 테스트 fixture의 누락된 top-level busy 필드도 실제 status 계약에 맞췄다.
- 원인 보존 2개와 기존 정지/복구 2개, Python 복구·빌드 식별자 16개 테스트 및 owner_health 테스트 통과.
- 실환경 플래너 단독 로딩은 약 5.8초에 완료됐다. 로딩 중 별도 읽기 전용 관측에서 owner/worker 상태는 정상이며 원래 취소는 재현되지 않았다.
- 실제 실물 픽앤플레이스 재실행은 하지 않았다. 최초 현장 취소 원인까지 해결됐다는 의미는 아니다.

## 반영

실행 작업공간 및 배포 저장소 vr-moveit에 같은 소스를 반영했다. MTC 작업 서버만 교체하며 모터 제어기·MoveIt·RViz는 유지한다. 새로운 바이너리의 content build id 일치를 API에서 확인한다.
