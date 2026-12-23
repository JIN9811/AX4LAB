# 프린터 관측 이동과 연속 후퇴 — 2026-12-03

사용자 요청에 따라 프린터 관측 MtcTask의 속도·가속도 배율만 기본 0.1에서 명시적 0.3으로 변경했다. 공통 GUI의 MTC 작업 속성에서 편집 가능한 기존 필드다. `printer-pick`은 r5, `printer-scale-utm-left/right`는 r9다. 나머지 노드·관측 목표·보정·파지 접근 속도는 보존했다.

기존 네이티브 플래너의 연속 궤적 처리를 프린터 파지에도 적용한다. 파지 전에 `lift → exit → observation/home`을 연결하고 시간을 계산하여 저장한다. 실제 실행에서는 그리퍼 접촉과 장착 확인 뒤 이 궤적을 한 번에 보낸다. 들어 올리기 후 지지면 접촉 허용이 끝나는 경계는 검증용 두 조각에 보존하며, 이 조각 때문에 실제 동작을 나누지 않는다. 기존 장착 후 충돌 검증은 유지한다.

파지 후보 선택은 [RGB-D 점군 보조](printer-rgbd-silhouette.md)를 제외하고 기존 알고리즘을 유지한다. 컬러 보조는 새로운 촬영이나 모델 로딩을 추가하지 않는다.

검증은 Python 80개 통과·선택 검사 1개 생략, 양팔의 관측/홈 후퇴 네 경로와 기존 pick/weigh 네이티브 검사 통과, GUI 관련 29개 통과다. 네이티브 검사에서 lift/exit 경계의 속도가 0이 아니고 검증용 두 조각을 합친 경로가 실제 병합 경로와 같음을 확인했다. 과거 베드 중심 Y값을 사용하던 두 테스트 fixture는 현행 모델 상수를 참조하도록 갱신했다.

실행 작업공간과 배포 저장소에 반영했다. `rebot-tasks:printer-rgbd-continuous-20261203` 및 `rebot-tasks:jazzy` 이미지에 새 실행기를 넣고 유휴 작업판·비전 워커를 갱신했다. 네이티브 빌드 ID는 `a61f8e1f8cffd13b00e3bab480b3f1a9d1a7bbd88481c17378b20e994ff32356`이다. 실제 API에서 소스/실행기 ID 일치, 실행 준비, GraspNet 사전 로딩, D555·양팔 D405 스트리밍을 확인했다. 모터 제어기·MoveGroup·RViz 프로세스는 유지했으며 이 적용 과정에서 실제 로봇 경로를 실행하지 않았다.

현장 기록: `work/printer-motion-continuity-20261203/`의 작업 전후 JSON 및 `live-verification.json`. 이전 실행 준비 오류에 대한 공통 복구 경로는 [MTC 복구 API](mtc-execution-recovery-api.md)를 따른다.
