# AX4LAB Tasks — BT.ROS2 웹 작업 콘솔

모든 작업과 편집 기능은 [공통 작업 시스템 계약](task-system-contract.md)을 따릅니다. [2026-12-01 전체 작업 점검](task-system-audit-2026-12-01.md)에 적용 범위와 보존 결과를 기록합니다.

실행 오류 뒤 준비 상태 옆의 **복구** 버튼과 외부 호출은 같은 [MTC 복구 API](mtc-recovery-api.md)를 사용합니다. 현재 자세와 시편을 유지하며 중단 상태를 해제합니다.

작성: 2026-11-17. 웹 콘솔과 CUI가 같은 작업 문서와 실행 API를 사용한다. 공식 **BehaviorTree.ROS2**가 트리를 실행하고, 이동·집게 노드는 기존 MoveIt Task Constructor(MTC) 실행 경로를 호출한다. 모터 owner·MIT 게인·중력보상·CAN 경로는 유지한다. 녹화 재생에는 기존 MoveIt 실행 어댑터에 팔·집게 동기화 처리를 추가한다.

The editor uses the dark Runtime IDE palette. Its header frames just the symbol from AX4LAB’s `runtime/web/static/ax4lab-logo-transparent.png`. The standalone build bundles the same artwork in `console/web/src/assets/`. The browser tab keeps `console/web/public/ax4lab-logo.png`. The `rebot-tasks` command and ROS/API identifiers stay unchanged.

## 비전 카메라 API

작업 도구의 **비전 카메라**에서 상부 D555와 양쪽 손목 D405를 관리한다. 콘솔은 새 프레임 시각을 기준으로 스트리밍과 연결 오류를 표시한다.

| HTTP 요청 | 동작 |
| --- | --- |
| `GET /api/grasp/cameras` | 카메라별 `mode`, `state`, `last_frame_at`, `in_use`, `error` 조회 |
| `PATCH /api/grasp/cameras/{camera}` | `{"mode":"connected"}` 또는 `{"mode":"disabled"}` 적용. D405는 `{"mode":"auto"}`도 지원 |

카메라 ID는 `d555`, `d405_left`, `d405_right`다. 변경 요청에는 `GET /api/session`에서 얻은 `X-Rebot-Token` 헤더가 필요하다. 실행 중 설정 변경은 HTTP 409를 반환한다. `last_frame_at`은 마지막 RGB-D 프레임의 Unix 시각이며 대기 중에는 `null`이다.

D405의 기본값 `auto`는 작업 시작 시 예열하고 작업 종료 후 연결을 해제한다. `connected`로 설정하면 작업 사이에도 스트림을 유지한다. 테이블 이송을 시작할 때 활성 D555가 프레임을 보내지 않으면 연결을 한 번 복구하고 촬영을 재시도한다.

구역 간 파지·이송은 기존 작업에 [MTC 시편 이송 노드](mtc-workcell-transfer.md)를 추가해 설정한다.

## 사용법

```bash
# 모터 없이 작업의 순서·반복·취소만 시험. 기본 모드.
rebot-tasks start
# 브라우저에서 http://127.0.0.1:8787/ 열기
rebot-tasks status
rebot-tasks logs
# 콘솔과 BT 실행기만 종료. 실행 중 작업은 취소 요청 후 결과를 기다린다.
# 기존 플래닝/모터 owner를 종료하거나 토크 OFF를 보내지 않는다.
rebot-tasks stop
```

첫 화면의 왼쪽 목록에서 **순서와 반복 · 동작 모의**를 선택 → **검증** → **동작 모의 실행**을 누르면 대기 두 단계를 세 번 반복한다. 실행 중에는 노드별 상태가 표시되고, **취소 요청** 후 실행기가 최종 응답해야 **취소 완료**가 된다. 시작·새로고침·재접속만으로 작업을 실행하지 않는다.

실제 로봇에 연결하려면 기존 플래닝 세션을 별도로 준비한 뒤 다음 명령으로 모드를 바꾼다. 아래 명령은 모터를 자동으로 켜거나 오류를 리셋하지 않는다.

```bash
rebot-tasks stop
# 기존 rebot-planning 세션이 실행 중이고 준비되어 있을 때만 연결된다.
rebot-tasks start --mode planning
```

플래닝 모드에서는 현재 `/move_group`의 모델·관절 제한·OMPL 설정을 읽어 사용한다. 저장 자세 목록은 현재 로봇 모델의 warehouse에서 읽는다. 시작할 때 DB를 임의 생성하거나 기존 DB를 수정하지 않는다. 읽기 전용 SQLite 연결로 개인 스냅샷을 만들고 표준 MoveIt warehouse API로 조회한다.

RViz에 저장한 자세가 웹에 안 보이면 `rebot-tasks connector`에서 `mode: planning`, `ros_domain: 73`인지 확인한다. 기본 `simulation` 모드는 실제 저장 자세를 조회하지 않는다. MoveIt의 선언만 되고 값이 없는 선택 설정은 연결기가 나누어 조회해 제외하며, 필수 URDF·SRDF는 반드시 확인한다. 일부 미설정 항목 때문에 전체 모델 읽기가 실패하지 않도록 처리한다.

`HOME`은 현재 SRDF의 양팔 `home` 값(팔 관절 12개, 모두 0 rad)을 기존 warehouse에 저장한 자세다. 집게값은 포함하지 않아 홈 이동 시 집게 목표를 유지한다. 왼팔·오른팔·양팔 그룹에서 같은 이름을 선택할 수 있다.

MTC는 기존 `/get_planning_scene` 장면을 받아 사용한다. `Current retained target: in collision`으로 첫 단계가 실패했던 원인은 장면 ACM에서 `cas_scale_body`–`table_top`의 의도된 지지 접촉 허용이 사라진 것이었다. `tools/scale_scene.py`는 2초 간격으로 기존 장면의 저울 객체와 해당 항목을 확인하고, 항목만 누락됐으면 geometry·시각화·다른 충돌 항목을 유지한 채 그 한 쌍만 복구한다. MTC 충돌 검사는 끄지 않는다. MoveIt의 팔 그룹 검사와 MTC의 전체 시작 장면 검사는 검사 범위가 달라 이 문제의 표시가 달랐다.

## 저장 자세 1 → 2 반복 만들기

1. RViz의 Stored States 또는 기존 Teaching 기능에서 실제 자세를 저장한다.
2. 콘솔에서 **새 작업**을 만들고 루트 **순서 실행** 노드를 선택한다.
3. **반복**을 추가한 뒤 반복 노드 아래 **순서 실행**을 하나 추가한다.
4. 그 순서 노드에 **저장 자세 이동** 두 개를 추가한다. 각각 그룹과 저장 자세 이름을 선택한다. 양팔 동시 이동은 `both_arms`다.
5. 반복 속성에서 횟수 또는 시간(초)을 지정한다. 10분은 `600`, 15분은 `900`이다. **시간 반복은 진행 중인 한 사이클을 끝내고 종료하므로 지정 시간을 넘길 수 있다.**
6. **저장 → 검증 → 실제 실행** 순서로 사용한다. 오류가 나면 하단 이벤트에서 실패 노드를 확인한다. Retry를 넣지 않으면 이동 실패를 자동 재시도하지 않는다.

집게는 **그리퍼** 노드를 추가해 왼쪽/오른쪽 및 열기/닫기를 고른다. 현재 SRDF의 `open`/`closed` 상태를 사용하며, 자체적인 각도·토크 값은 만들지 않는다. Wait는 모터 토크 OFF가 아닌 작업 대기다. 정지 중 자세 지지는 기존 제어기가 담당한다.

### 이동 노드의 그리퍼 동작

**저장 자세 이동**을 선택하고 오른쪽 **그리퍼 동작**에서 선택한다.

| 선택 | 동작 |
|---|---|
| 현재 그리퍼 상태 유지 (기본) | 팔 관절만 이동한다. 저장 자세에 집게값이 있어도 집게 목표는 보내지 않으므로 기존 집게 제어 목표를 유지한다. |
| 저장된 그리퍼값 적용 | 팔 이동을 마친 뒤 선택 팔의 저장된 집게값을 적용하고, 완료 후 다음 노드로 넘어간다. |

예를 들어 `A로 이동(유지) → 그리퍼 닫기 → B로 이동(유지) → 그리퍼 열기`로 구성하면 운반 중에 저장 자세의 집게값 때문에 집게가 열리지 않는다. 저장할 때는 팔과 집게값을 함께 보관하며, 이동할 때 적용 여부만 선택한다. 기존 팔 전용 저장 자세에 집게값이 없으면 `saved`에서도 집게 목표를 만들지 않는다.

GUI/CUI 공통 필드는 `MoveTo.params.gripper_mode`이고 값은 `preserve` 또는 `saved`다. 이전 JSON/XML에 필드가 없으면 `preserve`로 실행한다. XML 내보내기는 기본값도 명시한다.

```xml
<RebotMoveTo name="carry" group="left_arm" state="B"
             velocity="0.3" acceleration="0.3" gripper_mode="preserve"/>
```

이 옵션은 저장 자세 이동에만 적용된다. 별도 **그리퍼** 노드와 **기록 궤적 재생**의 시간별 집게 동작은 그대로 사용한다.

새 작업의 최상위 순서 실행 노드는 **작업 흐름**이라는 기본 이름으로 만든다. 기존 저장 작업과 사용자가 붙인 이름은 자동으로 바꾸지 않는다.

첫 노드도 일반 노드처럼 편집한다. 기존 **PLAY**는 저장된 이름일 뿐 고정된 실행 버튼이 아니다. 노드를 선택한 뒤 **노드 유형**에서 종류를 바꿀 수 있다. 하위 동작을 가진 노드는 자식 수가 맞는 유형으로만 직접 변경하며, 자식이 여러 개인 순서 전체에 반복·재시도 등을 적용하려면 **부모로 감싸기**를 사용한다. **노드만 삭제 · 자식 유지**는 자식이 하나인 경우 그 자식을 승격하고, **하위 트리 삭제**는 선택한 노드와 하위 동작을 함께 지운다. 둘 다 실행 취소가 가능하다. 첫 노드를 지운 빈 초안에서는 팔레트의 원하는 노드를 새 첫 노드로 추가한다. 빈 초안은 로컬에서 복구되지만 저장·검증·실행할 수 없다.

노드의 화면 좌표와 실행 순서는 별개다. 연결선 번호와 속성 패널의 **하위 동작 순서**가 실행 순서를 결정한다. 위/아래 이동, 부모 변경, 복제·삭제, undo/redo를 지원한다. JSON은 이름·레이아웃을 보존하고 XML은 실행 구조·매개변수를 교환한다.

### MTC 단계 사이 준비 시간 개선 (2026-11-18)

`src/rebot_bt_console/src/motion.cpp`는 각 동작의 작업 스레드에서 새 PlanningScene을 만들었다. FCL 형상 캐시는 스레드별이라 매번 로봇의 상세 충돌 메시를 다시 구성해 약 2.95초가 들었다. `include/rebot_bt_console/planning_scene_factory.hpp`는 로봇 모델의 빈 장면을 실행기 수명 동안 유지하고, 그 형상을 공유하는 새 장면에 **매 요청 최신 MoveGroup 전체 장면**을 적용한다. 장애물 이동·삭제, 장착물, 충돌 허용 행렬, 현재 관절 상태는 요청마다 새로 적용한다. 부분 장면은 거부한다.

같은 실장면을 복제한 시험에서 작업 스레드별 준비 시간은 기존 2.94~2.99초에서 0.075~0.092초로 줄었다. 이는 장면 준비 구간의 측정값이며, 경로 계획·충돌 검사·실제 이동 시간은 별도다. 이전 경로를 재사용하거나 다음 단계를 미리 실행하지 않는다. 모터 속도·가속도·토크·MIT 설정과 기존 충돌 판단은 바꾸지 않는다.

장면 갱신·분리 C++ 회귀 검사와 실제 모델 준비 시간 비교, 웹의 루트 변경/감싸기/삭제/undo/빈 초안 복구를 검증했다. 이 변경의 검증은 실물 이동을 포함하지 않는다.

## GUI/CUI 공통 기능

| 기능 | 현재 구현 |
|---|---|
| 작업 라이브러리 | 검색, 이름 있는 초안·복제, 저장, 보관·복원·영구 삭제, 수정 리비전 충돌 검사 |
| 트리 편집 | 순서/대안/반복/재시도/이동/집게/대기, 순서 번호, 속성 편집, undo/redo |
| 교환 | JSON 가져오기/내보내기, 제한된 BT.CPP v4 XML 가져오기/내보내기·미리보기 |
| 검증 | ID·깊이·개수·자식 수·매개변수 범위, 런타임 팩토리 재검증 |
| 실행 | 저장된 리비전만 실행, 하나의 활성 작업, 실행 모드 일치 검사 |
| 관찰 | 노드별 상태, 시각·실행 ID·리비전·오류, 실행 이력 |
| 취소 | 목표 수락 전 취소, 지연 수락 취소, 하위 MTC 종료 확인, 불명 상태 잠금 |

```bash
# GUI와 동일한 저장소/API를 사용하는 명령
rebot-tasks task list
rebot-tasks task show workflow_demo
rebot-tasks task xml workflow_demo > workflow_demo.xml
rebot-tasks task validate task.json
# 새 작업 저장. 기존 작업 수정은 --revision N을 반드시 지정한다.
rebot-tasks task save task.json
rebot-tasks task save task.json --revision 1
# 가져오기 검증 후 JSON을 출력한다. 자동 저장/실행은 하지 않는다.
rebot-tasks task import workflow_demo.xml
rebot-tasks run workflow_demo --revision 1 --mode simulation
rebot-tasks cancel
rebot-tasks history
rebot-tasks result RUN_ID
# UNKNOWN의 결과를 성공으로 바꾸는 명령이 아니다.
# 미확정 클라이언트 요청이 없고, 같은 모드 실행기에 새로 조회하여 idle일 때만
# '결과 불명' 이력을 수동 종결한다. 늦게 수락될 목표가 있으면 거절된다.
rebot-tasks resolve RUN_ID
```

## 구조와 기존 동작의 차이

```mermaid
flowchart LR
  GUI[웹 트리 편집기] --> API[로컬 HTTP API]
  CLI[rebot-tasks CUI] --> API
  API --> STORE[작업 리비전 / 실행 스냅샷]
  API -->|공식 ExecuteTree 액션| BT[BehaviorTree.ROS2]
  BT --> MTC[MTC MoveTo / Gripper]
  MTC -->|/mtc_native/execute_task_solution| MG[기존 move_group]
  MG --> CTRL[기존 물리 컨트롤러]
  BT -->|노드 상태 / 최종 결과| API
```

기존 RViz MTC의 고정된 두 자세 반복 기능은 유지한다. 새 콘솔에서는 작업 순서·반복·집게·대기를 데이터로 구성한다. BT Sequence는 각 하위 동작의 성공 후 다음 단계로 이동한다. Fallback은 실패 시 다음 대안, Retry는 같은 하위 작업을 재시도한다. MoveTo는 기존 장면과 해당 그룹의 최신 accepted targets를 시작 상태로 사용해 MTC 계획을 만든 뒤 기존 네이티브 실행 액션에 전달한다. 별도 관절 목표 퍼블리셔를 만들지 않는다.

### 변경 경로

| 경로 | 역할 |
|---|---|
| `console/web/` | React/React Flow 웹 편집기·속성·이벤트·이력 |
| `console/rebot_tasks/model.py` | 허용된 작업 형식 및 XML 교환 |
| `console/rebot_tasks/store.py` | 원자적 파일 저장, 리비전 충돌 방지 |
| `console/rebot_tasks/runs.py` | 실행 스냅샷, 단일 실행·취소 상태 |
| `console/rebot_tasks/server.py` | 같은 출처·세션 토큰·루프백 HTTP API |
| `console/rebot_tasks/ros_runtime.py` | 공식 ROS 액션 클라이언트·피드백·결과 |
| `console/rebot_tasks/cli.py`, `console/rebot-tasks` | 웹과 동일한 API 및 전용 컨테이너 시작/종료 |
| `src/rebot_bt_console/` | 공식 TreeExecutionServer 파생 실행기와 MTC 노드 |
| `console/runtime/planning_parameters.py` | 실행 중 move_group 설정 읽기 |
| `console/runtime/btros2-lifecycle.patch` | 공식 실행기의 종료·예외 처리 보완 및 사용하지 않는 Groot 포트 비활성화 훅 |

공식 원본은 예외 시 하위 트리의 halt/완료 콜백이 누락되고 실행 스레드를 소멸 전에 join하지 않는 경로가 있었다. 작은 재현 가능한 패치로 보완했다. 목표 수락·틱·ROS 액션 실행 자체는 공식 실행기를 사용한다. 네이티브 결과를 확인할 수 없으면 일반 실패로 재시도하지 않고 `UNKNOWN`으로 잠근다. 이 패치는 로봇 제어기 소스나 토크 처리 패치가 아니다.

## 저장 위치와 재현

실제 실행 루트는 `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit`이다. 실행기는 `~/.local/bin/rebot-tasks` → 이 루트의 `console/rebot-tasks`로 연결한다.

- 작업: `.runtime/task-console/tasks/*.json`
- 실행 이력: `.runtime/task-console/runs/*.json` — 저장 시점 작업 전체 스냅샷과 XML SHA-256 포함
- 컨테이너: `rebot-task-console`; 이미지: `rebot-tasks:jazzy`
- 모의 실행: 별도 컨테이너 네트워크, ROS domain 178, CAN 장치 마운트 없음, HTTP만 `127.0.0.1:8787`에 공개
- 플래닝 연결: 기존 ROS domain 73, 기존 작업공간 읽기 전용 마운트
- BT.ROS2 고정 커밋: `6c6aa078ee7bc52fec98984bed4964556abf5beb`, `console/upstream.lock` 참조
- 프런트엔드: `package-lock.json`으로 고정; ROS 배포판 Jazzy

```bash
# 이 PC의 기존 MTC 기반 이미지가 필요하다.
# ROS 의존성 이미지 + 핀 고정 공식 소스 + 자체 런타임 + 웹 번들 빌드
rebot-tasks build
```

`rebot-planning-mtc-build:local` 이미지는 이 장비의 기존 기반이다. 새 PC에서는 동일 ROS/MTC/warehouse 의존성이 있는 기반을 준비해야 하므로 완전히 독립된 설치 패키지라고 주장하지 않는다. `build`는 로봇을 시작하지 않는다. 브라우저용 서버는 내장 로컬 서버이며 외부 공개·다중 사용자 인증은 이번 범위가 아니다.

## 참고 문서와 범위

공식 설명서를 조사한 기능표와 각 출처는 [task-console-references.md](task-console-references.md)에 있다.

- 트리 실행·ROS 액션은 [BehaviorTree.ROS2](https://github.com/BehaviorTree/BehaviorTree.ROS2)와 [공식 통합 문서](https://www.behaviortree.dev/docs/ros2_integration/)를 따른다.
- 트리 편집·XML·실행 상태 UX는 [Groot2 설명서](https://www.behaviortree.dev/groot/), [MoveIt Pro 작업 편집](https://docs.picknik.ai/tutorials/quick_start_intro/), [FlexBE 편집기](https://flexbe.readthedocs.io/en/latest/fbetut_2.html)를 참고했다. 상용 제품 코드를 복제하지 않았다.
- 저장 충돌은 [Node-RED 리비전 API](https://nodered.org/docs/api/admin/methods/post/flows/)의 방식을 참고해 expected revision과 HTTP409로 처리한다.
- 캔버스는 MIT 라이선스 [React Flow](https://github.com/xyflow/xyflow)이며, 실행 순서는 별도 작업 모델이 관리한다.

작업 노드 14종과 아래의 네이티브 MTC 단계 14종을 제공한다. 임의 플러그인·Script·SubTree·blackboard 식·외부 include·무한 반복·BT Parallel·브레이크포인트·로그 타임라인 재생은 구현 범위에 포함하지 않는다. MTC의 Merger는 독립적인 운동을 병합하는 실제 MTC 컨테이너다. AX4LAB 등 외부 GUI는 공통 커넥터 API/클라이언트로 연결한다.

### 공통 노드 라이브러리 (2026-12-01)

노드 라이브러리는 빈 작업과 모든 기존 작업에서 동일하게 표시한다. 작업 형식 14종과 경로 형식 14종을 한 목록에서 제공한다. 순서 실행(Sequence/SerialContainer), 대안 실행(Fallback/Fallbacks), MoveTo, Merger의 중복 항목은 하나로 묶어 24개 항목으로 표시하며, 클릭하면 실행 의미에 맞는 형식을 선택한다. 기존 타입·API·실행기는 그대로 유지한다. 일반 작업에서 경로 노드를 선택하면 현재 트리에 MtcTask를 추가하고 하위 편집 화면을 연다. 경로 편집 중에는 현재 컨테이너에 추가하며, 작업 형식의 노드는 외부 작업 트리에 추가한다. 기존 하위 그래프를 자동 변환하거나 삭제하지 않는다.

트리·기존 이송·경로 캔버스는 공통 보기 도구와 편집 상태를 사용한다. 구성 상태와 실제 실행 결과는 구분한다. 계획/실행을 선택할 수 있는 노드는 공통 **동작 방식** 필드를 사용하며 기존 저장값을 그대로 표시한다. 서버에 더 높은 리비전이 생기면 안내하고 **서버 버전 열기**를 제공한다. 로컬 수정이 있으면 기존 변경사항 버리기 확인을 거치며 자동으로 덮어쓰지 않는다.

| 단계 | GUI에서 설정하는 내용 |
|---|---|
| FixedState / CurrentState | 시작 SRDF 자세 또는 현재 상태 |
| MoveTo / MoveRelative / Connect | 팔·그리퍼 그룹, 목표 출처·자세, 상대 이동, 솔버 |
| GeneratePose / GeneratePlacePose | 모니터 단계, 기준 좌표계, XYZ·쿼터니언, 놓을 객체 |
| GenerateGraspPose | 모니터 단계, 객체, 엔드 이펙터, 열림·파지 자세, 각도 간격 |
| ComputeIK | 하위 자세 생성기 하나, 그룹, 엔드 이펙터, IK 프레임, 해 개수·간격·시간 |
| ModifyPlanningScene | 객체 부착·분리와 부착 링크, 충돌 허용·금지와 링크 목록 |
| SerialContainer | 하위 단계 추가·삭제와 순서 연결 |
| Alternatives / Fallbacks / Merger | 독립 분기 추가·삭제와 분기 순서 |

**하위 단계 열기**로 들어가고 상단 경로로 돌아온다. SerialContainer 내부는 연결선으로 순서를 정하며, 병렬 컨테이너의 분기는 속성의 위로/아래로 버튼으로 순서를 정한다. 단계·연결 삭제, 실행 취소·다시 실행, 중첩된 초안 저장, XML 내보내기·가져오기를 지원한다. 수동 JSON 입력 없이 구성한다.

API의 `MtcTask.params.mtc_task`에 같은 편집 구조를 저장한다. 루트는 `{group,nodes,edges,layout}`, 컨테이너와 ComputeIK에는 `children:{nodes,edges,layout}`가 추가된다. XML 실행 포트는 편집 위치만 제외하고 중첩 구조와 속성을 보존한다. `operation=plan`은 경로 계획, `operation=run`은 네이티브 MTC 계획 후 기존 ExecuteTaskSolution 실행 경로를 사용한다. 실제 실행은 CurrentState 또는 FixedState(current)에서 시작한다. 기존 프린터 작업의 목표와 속도 설정을 자동으로 변경하지 않는다.

모의 실행은 워크플로/ROS 액션 동작 시험이다. 실제 로봇의 IK·충돌·경로·저장 자세 유효성을 검증한 것으로 해석하지 않는다. 이번 작업에서는 실제 로봇 명령을 실행하지 않았다. MTC 연결은 분리된 시험 장면과 시험용 네이티브 액션으로 확인한다.

## 검증 명령

```bash
# 저장/XML/상태 전이/API 경계
PYTHONPATH=console python3 -m unittest discover -s console/tests -p 'test_*.py'
# 프런트엔드 편집·상태·HTTP 계약
(cd console/web && npm test && npm run build)
# 전용 모의 콘솔이 켜진 상태에서 HTTP → 공식 ROS 액션 전체 연결
python3 console/tests/http_smoke.py
# ROS 전용 smoke는 domain178의 분리 환경에서만 실행
# console/tests/ros_smoke.py, CTest: restricted_xml / owner_status / native_outcome_guard
```

브라우저 검증 대상은 데스크톱 1536×1024와 좁은 창 900×800이다. 별도 Browser 플러그인은 없어서 설치된 Playwright/Chromium으로 검증했다. 디자인 컨셉 대비 의도적으로 한국어 라벨, 실제 모드·실행 상태, 노드 실행 순서 번호, 작은 창의 패널 탭을 추가했다.

### 최초 콘솔 검증 결과 (녹화 확장 전)

- Python 모델/저장/API/실행 상태 회귀 19개, 프런트엔드 15개 통과.
- CTest 3개, 공식 ROS 액션 모의 5개, 분리된 MTC/warehouse 통합 5개, HTTP 전체 연결 2개 통과: 총 49개.
- 실제 브라우저에서 작업 편집 → 저장 → 새로고침 → 검증 → 실행 → XML 다운로드 → 삭제, 예제 반복 완료·취소 확인. 관련 JavaScript/리소스 오류 없음.
- 1536×1024 및 900×800에서 렌더링/패널 전환/캔버스 맞춤 확인.
- 시험용 실행기만 잠시 정지시켜 연결 손실이 UNKNOWN으로 표시되고, 복귀 후 기존 목표 취소가 CANCELED로 끝나는 것 확인.
- 실제 실행 경로와 배포 저장소의 새 소스 파일 해시 일치 확인. 현재 콘솔은 모의 모드이며, 이번 검증 중 실제 로봇은 움직이지 않았다.


## KO/EN·포즈·녹화 확장 (2026-11-17)

헤더에는 AX4LAB 로고와 기능 컨트롤만 두고 설명 문구를 제거했다. 오른쪽 네모 KO/EN으로 언어를 바꾸며 브라우저에 선택을 기억한다. 사용자 작업명·저장 이름·리비전은 번역하지 않는다. AX4LAB 색상과 글꼴 규칙을 BT 노드·패널·모달에 적용했다.

RViz Teaching의 **Save current pose**는 현재 실측 양팔과 집게를 기존 warehouse에 저장한다. RViz에서 이름을 비우면 `pose_001`, `pose_002`처럼 기존 저장 목록의 다음 번호로 저장한다. **Record**, **Stop & save**, **Cancel recording**은 독립 녹화 노드에 요청한다. 팔 선택은 녹화할 쪽을 정한다. 녹화 버튼은 티칭 모드·토크를 켜지 않으며 기존 티칭 제어를 그대로 사용한다. 웹에서는 상단 연결 표시를 눌러 동일 기능을 사용한다. [GUI Connector](gui-connector.md)에 API·Python·CLI 계약을 정리했다.

**녹화 재생 / ReplayTrajectory** 노드를 추가하고 목록에서 녹화를 선택한다. `speed=1.0`은 녹화 시간, `0.5`는 두 배 긴 재생이다. 허용 범위는 0.1~1.0이며 관절 제한에 맞추기 위해 더 느려질 수 있다. 먼저 첫 실측 상태까지 MoveIt으로 접근한 뒤 녹화된 팔과 집게를 함께 재생한다. **MoveTo**는 기본적으로 현재 집게 상태를 유지한다. **저장된 그리퍼값 적용**을 선택했을 때만 선택 팔의 저장된 집게값을 팔 이동 뒤 복원한다.

녹화는 `.runtime/teaching-trajectories/<id>.json`에 원자적으로 저장한다. 50Hz까지 관측하며 최대 1시간·180001점·64MiB다. 시간/샘플 한도에 도달하면 완료된 녹화를 저장하고 상태에 알린다. 피드백이 끊기거나 fault가 발생하면 불완전한 녹화를 폐기한다. 첫 시각은 0, 이후 시각은 단조 증가하며 `joint_names`, `joint_units`, `model_sha256`를 함께 저장한다. 팔은 rad, 모델의 직동 집게는 m다. 모터의 raw radians를 집게의 m로 오해하지 않는다. 음수 실측도 자르지 않는다. 모델 해시는 재시작 때 실측으로 바뀌는 `ros2_control`의 `initial_value` 값만 제외하고 계산한다. 기구·관절·제한·SRDF가 같으면 재시작 뒤에도 녹화를 읽을 수 있고, 모델이 달라지면 거절한다.

재생 전에는 파일·모델·관절·시간·충돌·명령 범위를 확인한다. 저장된 실측값이 현재 명령 범위를 벗어나면 조용히 잘라 보내지 않고 이유를 표시한다. 현재 물리 집게 서비스는 0~270도 모터 목표를 지원하므로 이 범위를 벗어난 실측 녹화는 저장될 수 있어도 해당 물리 경로로 재생할 수 없다. 파일을 수정해 경계를 숨기지 않는다.

기존 집게 액션은 마지막 점 하나를 실행했으므로 그대로 연결하면 녹화 중 여닫는 타이밍이 사라진다. 준비 서비스가 선택한 팔·집게의 정확한 트래젝토리를 한 묶음으로 등록하고 모든 액션이 들어온 뒤 시작한다. 기본 실행 경로에서는 기존 가상 JointTrajectoryController가 팔 각도를 샘플링하고, 집게는 그 컨트롤러의 `desired.time_from_start`에 맞춰 기존 집게 서비스로 보낸다. 모든 선택 팔의 목표가 수락된 뒤 공통 시작 시각에 실행한다. 기존 로컬 버퍼 모드를 명시적으로 사용하는 경우에는 owner의 팔 트래젝토리 경과 시간을 사용한다. 기본 실행 모드나 모터 제어 알고리즘을 바꾸지 않는다. 일부 액션만 도착하면 시작하지 않는다. 집게 명령의 응답이 확인되지 않으면 새 재생을 겹쳐 보내지 않는다. 취소는 해당 묶음만 중단하며 토크 OFF를 보내지 않는다. 일반 수동 플래닝·집게 요청은 기존 방식을 유지한다.

관련 파일은 `teaching_trajectory.cpp`(독립 실측 녹화), `teaching_panel.cpp`(RViz 클라이언트), `connector.py`/`client.py`(공통 GUI 계약), `motion.cpp`/`trajectory.hpp`(MTC 재생), `planning_execution.py`/`planning_gripper_execution.py`(기존 실행 어댑터)다. `left_teaching`, `right_teaching`, `both_teaching` SRDF 그룹은 팔·집게를 같은 트래젝토리로 전달하기 위한 조합이며 모델의 설치 위치·관절 제한을 바꾸지 않는다.


포즈 저장은 기존 `/teaching/save` → `teaching_store` → MoveIt `RobotStateStorage` 흐름을 그대로 사용한다. DB 경로는 기존 `config/warehouse.yaml`에서 정한 `.runtime/warehouse/moveit.sqlite3`이며 별도 포즈 저장소를 만들지 않는다. 웹·RViz에서 저장한 이름은 MotionPlanning **Stored States**와 BT **저장 자세 이동** 목록에서 공통으로 사용한다. Stored States는 목록 새로고침, 웹 목록은 다음 폴링에서 반영된다. 같은 이름 덮어쓰기는 기존 규칙대로 거절한다.


### 확장 검증 결과와 범위

2026-11-17 검증은 별도 ROS domain과 모의 모터 서비스를 사용했다. 실제 CAN·모터·토크 명령은 보내지 않았다.

- 프런트엔드 28개, Python 콘솔 39개 테스트 통과. 실제 실행 이미지의 웹에서 KO/EN 유지, 데스크톱/모바일 배치, 연결 기능 표시와 모의 작업 완료·취소를 확인했다.
- 기존 SQLite warehouse에 실측 포즈 저장 → 다시 읽기 테스트에서 양팔 16개 관절·집게값을 확인했다. 음수·서로 다른 집게 실측값도 보존했다. GUI Connector HTTP → ROS 저장/녹화 서비스는 RViz 없이 별도로 확인했다.
- 녹화기·Qt 상태 갱신·모델 해시 일치 검증 통과. 재시작 초기값만 다른 모델의 녹화는 호환되고 기구·관절 제한·SRDF 변경은 구분한다.
- C++ 4개, 녹화 재생 ROS 11개, 순수 실행 조정기 6개, 기본 JTC/명시적 로컬 버퍼 각 7개 테스트 통과. 일부 액션 누락·불일치·지연 응답·취소 및 기존 일반 실행을 포함한다.
- 실제 설치된 MoveIt/JTC를 사용한 재생·취소 2개와 전체 BT → 첫 자세 접근 → 네이티브 MoveIt → 4개 팔/집게 액션 → JTC → 모의 모터 서비스 경로가 통과했다. 전체 경로의 16개 최종값이 일치했다. 이것은 실물 추종 정밀도나 실제 물체 접촉 검증이 아니다.

격리 테스트의 MoveGroup 2.12.4 프로세스는 결과를 정상 반환한 뒤 SIGINT 종료 과정에서 destructor segmentation fault가 관찰됐다. 테스트 환경의 종료 한계로 별도 기록하며, 실제 운영 환경에서도 같은 원인이라고 단정하거나 이 변경으로 해결됐다고 주장하지 않는다.

초기 검증은 `simulation` 모드에서 진행했다. 이후 RViz Teaching 저장 UI를 반영했고, 웹은 기존 `rebot-planning` 환경에 연결해 같은 warehouse의 자세 목록을 조회한다. 다시 연결할 때는 기존 플래닝을 준비한 뒤 `rebot-tasks stop` → `rebot-tasks start --mode planning`을 사용한다.

## 작업 관리 및 화면 개선 (2026-11-17)

기존 작업 문서가 관리 단위다. 별도의 프로젝트 폴더 계층을 새로 만들지 않았다. 새 작업은 이름을 정한 초안으로 시작하며, 실행 노드를 추가한 뒤 저장한다. 비어 있는 Sequence는 실행 가능한 작업이 아니므로 저장할 수 없다. 복제는 원본을 유지하고 새 ID·이름의 초안으로 연다.

- 처음 열린 빈 초안은 수정으로 표시하지 않는다. 실제 변경이 있는 작업에서 이동하면 계속 편집·변경사항 버리기·저장 후 이동을 선택한다. 저장 실패 시 이동하지 않는다.
- **작업/보관함**에서 작업을 찾아 연다. 보관한 작업은 내용을 읽거나 내보낼 수 있고, 복원한 뒤 다시 수정·실행한다.
- **영구 삭제**는 보관함에서 대상 이름을 확인한 뒤 실행한다. 이 버튼은 작업 문서를 삭제하며 기존 실행 이력은 별도로 보존한다. 보관은 삭제와 달리 같은 작업 ID로 복원된다.
- 보관/복원도 리비전이 증가한다. 다른 창의 오래된 리비전으로 변경하면 덮어쓰지 않고 다시 불러오도록 안내한다. 현재 실행 중이거나 결과가 불명인 작업의 보관·복원·삭제는 거절한다.
- 작업 목록과 노드 팔레트는 화면 높이가 줄어도 목록이 사라지지 않게 배치한다. 좁은 창에서는 기존 작업/트리/속성 탭을 사용한다.

저장 형식은 `.runtime/task-console/tasks/<id>.json` 문서에 `archived_at`을 추가한다. 기존 파일에 필드가 없으면 보관되지 않은 작업으로 읽는다. 실행 스냅샷·이력과 로봇 제어 설정은 별개다.

Node-RED의 생성·이름 편집·파일 교환, n8n의 보관·복원·영구 삭제 흐름을 참고했다. 정확한 출처와 적용 차이는 [레퍼런스 조사](task-console-references.md#작업-생성정리보관-ux-조사-2026-11-17)에 있다.

### 이번 가상 작동 확인

- 실제 브라우저에서 새 초안 → 노드 편집 → 저장 → 이름 변경 → 저장 후 다른 작업 이동 → 복제 → 보관 → 새로고침 → 복원 → 영구 삭제를 확인했다.
- 같은 화면에서 BT 모의 실행 성공과 삭제 후 실행 기록 유지, 이전 실행/취소 경로를 확인했다. JavaScript 예외는 발생하지 않았다.
- 1280×720 데스크톱과 390×844 좁은 창에서 목록·노드·연결 창을 확인했다. 낮은 데스크톱 창에서는 이벤트 영역을 줄여 노드 목록 공간을 확보한다.
- 포즈/기록 패널은 격리된 ROS·Qt 시험에서 버튼→기존 warehouse 저장과 시간/집게값 포함 기록을 확인했다. BT→첫 자세 계획→네이티브 MoveIt→가상 JTC→모의 모터 서비스 재생도 최종 16개 관절값까지 확인했다. 실제 로봇 움직임과 접촉 품질에 대한 확인은 아니다.
- 이번 작업에서는 모의 실행 웹 콘솔만 갱신했다. 모든 기존 로봇/비전 작업을 전체 재시험한 것은 아니다.

### 이동 노드 집게 선택 확인 (2026-11-17)

격리된 ROS 도메인과 가상 로봇으로 MTC가 만든 실행 목표를 확인했다. `preserve`와 옵션 생략 시 팔 관절 궤적만 생성하고, `saved`는 저장된 집게값의 복원 단계를 생성했다. 기존 녹화 재생의 집게값·타이밍 검사도 통과했다. 웹에서 두 옵션의 선택→저장→새로고침, XML 출력, KO/EN 전환을 확인했다. 실물 로봇은 작동하지 않았다.


## 장시간 반복 시 RViz MTC 표시 누적 방지 (2026-11-18)

MTC 작업 패널의 기본 `Old task handling: Keep`는 원격에서 끝난 작업도 RViz에 보관한다. 저장 자세 이동마다 새 MTC Task를 만드는 현재 실행기에서는 반복 횟수에 따라 표시용 `RemoteTaskModel`과 ROS 클라이언트가 늘어난다. 실제 장시간 반복 중 `/moveit_task_constructor/remote_task_model` 네임스페이스에 542개가 관찰됐고, RViz RSS는 약 8.2 GiB였다. 이것은 로봇 제어 프로세스가 542개라는 뜻이 아니다.

`config/grasp-search.rviz`의 MTC 패널 설정에 아래 값을 추가했다. 실제 실행 작업공간과 배포 저장소에 같은 변경을 적용한다.

```yaml
Panels:
- Class: moveit_task_constructor/Motion Planning Tasks
  Name: Motion Planning Tasks
  Global Settings:
    Task View Settings:
      Old task handling: Remove
```

RViz에서 직접 바꿀 때는 **Motion Planning Tasks → 톱니바퀴(Global Settings) → Task View Settings → Old task handling → Remove**를 선택한다. 이후 종료 통지를 받은 작업의 표시 모델을 삭제한다. 웹의 작업 문서·실행 이력·warehouse 저장 자세는 삭제하지 않으며, 경로 계획·충돌 검사·제어 주파수·토크 설정을 바꾸지 않는다. 이미 보관된 항목에는 종료 통지가 다시 오지 않으므로 이 설정만으로 과거 목록 전체가 즉시 지워지지는 않는다.

모터와 분리된 ROS domain 173의 RViz에서 표시 메시지 생성→완료를 3회 확인했다. 매회 표시 모델 수가 `1 → 0`으로 돌아왔다. 실행 액션이나 CAN 명령은 보내지 않았다. 실제 이동 중 프레임 지연 개선은 재검증이 필요하다. 작업 도중 플래닝 환경 전체를 재시작하는 방식으로 이 설정을 적용하지 않는다.

근거: [MTC TaskPanel의 Keep/Replace/Remove 설정](https://github.com/moveit/moveit_task_constructor/blob/ros2/visualization/motion_planning_tasks/src/task_panel.cpp), [TaskListModel의 종료 통지 처리](https://github.com/moveit/moveit_task_constructor/blob/ros2/visualization/motion_planning_tasks/src/task_list_model.cpp).

## MoveIt 재시작 후 MTC 모델 자동 동기화 (2026-11-18)

### 원인과 변경 전후

MoveIt은 재시작 때 현재 실측 자세를 포함하도록 세션 관절 범위를 갱신할 수 있다. 이전 작업 콘솔은 시작할 때만 `/move_group` 파라미터를 가져오고, 그 모델과 OMPL 플래너를 계속 사용했다. MoveIt만 다시 시작하면 콘솔에 이전 범위가 남았다. 실제 오류에서는 `left_joint2`의 하한이 `−0.005409875898172098`에서 `−0.008903926717598874` rad로 바뀌었는데 MTC가 이전 범위로 계획해, 실행기가 `plan start does not match live retained command; replan`으로 거절했다.

이제 MTC의 이동·집게·녹화 재생 노드가 계획을 시작하기 전에 현재 `/move_group/list_parameters`와 `/move_group/get_parameters`를 조회한다. 모델 또는 관련 계획 설정이 달라졌을 때만 새 모델, 플래너, 장면 생성기, 모델 해시를 함께 만든다. 설정이 같으면 기존 객체를 재사용한다. 반복 작업도 다음 이동 노드에서 이 확인을 거친다. 현재 충돌 장면을 별도로 조회하는 기존 동작은 유지한다.

조회 대상은 기존 `console/runtime/planning_parameters.py`와 같다. URDF·SRDF·관절/IK 설정(`robot_description*`), `ompl.*`, `planning_recovery_*`, 파이프라인 선택, 실물 계획 여부, 홈 접촉 및 이동 여유 설정이다. 모터 제어 파라미터나 warehouse 설정을 덮어쓰지 않는다. `/move_group` 조회에는 총 5초의 제한을 두고 취소를 반영한다. 조회 실패나 필수 모델 누락 시 이전 모델로 실행하지 않고 해당 노드를 실패 처리한다. 이 코드에서 모터 OFF나 전체 플래닝 재시작 명령을 보내지는 않는다.

한 번의 이동은 같은 설정 묶음을 끝까지 사용한다. 새 설정 구성에 성공한 뒤 캐시를 교체하고 녹화 메타데이터 캐시를 비운다. 새 플래너 노드에는 별도 ROS 콜백 실행기를 연결해, 실물 충돌 검증기의 실측 관절·유지 목표 구독도 계속 처리한다. 이전 설정을 사용하는 조회가 끝나면 이전 실행기도 종료된다. 실행 중인 궤적을 중간에 새 모델로 바꾸거나, 시작각 검증 허용 오차를 늘리는 수정은 아니다.

### 수정 경로와 배포

- `src/rebot_bt_console/src/planning_context.cpp`, `include/rebot_bt_console/planning_context.hpp`: 현재 설정 조회·비교·플래너 교체·피드백 콜백 수명 관리.
- `src/rebot_bt_console/src/motion.cpp`, `include/rebot_bt_console/motion.hpp`: 각 동작 전에 동기화하고 동일한 모델로 목표·현재 장면·녹화를 해석.
- `src/rebot_bt_console/CMakeLists.txt`: 새 구현 및 피드백 회귀 검사 빌드.
- `src/rebot_bt_console/test/planning_refresh_smoke.py`, `test/planning_context_test.cpp`: 모델/계획 제한 변경, 필수 모델 누락, 새 플래너의 피드백 수신 확인. Python 통합 검사는 `console/runtime/tests/`에도 포함한다.

실제 소스는 `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit`, 배포 복사본은 `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-b601-rs-setup/vr-moveit`이다. 런타임 C++ 실행 파일은 이미지에 들어가므로 소스 복사만으로 반영되지 않는다. `rebot-tasks:jazzy` 이미지를 다시 빌드하고, 실행 중인 작업이 없을 때 `rebot-tasks stop` 후 `rebot-tasks start --mode planning`으로 콘솔 컨테이너를 교체한다. 이 수정이 설치된 뒤에는 MoveIt 재시작마다 콘솔을 수동으로 재시작할 필요가 없다.

### 확인 범위

모터와 연결되지 않은 ROS domain 178에서 실제 MTC 계획과 모의 실행 액션을 사용했다. 기존 실행 파일에서 모델 변경·가속도 제한 변경·필수 모델 누락 검사가 실패하는 것을 먼저 확인했고, 수정본에서는 모두 통과했다. 새 플래너의 피드백 콜백과 교체 후 정리를 포함한 C++ 검사 7개, 설정 동기화 통합 검사 3개, 기존 저장 자세 이동·집게 유지·녹화 재생 통합 검사 2개가 최종 수정본에서 통과했다. 실물 로봇을 움직여서 검증한 결과는 아니며, 이번 수정이 다른 모터 오류나 모든 계획 실패를 해결한다는 뜻은 아니다.

## 집은 시편을 들고 복귀하기

작업 라이브러리의 **시편을 쥔 왼팔 복귀**는 집기 후 왼팔이 교시 경유점 `specimen_clearance`를 거쳐 `HOME`으로 이동하는 작업이다. 두 자세를 현재 로봇의 warehouse에 왼팔 관절값과 함께 교시한다. 작업의 **저장 자세**에서 현장에 맞는 경유점과 도착점을 선택할 수도 있다. 양쪽 이동 모두 **그리퍼 상태 유지**를 사용한다.

각 이동은 계획에 사용하는 최신 MoveIt 장면에서 선택한 팔의 TCP에 `grasp_search_specimen`이 장착되어 있는지 확인한다. 집기 쪽에서 이미 게시한 장착 결과를 사용한다. 장착 정보는 실제 시편이 미끄러지지 않았다는 센서 측정과는 구분된다. 장착 누락, 다른 TCP 또는 추가 적재물이 있으면 해당 노드에서 실패한다. 기본 동작 모의 모드에는 관측 장면이 없어 이 조건을 검증할 수 없다는 오류를 반환한다.

빈 라이브러리에는 예제가 포함된다. 기존 라이브러리에는 작업공간 루트에서 다음 명령으로 추가할 수 있다.

```bash
rebot-tasks task save console/examples/held-specimen-return.json
```

실행 기록에서 실패한 노드 ID와 원인을 함께 확인한다. 취소 요청 후에는 활성 MTC 작업의 종료 응답을 기다린다. 실행 결과가 불명확한 경우 기존 `UNKNOWN` 처리를 따른다. 이 작업은 그리퍼를 열거나 UTM 시험을 시작하지 않는다.

모터 없이 같은 콘솔 API와 BT·MTC 경로를 검증하는 명령이다. 합성 로봇 모델, 임시 자세 DB, 모의 네이티브 실행기를 사용한다.

```bash
docker run --rm --network none --entrypoint bash -e ROS_DOMAIN_ID=178 \
  -e BT_CONSOLE_BINARY=/opt/rebot-bt/install/rebot_bt_console/lib/rebot_bt_console/bt_console \
  -e BT_WAREHOUSE_FIXTURE=/opt/rebot-bt/build/rebot_bt_console/warehouse_fixture \
  rebot-tasks:jazzy -c 'source /opt/rebot-bt/install/setup.bash && export PYTHONPATH=/opt/rebot-tasks/console:$PYTHONPATH && python3 /opt/rebot-tasks/console/runtime/tests/held_transport_smoke.py'
```

## 전체 작업 완료 후 시편 정리

테이블·프린터의 실제 이송을 포함한 작업은 공통 BT 루트가 성공한 뒤 `/grasp_search/complete_specimen`을 호출한다. 개별 파지·저울 계량·구간 이송이 끝난 시점에는 정리하지 않는다. 놓기와 후퇴까지 완료된 시편의 `grasp_search_specimen` 충돌 객체, D405 작업 점군, 후보와 파지 캐시를 정리한다. 실패·취소·계획 전용 작업은 자동 정리하지 않으며, 손에 부착된 시편을 쥔 채 끝나는 작업도 부착 모델을 유지한다. 정리 실패는 완료 메시지의 `Specimen cleanup pending`으로 알리며 완료된 로봇 경로를 재실행하지 않는다.

중단된 시편은 RViz의 시편 상자 또는 탐색 영역을 우클릭하여 **Clear task specimen (no robot motion)** 으로 지울 수 있다. 기존 `/grasp_search/reset_specimen`을 사용하며 모터·그리퍼 명령은 보내지 않는다. 실물 시편을 회수한 뒤 남은 가상 부착 상태를 지우는 데 사용한다.

D555의 실시간 추적 점군·카메라 연결·탐색 영역은 정리 대상이 아니다. 작업 모델이 사라진 뒤에도 보이는 시편은 D555가 계속 갱신한다. 등록 STL 라이브러리 파일 역시 유지한다.


## 독립 MTC와 실행 대상 (2026-12-03)

MTC의 관리 화면은 `http://127.0.0.1:8787/` 하나다. Virtual Lab에는 작업 편집기를 넣지 않는다. 향후 매니퓰레이션 에이전트가 이 작업 API를 호출한다. 기존 작업 원본과 리비전을 유지하고, 실행 대상만 `physical` / `isaac`으로 구분한다.

- UI 또는 상위 에이전트가 `/api/status`, `/api/tasks`, `/api/runs`에 `X-AX4LAB-Target: physical` 또는 `isaac`을 명시한다.
- 변경 요청은 기존 `/api/session`의 `X-Rebot-Token`도 필요하다. 대상 변경으로 작업을 저장하거나 실행하지 않는다.
- 내부 라우터 8790과 Isaac 서버 8789를 브라우저로 열면 독립 MTC로 이동한다. 8789의 작업 파일은 실행 스냅샷이며 편집 원본이 아니다.
- 기존 물리 장비 API/CLI는 대상 헤더를 생략하면 기존 물리 서버를 그대로 사용한다. Isaac 연결 실패 시 실제 로봇으로 전환하지 않는다.
