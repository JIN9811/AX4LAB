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
  - runtime/graphs/modules
  - runtime/orchestrator/langgraph_runtime.py
  - runtime/agents/base_agent.py
  - runtime/agents/design/decision.py
  - runtime/agents/core/knowledge/context.py
  - runtime/mcp_tools/tool_registry.py
  - runtime/backends/llm_backend.py
  - runtime/backends/endpoint_routes.py
  - runtime/backends/llm_lease.py
  - runtime/app/llm_connections.py
  - runtime/app/main.py
last_verified: 2026-12-07
verified_against: 18ec530
related_docs:
  - docs/concepts/agent_harness.en.md
  - docs/tutorials/user_manual.ko.md
  - system/runtime/three_level_control_model.md
  - system/runtime/api_keys.md
  - system/specs/2026-12-07-module-local-agent-harness.md
supersedes: []
-->

# AX4LAB의 에이전트 하네스

[English](agent_harness.en.md)

## 요약과 범위

에이전트 하네스란 모델의 응답을 실제 작업에 활용할 수 있도록 모델을 둘러싼
소프트웨어를 말합니다. 현재 AX4LAB에서는 실험 런타임, 에이전트 모듈, 공용
서비스가 이 역할을 나누어 맡습니다. 이 문서는 현재의 책임 분담을 설명하며,
통합 하네스가 이미 배포되었다는 뜻은 아닙니다.

| 용어 | 역할 |
|---|---|
| **모델** | 입력을 받아 추론 응답을 생성합니다. 응답 자체는 검증된 판단이나 권한, 관측 결과가 아닙니다. |
| **에이전트** | Design이나 Vision처럼 실험에서 맡은 역할을 수행합니다. 태스크를 받아 필요하면 모델을 호출하고, 역할 규약에 맞는 결과를 반환합니다. |
| **하네스** | 태스크에 필요한 맥락을 구성하고 모델을 호출한 뒤 응답을 검사합니다. 허용된 동작을 요청하거나 근거를 반환하며, 여러 구성 요소가 이 책임을 나눠 맡을 수 있습니다. |

## 현재 런타임의 책임 분담

[Orchestration Plan](../../system/runtime/langgraph_runtime.md)은 실험 단계의
순서, 전환, 인계를 정합니다. 호출된 단계 안에서 판단과 검증을 담당하는 것은
각 에이전트의 코드입니다. 모듈 내부의 판단이 그래프를 바꾸거나 다른 단계 또는
장비에 대한 권한을 부여하지는 않습니다.

| 책임 | 현재 AX4LAB의 경계 |
|---|---|
| 태스크와 판단 | 그래프가 해당 에이전트를 호출하면 담당 코드가 입력을 구성하고, 필요한 경우 모델을 호출한 뒤 판단을 검증하고 결과를 반환합니다. 예를 들어 [Design](../../runtime/agents/design/decision.py)은 모델 응답 텍스트의 JSON 요청을 파싱하고 검증합니다. |
| 모듈 도구와 실제 동작 | 모듈 설정과 담당 코드가 가능한 동작을 제한하고, [ToolRegistry](../../runtime/mcp_tools/tool_registry.py)가 등록된 도구에 요청을 전달합니다. 실제 장비 동작은 기존 [Device Bridge](../../system/device_bridges/README.md)와 그 실행 조건을 따릅니다. |
| 맥락과 근거 | 현재 런의 입력과 담당 역할 범위에 맞는 [Knowledge 참조](../../system/knowledge/runtime_reference_safety.md)를 판단에 사용할 수 있습니다. 검색한 문서 구절은 현재 런의 관측 근거가 아니며, 수용 기준을 바꿀 권한도 없습니다. |
| 모델 호출 | 공용 [백엔드 어댑터](../../runtime/backends/llm_backend.py)는 `text`, `model`, 제공자 원본 데이터인 `raw`를 담은 `LLMResponse`를 반환합니다. 제공자별 네이티브 `tool_calls`를 공통 필드로 제공하지 않으며, 역할별 JSON 판단과 등록 도구 호출은 별개입니다. |

공용 [LLM 호출 조정기](../../system/runtime/llm_concurrency.md)가 동시에 허용하는
것은 추론 호출 최대 두 건입니다. 에이전트 태스크 두 개가 통째로 병렬 실행되거나,
실험 단계 두 개가 동시에 진행되거나, 장비 동작 두 건이 동시에 실행된다는 뜻은 아닙니다.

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

## 현재 한계와 다음 읽을거리

위 구성 요소가 일부 서비스를 공유하지만 판단과 검증 경로는 여전히 역할별로
구현되어 있습니다. 별도의 [모듈 내부 하네스 설계](../../system/specs/2026-12-07-module-local-agent-harness.md)는
이 경계를 일관되게 정리하기 위한 제안입니다. 공통 태스크 API, 도구 호출 규약,
스케줄러가 구현되었다는 근거는 아닙니다. 현재 책임 범위는
[3계층 제어 모델](../../system/runtime/three_level_control_model.md)과
[모듈화 문서](../../system/modularity.md)에서 확인할 수 있습니다.

## 검증 범위

2026-12-07에 AX4LAB `18ec530`의 소스를 점검했습니다. 이 규약을 확인하는 데
서비스 재시작, 모델 엔드포인트 호출, 실험 시작, 장비 구동은 필요하지 않았습니다.
이 문서는 실제 엔드포인트 연결이나 장비의 가동 준비 상태를 입증하지 않습니다.
