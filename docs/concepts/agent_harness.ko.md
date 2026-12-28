<!-- atr-doc
doc_type: reference
subtype: system
status: active
authority: descriptive
audience: [researcher, reviewer, operator, developer]
scope: [agent_execution, model_connections]
summary: 에이전트 하네스의 개념과 현재 AX4LAB 런타임에서 그 책임을 맡는 구성 요소를 설명합니다.
source_of_truth:
  - runtime/graphs/configs/atr_closed_loop.yaml
  - runtime/graphs/modules/design/module.yaml
  - runtime/orchestrator/langgraph_runtime.py
  - runtime/app/routes/run_control.py
  - runtime/app/control/contracts.py
  - runtime/agents/design/decision.py
  - runtime/agents/design/execution.py
  - runtime/agents/harness/integration.py
  - runtime/agents/harness/owner_decision.py
  - runtime/agents/harness/owner_lifecycle.py
  - runtime/agents/harness/projection.py
  - runtime/deploy/nemoclaw-vllm.yaml
  - runtime/agents/harness/tasks.py
  - runtime/agents/core/knowledge/context.py
  - runtime/mcp_tools/tool_registry.py
  - runtime/app/bootstrap.py
  - runtime/backends/llm_backend.py
  - runtime/backends/endpoint_routes.py
  - runtime/backends/llm_lease.py
  - runtime/app/llm_connections.py
  - runtime/app/main.py
  - runtime/web/static/module_execution_editor.js
  - runtime/app/tool_evidence.py
  - runtime/web/static/tool_evidence.js
  - runtime/app/virtual_lab_progress.py
last_verified: 2026-12-22
verified_against: d6df050
related_docs:
  - docs/gui/gui.md
  - docs/gui/artifact_preservation.md
  - docs/concepts/agent_harness.en.md
  - system/runtime/agent_harness.md
  - docs/tutorials/user_manual.ko.md
  - system/modularity.md
  - system/runtime/evidence/agent_harness_validation.md
  - system/runtime/evidence/owner_task_lifecycle_validation.md
  - system/runtime/evidence/native_design_tools_validation.md
  - system/runtime/llm_concurrency.md
  - system/runtime/runtime_ide.md
  - system/runtime/three_level_control_model.md
  - system/runtime/api_keys.md
  - system/specs/2026-12-07-module-local-agent-harness.md
supersedes: []
-->

# AX4LAB의 에이전트 하네스

[English](agent_harness.en.md) · [Jupyter 하네스 실습](../tutorials/harness_workshop.ko.md)

## 요약

에이전트 하네스란 모델의 응답을 실제 작업에 활용할 수 있도록 모델을 둘러싼
소프트웨어를 말합니다. 현재 AX4LAB에서는 실험 런타임, 에이전트 모듈, 공용
서비스가 이 역할을 나누어 맡습니다.

| 용어 | 역할 |
|---|---|
| **모델** | 입력을 받아 추론 응답을 생성합니다. 응답 자체는 검증된 판단이나 권한, 관측 결과가 아닙니다. |
| **에이전트** | Design이나 Vision처럼 실험에서 맡은 역할을 수행합니다. 태스크를 받아 필요하면 모델을 호출하고, 역할 규약에 맞는 결과를 반환합니다. |
| **하네스** | 태스크에 필요한 맥락을 구성하고 모델을 호출한 뒤 응답을 검사합니다. 허용된 동작을 요청하거나 근거를 반환하며, 여러 구성 요소가 이 책임을 나눠 맡을 수 있습니다. |

## 범위

이 문서는 공용 런타임과 역할별 네이티브 판단 경로를 설명합니다. 설치된 모듈은
설정에서 프로토콜을 명시적으로 선택합니다. 활성화 선언이 없는 기존 설정은
텍스트 JSON 방식을 유지합니다. 네이티브 호출은 실험 순서나 장비 권한을 바꾸지 않습니다.

## 구현 근거

- [폐루프 그래프](../../runtime/graphs/configs/atr_closed_loop.yaml),
  [Design 모듈 선언](../../runtime/graphs/modules/design/module.yaml),
  [LangGraph 런타임](../../runtime/orchestrator/langgraph_runtime.py)은 실행 순서와
  에이전트 결과가 인계되는 조건을 정의합니다.
- [Design 실행 코드](../../runtime/agents/design/execution.py),
  [하네스 연동 코드](../../runtime/agents/harness/integration.py),
  [태스크 조정기](../../runtime/agents/harness/tasks.py)는 태스크 범위, 엔드포인트
  고정, 태스크 상태 기록을 정의합니다.
- [런타임 초기화](../../runtime/app/bootstrap.py),
  [LLM 호출 조정기](../../runtime/backends/llm_lease.py),
  [엔드포인트 라우팅](../../runtime/backends/endpoint_routes.py)은 공용 실행 한도와
  모델 요청 경로를 정합니다. [API 등록](../../runtime/app/main.py), [실행 제어](../../runtime/app/routes/run_control.py)와
  [IDE 이벤트 필터](../../runtime/web/static/module_execution_editor.js)에서
  각 인터페이스가 어떤 기록을 보여주는지 확인할 수 있습니다.

## 현재 런타임의 책임과 동작

[Orchestration Plan](../../system/runtime/langgraph_runtime.md)은 실험 단계의
순서, 전환, 인계를 정합니다. 호출된 단계 안에서 판단과 검증을 담당하는 것은
각 에이전트의 코드입니다. 모듈 내부의 판단이 그래프를 바꾸거나 다른 단계 또는
장비에 대한 권한을 부여하지는 않습니다.

설치된 그래프의 열 가지 담당 모듈(Orchestrator, Design, Specimen, Vision,
Manipulation, Equipment, Analysis, Knowledge, BO, Guardian)은 추론 호출 여부와
관계없이 연결된 그래프 호출 하나를 태스크 하나로 기록합니다. 독립 채팅·자료 정리,
운영자 승인, 인라인 안전 검사는 이 그래프 태스크에 포함되지 않습니다.

| 책임 | 현재 AX4LAB의 경계 |
|---|---|
| 태스크와 판단 | 그래프가 해당 에이전트를 호출하면 담당 코드가 입력을 구성하고, 필요한 경우 모델을 호출한 뒤 판단을 검증하고 결과를 반환합니다. [Design](../../runtime/agents/design/decision.py)은 텍스트 JSON 요청과 명시적으로 활성화한 네이티브 도구 호출에 같은 담당 모듈의 검증을 적용합니다. |
| 모듈 도구와 실제 동작 | 모듈 설정과 담당 코드가 가능한 동작을 제한하고, [ToolRegistry](../../runtime/mcp_tools/tool_registry.py)가 등록된 도구에 요청을 전달합니다. 실제 장비 동작은 기존 [Device Bridge](../../system/device_bridges/README.md)와 그 실행 조건을 따릅니다. |
| 맥락과 근거 | 현재 런의 입력과 담당 역할 범위에 맞는 [Knowledge 참조](../../system/knowledge/runtime_reference_safety.md)를 판단에 사용할 수 있습니다. 검색한 문서 구절은 현재 런의 관측 근거가 아니며, 수용 기준을 바꿀 권한도 없습니다. |
| 모델 호출 | 공용 [백엔드 어댑터](../../runtime/backends/llm_backend.py)는 `text`, `model`, 제공자 원본 데이터인 `raw`, 공통 형식의 `tool_calls`를 반환합니다. 네이티브 요청은 도구 스키마와 호출·결과 이력을 기존 API 또는 vLLM 경로로 전달합니다. 호출 제안은 담당 모듈의 검증을 거치며 장비에 바로 전달되지 않습니다. |

두 가지 제한은 별개입니다. 공용 태스크 조정기는 모듈 전체에서 실행 가능한
태스크 두 개를, [LLM 호출 조정기](../../system/runtime/llm_concurrency.md)는
동시 추론 두 건을 허용합니다. 독립적으로 제출한 Design 세션 두 개는 겹쳐
실행될 수 있고 세 번째는 대기합니다. Design 호출 하나가 모델 워커를 더
만들거나 두 번째 실험 단계를 진행시키지는 않습니다.

## 현재 데이터 흐름

Design은 그대로 `prepare → decide → finalize / owner_review` 순서로 실행됩니다.
판단 하네스를 켜면 기존 판단이 원본과 분리한 입력 스냅샷을 받아 Design 호출의 하위 태스크에서
수행됩니다. 실제 실험 상태에 결과를 반영할 때까지 현재 Design 입력이 바뀌지
않았는지 확인하므로, 이전 입력으로 만든 결과는 인계되지 않습니다.

`module.harness.tool_protocol: native`를 선택하면 후보 조회와 이력 조회를 한
모델 응답에서 요청할 수 있습니다. 각 결과는 호출 ID와 연결해 돌려주고, 후보
수용이나 담당 모듈로의 반환은 별도의 단일 제안으로 처리합니다. 독립적인 조회의
모델 왕복 횟수를 줄일 수 있지만, 선후관계가 있는 단계를 병렬화하거나 추론 속도를
보장하지는 않습니다. 설정 스키마의 기본값은 `json`이며, 설치된 네이티브 모듈은
이를 명시적으로 선택합니다.

태스크 상태 기록은 런 이벤트 버스로 전달됩니다. 실행이 접수된 태스크의 저널
참조는 Design 보고서에 남습니다. Runtime IDE의 노드별 목록에는 그래프 추적
기록만 표시되고 태스크 기록은 표시되지 않습니다. 태스크 완료는 판단 결과를
반환했다는 뜻이지, 후보를 선택했다는 뜻은 아닙니다.

### 나머지 역할의 판단

Orchestrator, Specimen, Vision, Manipulation, Equipment, Analysis, Knowledge,
BO의 실제 동작 선택은 공용 판단 어댑터를 사용합니다. 현재 역할이 허용한 도구만
모델에 전달하고, 정상 네이티브 응답을 기존 판단 형식으로 바꿉니다. 근거 검증과
실행은 기존 담당 코드가 수행하며, 어댑터가 장비를 직접 움직이지 않습니다.

예를 들어 ORC는 [검토한 워크셀](workcell.md)에서 첫 픽업 위치와 프린터 수를
제안합니다. Manipulation은 저장된 RS 설정과 작업을 요청하고, Equipment는
등록된 시험 프로그램을 고릅니다. 각 에이전트는 제안이 현재 설정과 일치하는지
확인합니다. 모델의 답만으로 프린터를 예약하거나 실험을 승인하거나 작업을
성공으로 기록하지 않습니다.

이 경로들은 동시 추론 두 건, 엔드포인트 고정, 요청별 컨텍스트 검사를 공유합니다.
그래프 호출에서는 담당 모듈의 태스크 안에서 수행되며, 추론할 때마다 하위 태스크를 만들지는 않습니다.
기존 조회 루프와 단일 승인 단계의 구분도 유지합니다. Guardian의 설명문과
고정 스키마 집필 요청은 가짜 도구로 바꾸지 않고 원래 형식을 사용합니다.

### 모델 응답과 실제 도구 요청 읽기

**Live → Backend**에서 ORC를 선택하면 실행 전체, 개별 에이전트를 선택하면 해당 에이전트 기록을 봅니다. **Virtual Lab → Progress**에서는 선택한 회차가 기준입니다. 숫자를 대조하기 전에 **도구 기록** 앞에 표시된 범위를 확인하세요.

| 화면 항목 | 기록 기준 | 해석 |
|---|---|---|
| Native 응답 | `native_model_response` 또는 이전 형식의 함수·제공자 기록 | 한 응답에서 여러 조회를 요청해도 해당 응답은 한 번 셉니다. 이전 기록에는 함수명이 있거나 종료 사유 `tool_calls`만 남아 있을 수 있습니다. |
| 도구 실행 요청 | `tool_started` | 코드가 정해진 순서대로 실행한 요청도 포함합니다. 실제 처리 중에 거부되거나 실패할 수 있습니다. |
| 그중 상태 조회 | 이름이 `.status`로 끝나는 도구 요청 | 전체 요청에 이미 포함됩니다. 프린터 작업 하나를 여러 차례 조회할 수 있습니다. |

같은 실행에서 응답 단위 기록이 있으면 이전 형식의 기록을 다시 더하지 않습니다. **미확인**은 현재 기록으로 모델의 직접 호출을 입증하기 어렵다는 뜻입니다. 일부 기록을 읽지 못했다는 경고가 있으면 집계에 누락이 생길 수 있습니다. [집계 API](../../runtime/app/tool_evidence.py)인 `GET /api/runs/{run_id}/tool-evidence`는 원본 인수를 노출하지 않으며 장비 작동 여부를 판정하지 않습니다.

[450번 경로](../gui/gui.md#physical-and-virtual-evidence)에서 Design은 `inspect_candidate`와 `accept_candidate`를 요청했습니다. Equipment는 절차 선택과 종료 검토에서 네이티브 응답 종료 사유를 남겼습니다. 런타임 도구 요청은 15건이었고 **실제 압축은 한 번**이었습니다. [측정 결과 확인](../tutorials/user_manual.ko.md#measurement-audit)에서 실행 기록, 시험 번호, 원본 CSV를 연결해 확인하세요.

## 모델 엔드포인트와 태스크 API

AX4LAB은 등록된 로컬 또는 외부 엔드포인트로 추론 요청을 전달합니다.
오케스트레이터와 워커 역할은 엔드포인트 ID를 선택하며 대체 경로(fallback)를
설정할 수 있습니다. 내부에서는 `endpoint:<id>`를 사용하고, 백엔드가 HTTP 요청을
보낼 때 서버에 전달할 모델 ID를 확인합니다.

| 식별자 | 무엇을 가리키는가 |
|---|---|
| **엔드포인트 ID** | AX4LAB의 고유한 연결 등록입니다. 같은 모델을 제공하는 두 엔드포인트도 URL과 인증 정보를 별도로 가질 수 있습니다. |
| **Served model ID** | 추론 서버가 요청에서 받는 모델 이름입니다. 연결 등록이나 관리 대상 서버의 식별자가 아닙니다. |
| **관리 ID** | 선택적으로 설정하는 서버 관리 대상입니다. 이 대상이 없는 외부 엔드포인트는 등록할 수 있지만 AX4LAB이 해당 서버를 시작하거나 중지하지는 않습니다. |

모델 엔드포인트는 추론 요청을 받습니다. 반면 `POST /api/run/start` 같은
AX4LAB 태스크·런 API는 자체 컨트롤러와 런 규약에 따라 수행할 작업을 접수합니다.
`/api/runtime/llm-connections`는 연결 설정을 관리하며 실험 태스크를 접수하지
않습니다. 설정 방법은 [사용자 매뉴얼](../tutorials/user_manual.ko.md#모델을-사용하는-기능-실행-전)을,
등록·라우팅·인증 정보의 경계는 [엔드포인트 상세 문서](../../system/runtime/api_keys.md#connection-editor-and-endpoint-binding)를
참고하세요.

## 호환성과 실행 경계

새 에이전트의 입력과 결과 검사는 설치된 모듈에서 정의합니다. 실험 계획은
허용된 도구를 더 좁힐 수 있지만, 새 도구를 설치하거나 기존 단계의 검사를
생략할 수 없습니다. 대기 중 시편이나 결정에 필요한 입력이 바뀌면 이전
제안을 실행하지 않습니다.

장비가 응답하지 않아도 동작은 이미 시작됐을 수 있습니다. 이때는 같은
승인을 다시 보내지 말고 [워크셀 점유 상태](workcell.md)를 먼저 확인하세요.
서버를 재시작해도 장비 점유는 해제되지 않습니다.

판단 하네스를 끄면 기존 담당 모듈의 판단과 라우팅 정책이 유지됩니다. 켜면 설정상 가장
먼저 시도할 등록된 vLLM 또는 OpenAI 엔드포인트를 고정하며, 다른
엔드포인트로 우회하지 않습니다.
[`module.harness` 설정과 저널 조회](../../system/runtime/agent_harness.md)에서
YAML 예시와 연결 검증 방식을 확인할 수 있습니다.

## 현재 한계와 미지원 기능

판단과 검증은 역할별이며, 태스크 제어 API와 모델 기반 자동 요약은 제공하지 않습니다.
새로고침 후 기존 `GET /api/runs/{run_id}`의 `task_snapshots`로 상태를 읽을 수 있습니다.
재시작 뒤 끝나지 않은 저널 기록은 중단으로 표시되며 재개되지 않습니다.
태스크 취소는 장비 정지 확인이 아닙니다. 네이티브 호출은 명시된 역할별
선택에 적용되며, 임의의 ToolRegistry 동작이나 모든 설명·집필 요청에 적용되지는
않습니다. 선택한 엔드포인트가 네이티브 도구 호출을 지원해야 합니다.

Equipment는 현재 시험 조건과 시편·배치·정지 증거를 받습니다. 종료 검토에는
실행 결과와 CSV 검사, 화면이 추가됩니다. 같은 실행에서 변하지 않은 제작
이력은 참조할 수 있습니다. 원본 감사 기록은 남으며, 필요한 증거가 입력
한도를 넘으면 전송하지 않고 검토를 요청합니다.

## 모델 메모리

동시 호출 두 건은 모델 가중치 한 벌을 공유합니다. 각 요청의 토큰 캐시는 따로
필요하지만 모델이 두 개 뜨는 것은 아닙니다. 로컬 배포 설정은 요청당 32K
컨텍스트를 유지하면서 KV 캐시 예약량을 8GiB로 지정합니다. GUI 품질 단계가
아닌 배포 설정이며, 다른 모델이나 장비에서는 별도 용량 검증이 필요합니다.
[검증 기록](../../system/runtime/evidence/all_agent_native_kv_validation.md)에서
예약량·실사용량·통합 시스템 메모리를 구분해 확인할 수 있습니다.

## 검증 범위

[격리 검증 기록](../../system/runtime/evidence/owner_task_lifecycle_validation.md)은
`81c4755`의 그래프 및 API 계약을 다룹니다. 운영 환경에서의 실행 증명은 아닙니다.
[역할별 네이티브·캐시 검증 기록](../../system/runtime/evidence/all_agent_native_kv_validation.md)에
검증 범위, 측정 결과와 운영 반영 상태를 구분해 기록합니다.

[기존 하네스 검증 기록](../../system/runtime/evidence/agent_harness_validation.md)은
`fd4619f`에서 외부 서비스와 분리해 수행한 Design 그래프·엔드포인트 테스트의
조건과 재현 명령을 담고 있습니다.
이 테스트는 운영 반영, 실모델 접근, 실제 실험 실행이나 장비 구동의 근거가 아닙니다.

[네이티브 도구 검증 기록](../../system/runtime/evidence/native_design_tools_validation.md)은
`6766812`의 네이티브 구현과 실제 Gemma4 비교 시험, `2fc94c8`의 응답 검증 수정과
기본 프롬프트 재시험을 구분합니다. 합성 입력에서 두 프로토콜 모두 같은
후보를 수용했고, 네이티브 방식은 독립 조회 두 개를 한 응답으로 처리했습니다.
소규모 읽기 전용 시험이며 운영 실험이나 일반적인 성능 벤치마크는 아닙니다.

## 관련 문서

- [에이전트 판단 런타임](../../system/runtime/agent_harness.md) — 설정, 역할별 검증, Design 태스크 기록.
- [Runtime IDE](../../system/runtime/runtime_ide.md) — 그래프 추적과 운영자에게 보이는 기록.
- [3계층 제어 모델](../../system/runtime/three_level_control_model.md), [모듈화 문서](../../system/modularity.md) — 구성 요소별 책임의 경계.
- [모듈 내부 하네스 설계](../../system/specs/2026-12-07-module-local-agent-harness.md) — 설계 결정과 후속 단계이며 현재 구현의 검증 근거는 아닙니다.
