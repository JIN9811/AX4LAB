# 저울 후퇴 → HOME → UTM — 2026-12-02

사용자가 저울에서 나올 때 프린터에 접촉한다고 보고했다. 기존 양팔 저장 작업 r7은 재파지·상승 후 바로 HOME을 목표로 했으며, HOME 전에 베이스 쪽으로 먼저 후퇴하는 단계가 없었다.

기존 공통 MoveTo의 `base_transit`을 재사용하여 순서를 다음으로 변경한다.

1. 기존 `scale_lift`로 시편을 들어 올리고 저울 접촉 허용을 복원한다.
2. `base_transit`, `CartesianPath`, world offset `[-0.15, 0, 0]`: 현재 저울 위 자세의 회전과 Y/Z를 유지하며 로봇 베이스 방향으로 150 mm 후퇴한다.
3. 기존 `home_transit`으로 HOME 관절 자세를 통과한다.
4. 기존 `carry`로 UTM에 접근하고 기존 안착·개방·후퇴·최종 HOME을 수행한다.

뒤쪽은 이 작업셀에서 world −X이다. 기존 경유점의 seeded OMPL 선택도 호환을 위해 유지하며, 직선 후퇴가 필요할 때 CartesianPath를 GUI에서 선택할 수 있다. 전용 노드나 숨겨진 작업별 동작은 추가하지 않는다. 양팔은 각각 독립 작업으로 저장한다.

`base_transit → home_transit → carry`를 하나의 TOTG 궤적으로 합친다. 중간 HOME 서비스 호출·그리퍼 개방·새 계획·추가 촬영을 넣지 않는다. 계량 전후 10 mm 상승/하강, 5 mm 저울 안착 여유, UTM 높이/시편 보정, 반대 팔, 기존 RViz 속도·가속도는 그대로다. 이번 요청의 대안인 외관 10 mm 팽창은 적용하지 않는다.

Python/API와 GUI가 같은 후퇴→HOME→carry 연결을 허용한다. 유효한 기존 base→carry와 HOME→carry 연결도 유지한다. 네이티브 실행 결과는 세 타겟을 한 continuous group으로 내보내고 Python 실행기는 한 trajectory만 송신한다.

검증/적용 기록은 `.runtime/task-console/scale-exit-home-20261202/`에 저장한다. 실제 로봇 이동 없는 테스트와 실물 실행은 구분한다.

## 적용 결과

- 양팔 저장 작업 r8, 기존 노드·속도·보정 유지 확인. 다른 저장 작업 변경 없음.
- Python/API 관련 14개, GUI 16개, 실행기 6개 테스트 통과. 양팔 native fixture 통과.
- 최신 프린터/저울/책상/폼보드 충돌형상과 실제 URDF로 후퇴→HOME→carry 구간의 양팔 가상 계획 통과. 실제 TCP 후퇴는 양팔 약149.94 mm, 회전 변화는0.002° 미만. HOME을 포함한 한 연속 궤적으로 출력됨.
- 이 가상 검증은 저장 성공 시나리오를 현재 저울 중심에 맞춘 변경 구간 검증이며, 새 실물 전체 사이클 실행 결과가 아니다.
- 작업판 런타임 재적용, 소스/바이너리 build ID 일치, ready/plan_ready 확인. 유휴 탐색 프로세스만 새 검증기로 재로딩. 모터·MoveGroup·RViz 재시작 및 로봇 이동 없음.
- 실제 실행 작업공간과 배포 저장소 개별 파일 동기화. 다음 실행용 로컬 rebot-tasks:jazzy 이미지에도 저장.
