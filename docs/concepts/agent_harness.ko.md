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
  - runtime/agents/harness
  - runtime/agents/design/execution.py
  - runtime/agents/core/knowledge/context.py
  - runtime/mcp_tools/tool_registry.py
  - runtime/backends/llm_backend.py
  - runtime/backends/endpoint_routes.py
  - runtime/backends/llm_lease.py
  - runtime/app/llm_connections.py
  - runtime/app/main.py
last_verified: 2026-12-07
verified_against: a046b53
related_docs:
  - docs/concepts/agent_harness.en.md
  - system/runtime/agent_harness.md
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
서비스가 이 역할을 나누어 맡습니다. 이번 소스에는 기존 Design 판단을 감싸는
선택형 하네스가 있습니다. 설치된 모듈에서 자동으로 켜지거나 운영 서버에
반영되었다는 뜻은 아닙니다.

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

두 가지 제한은 별개입니다. 공용 태스크 조정기는 모듈 전체에서 실행 가능한
태스크 두 개를, [LLM 호출 조정기](../../system/runtime/llm_concurrency.md)는
동시 추론 두 건을 허용합니다. 독립적으로 제출한 Design 세션 두 개는 겹쳐
실행될 수 있고 세 번째는 대기합니다. 일반 Design 호출 하나가 모델을 하나 더
띄우거나 실험 단계 두 개를 동시에 실행하지는 않습니다. 기존 그래프의
`prepare → decide → finalize / owner_review` 순서도 그대로입니다.

정확한 `module.harness` YAML, 지원하는 엔드포인트와 Python 조회 예시는
[Design 판단 태스크 레퍼런스](../../system/runtime/agent_harness.md)에 있습니다.
활성화한 판단의 보고서에서 태스크 저널을 찾을 수 있습니다. 태스크 완료는 판단
결과를 반환했다는 뜻이며, 시편 후보가 승인됐다는 뜻은 아닙니다.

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
후속 단계도 포함합니다. 이번 스케줄러는 외부 태스크 HTTP/SSE API, 모델
제공자의 네이티브 도구 호출이나 모델 기반 자동 요약을 추가하지 않습니다. 현재 책임 범위는
[3계층 제어 모델](../../system/runtime/three_level_control_model.md)과
[모듈화 문서](../../system/modularity.md)에서 확인할 수 있습니다.

## 검증 범위

2026-12-07에 AX4LAB `a046b53`의 실제 Design 그래프 경로를 네트워크와 장비가
격리된 환경에서 가짜 모델 응답으로 검증했습니다. 서비스 재시작, 실모델 호출,
운영 실험 시작이나 장비 구동은 하지 않았습니다.
