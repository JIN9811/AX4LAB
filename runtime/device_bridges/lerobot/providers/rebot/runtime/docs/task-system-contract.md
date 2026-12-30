# 공통 작업 시스템 계약

확정일: 2026-12-01. 사용자의 반복된 지시와 같은 날의 정정 사항을 프로젝트 규칙으로 고정한다.

## 목적과 적용 범위

MTC 시스템은 특정 라이브러리나 프린터 전용 프로그램을 뜻하지 않는다. 모든 작업을 같은 정의·편집·API·실행·관측 체계로 다루는 플랫폼이다. 프린터 관측, 테이블→UTM 이송, 시편을 쥔 복귀, 교시 재생, 반복 작업 모두 이 계약을 따른다. AX4LAB와 RViz도 같은 작업/API의 클라이언트다.

```text
작업 데이터(노드·연결·속성·리비전)
  ↕ 공통 노드 라이브러리 / 캔버스 / 속성 / 상태
공통 HTTP API / JSON·XML 변환
  → 기존 BT·MTC·비전 워커 어댑터
  → 기존 플래너 / 기존 로봇 실행 경로
  → 실행 ID·작업 리비전에 귀속된 결과
```

## MTC의 소속과 진입점

MTC는 독립된 작업 편집·실행 시스템이며 향후 **매니퓰레이션 에이전트**에 연결한다. Virtual Lab 안에 작업 편집기를 통합하거나 별도 작업 관리 화면을 만들지 않는다. Virtual Lab은 환경·모델·정렬을 담당한다.

기존 `http://127.0.0.1:8787/`에서 같은 작업 원본/리비전을 실제 로봇 또는 Isaac Sim 대상으로 실행한다. 대상 선택은 작업을 수정하거나 복제하지 않는다. 8790은 내부 대상 라우터이며 브라우저로 열면 8787로 이동한다. 실행 기록·취소·재연결만 실제 대상에 귀속된다. Isaac의 실행 스냅샷은 독립 편집 저장소가 아니다.

## 변경 금지 대상

GUI 표현을 위해 성공한 알고리즘을 수정하지 않는다. 특히 D555→D405 역할, 촬영 시점, GraspNet/YOLO/FoundationPose 선택, 후보 순서, 접근·파지·이송·놓기·후퇴·홈 순서, 연속 동작, RViz와 맞춘 스케일링, 보정값, 그리퍼 범위, 끊긴 UTM 값 유지와 기존 복구 정책은 별도 요청 없이 바꾸지 않는다.

문서의 옛 날짜·기억한 수치로 현행 값을 덮어쓰지 않는다. 현재 실행 작업공간과 저장된 작업을 기준으로 비교한다. 새로운 GUI를 붙였다는 이유로 계획 전용으로 전환하거나 추가 촬영·대기·재검증을 끼워 넣지 않는다.

## 노드와 편집

- 라이브러리 명칭은 **노드 라이브러리**이며 BT 노드와 네이티브 MTC 노드를 함께 제공한다.
- 순서 실행(Sequence/SerialContainer), 대안 실행(Fallback/Fallbacks), MoveTo, Merger처럼 같은 사용자 개념의 형식은 한 항목에서 명시적으로 선택한다. 형식이 다르면 의미·허용 자식을 숨기지 않는다. 내부 저장 타입을 삭제하거나 기존 작업을 자동 변환하지 않는다.
- 장비·작업 이름이 아니라 선택한 노드의 형식과 능력이 속성 양식을 결정한다. 같은 형식의 노드는 어느 작업에 넣어도 같은 기능을 가진다.
- BT는 작업 실행 순서와 재시도 등 외부 흐름을, 네이티브 MTC는 경로 단계·컨테이너를 표현한다. 이 차이를 지운 가짜 공통 실행기를 만들지 않는다. 하나의 편집 시스템에서 그 계층과 경계를 명시한다.
- 기존 이송 워커의 단계 정의는 기존 어댑터에 다시 저장한다. 단순히 비슷해 보이는 MoveTo들로 재작성해서 기존 경로를 대체하지 않는다.
- 이송 내부도 공통 계층 캔버스와 노드 라이브러리를 사용한다. 후보 루트의 SerialContainer와 브랜치 안의 MoveTo/ModifyPlanningScene은 기존 배열 정의에 대응한다. 실행기가 생성하는 Task/FixedState/후보 전략을 사용자 동작 체인의 일부처럼 늘어놓지 않는다. 지원하지 않는 형식은 이유를 표시하며 바깥 작업에 몰래 추가하지 않는다.
- 순서 배열을 사용하는 어댑터에서는 연결 변경이 순서 변경이며 삭제하면 이웃을 이어준다. 자유 그래프와 다른 저장 제약을 숨기지 않는다. 노드 위치 조정만으로 실행 정의를 바꾸지 않는다.
- 추가·삭제·연결·순서·속성 변경은 GUI에 실제 조작 경로가 있어야 한다. 읽기 전용 실행 결과는 결과라고 표시한다. 지원하지 않는 임의 변경을 지원한다고 주장하지 않는다.
- 문구·확대/축소·전체 보기·구성/실행 상태·라이브러리 접근은 공통 컴포넌트로 제공한다. 도메인에 따른 필드 차이는 허용하지만 작업마다 별도 화면 동작을 만들지 않는다.

### Workflow rows and recording

**Detailed** is the default across tasks. **Simple** uses the existing task tree and its saved layout. Both views use the same compact task cards. Each card represents a stored node. The **Add row** control inserts a catalog node through the existing editor operations. Multi-selection must preserve individual nodes and connections. Changing the view does not change the saved definition, execution mode, revision or recording boundaries.

The canvas and recorder address a stage by its owning task node, branch or container path and local stage ID within the saved revision. The same local ID may occur on both arms. Use recorded events to label frames and keep an enclosing node when timing cannot distinguish the individual stages. The review editor can split and reassign those frames.

## 저장·API·실행·결과

- `GET/PUT /api/tasks/{id}`의 작업 정의와 기대 리비전이 기준이다. 가져오기·복제는 초안이며 저장/실행을 자동으로 하지 않는다.
- 경로 계획과 실제 실행은 사용자에게 노출된 노드 설정이다. 해당 형식이 지원하는 경우 공통 **동작 방식** 필드에서 바꾼다. 지원하지 않는 실행 모드를 추가한 것처럼 표시하지 않는다.
- UI에서 작업을 열거나 다른 계층으로 이동하면 실행 데이터가 그대로여야 한다. 실행 버튼은 기존 공통 `/api/runs`를 사용한다.
- 로컬에 열린 리비전과 서버 리비전이 달라지면 공통 안내와 명시적 새 버전 열기를 제공한다. 저장되지 않은 편집은 보존한다.
- 구성 완료는 문법·연결 상태이며 실제 경로 성공 또는 실물 성공이 아니다. 실행 결과는 작업 ID·리비전·실행 ID가 맞을 때만 현재 작업에 표시한다.
- 새 화면·재접속·리비전 갱신은 로봇 실행, 모터 토크 변경, 프로세스 교체의 권한이 아니다.

## 완료 기준

1. 모든 기존 작업과 빈 작업에서 같은 노드 라이브러리를 사용한다.
2. 같은 기능의 항목이 두 라이브러리에 중복되지 않는다. 기존 타입은 가져오기·저장·실행 호환성을 유지한다.
3. 모든 캔버스가 같은 구성/모드/편집 안내 규칙과 보기 도구를 사용한다.
4. 사용자 수정 없이 열기·이동·확대/축소만 한 작업의 정의·리비전·실행 XML은 변하지 않는다.
5. 작업의 서버 상태와 열린 초안이 다르면 이를 숨기지 않는다.
6. 변경 전후 기존 작업·알고리즘 파일 비교와 필요한 GUI 회귀 검사를 수행한다. 하드웨어 미실행 검사를 실물 검증이라고 보고하지 않는다.

이 계약은 앞으로의 공통 시스템 수정에도 적용한다. 세부 점검 결과는 [2026-12-01 작업 점검](task-system-audit-2026-12-01.md)에 기록한다.
