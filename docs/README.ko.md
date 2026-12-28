<!-- atr-doc
doc_type: index
subtype: index
status: active
authority: navigation
audience:
  - researcher
  - reviewer
  - artifact_evaluator
  - operator
  - developer
scope:
  - repository
  - research_project
  - korean_companion
summary: AX4LAB의 시스템 기여와 이를 지원하는 플랫폼을 소개하는 한국어 메인 문서.
related_docs:
  - docs/tutorials/harness_workshop.ko.md
  - README.md
  - docs/README.md
  - docs/concepts/agent_harness.ko.md
  - system/standards/documentation_standard.md
  - system/runtime/current_code_snapshot.md
  - system/runtime/agent_harness.md
  - system/runtime/three_level_control_model.md
  - system/modularity.md
  - docs/project/CONTRIBUTING.md
  - .github/SECURITY.md
supersedes: []
-->

![AX4LAB — 자율 연구 플랫폼](assets/branding/ax4lab-banner.png)

<div align="center">

# AX4LAB

<sub>자율 연구 플랫폼</sub>

<p>
  <a href="../README.md"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat&amp;logo=python&amp;logoColor=white" alt="Python 3.11 이상"></a>
  <a href="../system/agents/agent_api_connection_matrix.md"><img src="https://img.shields.io/badge/FastAPI-10324D?style=flat&amp;logo=fastapi&amp;logoColor=white" alt="FastAPI"></a>
  <a href="../system/runtime/langgraph_runtime.md"><img src="https://img.shields.io/badge/LangGraph-10324D?style=flat&amp;logo=langgraph&amp;logoColor=white" alt="LangGraph"></a>
  <a href="../system/device_bridges/lerobot_bridge.md"><img src="https://img.shields.io/badge/LeRobot-10324D?style=flat&amp;logo=huggingface&amp;logoColor=white" alt="LeRobot"></a>
  <a href="../README.md"><img src="https://img.shields.io/badge/vLLM-10324D?style=flat" alt="vLLM"></a>
</p>

<p align="center"><a href="../README.md">English</a></p>

### 간결한 하드웨어. 체계적인 AI. 자율 실험실.

<p>
  <strong>기존 실험실에 멀티에이전트 AI를 더합니다.</strong><br>
  연구 판단과 절차, 장비 실행을 연결합니다.<br>
  AI 기반 로봇부터 API 제어 장비, PC로 조작하는 계측기까지 함께 다룹니다.
</p>

<p>
  <strong>장비는 재사용하고, VLA로 연결하고, 소프트웨어로 조율합니다.</strong><br>
  전용 지그와 별도 이송 자동화에 대한 의존을 줄이면서<br>
  기존 장비와 작업 환경을 유지하도록 설계했습니다.
</p>

</div>

<p align="center">
  <img src="assets/branding/ax4lab-logo.png" alt="AX4LAB 로고" width="180">
</p>

<div align="center">

| 문서 | 주요 내용 |
|:---:|:---:|
| **학회 실습** | **Main → Run Control → Tutorials**에서 [Jupyter 실습 12편](tutorials/harness_workshop.ko.md)을 엽니다. 01~03은 에이전트 하네스(45분), 04~09는 Gyroid 실험과 MCP 검토(85분), 10~12는 가상 실험과 보고서 재현(40분)입니다. [English](tutorials/harness_workshop.en.md) |
| **[실습 키트 다운로드](../runtime/web/static/tutorials/AX4LAB-Harness.zip?raw=true)** | 압축을 풀고 Python 3.11~3.13에서 `python start.py`를 실행합니다. 첫 설치에는 인터넷 연결이나 패키지 캐시가 필요합니다. 설치 후 기본 실습은 오프라인에서 실행됩니다. |
| **[실험 결과 재현](tutorials/user_manual.ko.md#reproduce-a-run)** | **Live → Evidence → Research report**에서 실험 ZIP을 내려받아 12번 노트북에서 점수를 다시 계산합니다. |
| **캠페인 보충 실습** | [시편 선택](../runtime/web/static/tutorials/01_Gyroid_selection.ipynb) · [에이전트 호출 기록 분석](../runtime/web/static/tutorials/02_Harness_audit.ipynb) |
| **[채팅으로 실험 계획하기](tutorials/user_manual.ko.md#chat-campaign)** | 목표, 시편 수, LHS·BO 배분, 사용할 프린터와 압축시험 조건을 정합니다. |
| **[시편 한 개의 이동 경로](concepts/workcell.md)** | 제작, 이송, 계량, 압축, 회수, 시험대 비움 확인까지 기록을 따라갑니다. |
| **[제어 모델](../system/runtime/three_level_control_model.md)** | 추론·소프트웨어 처리·장비 실행의 역할과 경계. |
| **[시스템 아키텍처](../system/runtime/architecture.md)** | 오케스트레이션, 에이전트별 책임, 실행 인터페이스. |
| **[모듈화](../system/modularity.md)** | 코어·전문 owner, Package, Device Bridge, 설정 수명주기. |
| **[에이전트 상세 문서](../system/agents/README.md)** | 각 에이전트의 역할, LLM 판단, 도구, 검증 현황. |
| **[Device Bridges](../system/device_bridges/README.md)** | 로봇, 실험 장비, 해석 도구의 연동 규약. |
| **[Runtime IDE](../system/runtime/runtime_ide.md)** | 실행 계획 편집, 실행 제어, 런 상태 확인. |
| **[실증과 근거](#실증과-근거)** | 실제 시험, 가상 반복 검증, 기존 캠페인 기록을 구분합니다. |
| **[설치와 운영](../runtime/install/README.md)** | 설치, 설정, 운영 절차. |
| **[치트시트 (영문)](cheatsheet.md)** | 자주 쓰는 명령어, GUI 주소, 설정, 빠른 문제 확인. |
| **[전체 문서](README.md)** | 상세 문서, 가이드, 문서 작성 규칙. |

</div>

## 연구 질문에서 실험까지

**Run Control**에서 실험 패키지를 고르고 **Setup & requirements**를 확인한 뒤 **Plan in Chat / ORC**를 엽니다. “PLA Gyroid의 셀 크기가 50% 압축 구간의 에너지 흡수량에 어떤 영향을 줄까?”처럼 평가할 수 있는 질문으로 시작하세요.

1. **ORC에서 시편 계획을 잡습니다.** 크기, 설계 변수 범위, 재료, 목표와 평가 구간을 적습니다. “시편 총 8개 중 초기 LHS 4개, 나머지는 BO로 계획해 줘”처럼 숫자와 단위를 함께 적습니다. 초기 4개는 라틴 하이퍼큐브 샘플링(LHS)에, 나머지 4개는 베이지안 최적화(BO)에 배정됩니다. 서로 다른 형상을 순서대로 비교할 때는 각 시편의 조건과 순서를 적고 최적화를 제외합니다.
2. **입력과 경로를 검토합니다.** 프린터, 픽업 위치, 저울, 시험 조건과 회수 작업을 확인합니다. [Design Workspace](gui/design_workspace.md)의 저장 버전이나 새 설계 후보도 확인하세요. [Setups](tutorials/user_manual.ko.md#setup-versions)는 입력과 선택한 LangGraph 버전을 함께 보관합니다. 불러온 초안을 검토하고 [저장한 실험 버전과 Dry run 결과](tutorials/user_manual.ko.md#setup-versions)를 대조한 뒤 실행을 별도로 승인합니다.
3. **진행 상황을 확인합니다.** 정상 경로에서는 단계마다 채팅으로 지시할 필요가 없습니다. ORC에 상태를 묻거나 다음 검토에 전달할 메모를 남길 수 있습니다. [Live 카드](gui/gui.md#live-cards-and-tool-evidence)에서 실제 진행 단계와 미해결 경고를 확인합니다.
4. **결과 확인과 복구를 구분합니다.** [Virtual Lab](gui/gui.md#virtual-lab)에서는 시편별 이력과 곡선을 비교하고 [Replay](gui/run_replay.md)에서는 저장한 시점의 화면을 봅니다. [Saved runs](gui/run_resume.md#saved-runs)는 복구 가능한 실행 기록을 일시 정지 상태로 복원합니다.

첫 가상 실습에서는 **Test Mode Settings → Virtual Bridge** 네 항목이 모두 **Preflight only**인지 확인하세요. 설정 탭은 프로필을 편집하는 곳입니다. 실행할 경로는 첫 실습의 ORC 명령으로 지정합니다. 일부 테스트 설정은 실제 장비를 사용합니다. [첫 실행](tutorials/first_autonomous_run.ko.md) · [사용자 설명서](tutorials/user_manual.ko.md)

**화면으로 따라가기**

[ORC 테스트 모드](assets/readme/live-gui-orchestrator-test-mode.png) → [설계 보고서](assets/readme/live-gui-design-agent-report.png) → [설계 산출물](assets/readme/live-gui-design-artifacts.png) → [형상 미리보기](assets/readme/live-gui-design-preview-modal.png)

## Graphical Abstract

![멀티에이전트 AI 오케스트레이션과 Device Bridge를 통해 AI 기반 장비, API 제어 장비, PC 조작 장비를 연결하는 AX4LAB](assets/presentation/laboratory-transformation-sunburst.webp)

*멀티에이전트 오케스트레이션이 Device Bridge를 통해 기존 장비를 연결합니다.*

## 연구 배경

<sub>자율 실험실 도입을 어렵게 만드는 장벽.</sub>

자율 실험실을 구축하려면 AI 모델을 추가하는 것만으로는 부족합니다.
사람이 조작하도록 설계된 기존 장비를 연결해야 하고, 전용 자동화를 도입하려면
하드웨어와 소프트웨어, 엔지니어링 비용이 추가로 필요합니다.

- **도입 비용:** 정상적으로 쓰던 장비를 자동화 대응 장비로 교체하거나 전용 이송 시스템을 추가하면 초기 투자가 커집니다.
- **통합 난이도:** API 제어 장비, PC로 조작하는 계측기, 수작업 시편 이송처럼 서로 다른 인터페이스를 하나의 실험 과정으로 연결해야 합니다.
- **재구성 부담:** 특정 작업, 지그, 장비 조합에 맞춘 자동화는 실험이 달라질 때 상당한 재통합 작업이 필요할 수 있습니다.

이러한 장벽은 [자율 실험실의 접근성](https://www.nature.com/articles/s41467-025-59231-1)과
[모듈형 실험실 인터페이스](https://www.nist.gov/programs-projects/development-standards-support-modular-and-autonomous-laboratory-ecosystem)에 관한 연구로 이어지고 있습니다.
우리가 다루는 질문은 다음과 같습니다. **새 실험 워크플로우가 생길 때마다
자동화를 다시 구축하지 않고, 기존 실험실을 어떻게 자율화할 수 있을까요?**

![기존 실험실의 자율화를 가로막는 세 장벽: 도입 비용, 통합 난이도, 재구성 부담](assets/presentation/self-driving-lab-barriers.webp)

## 시스템 기여

AX4LAB은 **계층적 자동화, 멀티에이전트 조율, VLA 기반 매니퓰레이션**을
결합해 기존 실험실을 자율화합니다. AX4LAB 프레임워크는 기존 장비를
유지하면서, 통합 로직을 재사용 가능한 소프트웨어 인터페이스와
각 에이전트가 담당하는 절차에 배치합니다.

![병렬로 결합되는 세 가지 시스템 기여: 계층적 자동화, 멀티에이전트 조율, VLA 기반 매니퓰레이션](assets/presentation/ax4lab-transformation-approach.webp)

| 시스템 기여 | 장벽을 낮추는 방식 | 상세 문서 |
|---|---|---|
| 계층적 자동화와 Device Bridges | High-Level 판단, Middle-Level 절차, Low-Level 도구를 구분해 연구 로직을 API·PC·로봇 인터페이스와 분리하고 기존 장비를 연결합니다. | [장비 인터페이스](../system/device_bridges/README.md) |
| 멀티에이전트 조율 | 전문 에이전트가 작업 판단, 절차, 근거 전달 규약을 담당합니다. Orchestration Plan이 이 기능들을 조합하므로 변경 범위를 관련 에이전트와 인터페이스에 집중할 수 있습니다. | [에이전트별 책임](../system/agents/README.md) |
| VLA 기반 물리 작업 연결 | 학습된 정책으로 동작하는 로봇팔이 수작업 이송 단계를 연결해 작업별 전용 이송 지그의 대안을 제공합니다. LeRobot은 지원 로봇의 연동과 작업 조율을 분리합니다. | [Manipulation](../system/agents/manipulation_agent.md) |

핵심 기여는 이 요소들을 **재사용 가능한 연구 프레임워크로 통합한 것**입니다.
간결한 하드웨어, 고도화된 소프트웨어 조율, 명확한 에이전트 간 인계를 통해
실험 피드백을 연결합니다. 현재의 [실험 사이클](../system/runtime/closed_loop_and_pages_reference.md)은
이 아키텍처를 적용한 하나의 실행 구성입니다.

## 시스템 아키텍처

프레임워크는 에이전트 간 조율, 에이전트 내부의 책임, 실험 장비와의 연동을
구분합니다.

### 프레임워크

Orchestrator는 연구 의도를 에이전트 작업으로 구체화하고, 구성 가능한
Orchestration Plan을 통해 결과를 조율합니다. 전문 에이전트는 하나의 고정된
순서를 정의하는 대신, 계획에 필요한 기능을 제공합니다.

<p align="center">
  <img src="assets/presentation/framework-overview.webp" alt="연구 의도, 구성 가능한 Orchestration Plan, 전문 에이전트 간 작업과 결과 교환" width="100%">
</p>

- 작업 라우팅과 전문 에이전트 조율 — [시스템 아키텍처](../system/runtime/architecture.md).
- 실행 계획 설정과 모니터링 — [Runtime IDE](../system/runtime/runtime_ide.md).

### 에이전트

High-Level은 작업 판단을, Middle-Level은 절차 감독을, Low-Level 도구는
실행을 담당합니다. Guardian/Safety와 Knowledge/Evidence는 이 책임 전반에
걸쳐 작용하며, 별도의 순차 실행 단계가 아닙니다. LLM은 해당 에이전트에
허용된 도구와 근거를 바탕으로 판단합니다.

![High-Level 판단, Middle-Level 절차, Low-Level 도구와 공통으로 적용되는 Guardian/Safety 및 Knowledge/Evidence](assets/presentation/agent-architecture.webp)

- 제어 계층별 책임과 공유 근거 — [제어 모델](../system/runtime/three_level_control_model.md).
- 모델 응답과 작업 실행의 경계 — [에이전트 하네스](concepts/agent_harness.ko.md), [그래프 호출 태스크와 판단 런타임](../system/runtime/agent_harness.md).
- 시편 이송 경로와 장비 점유 확인 — [워크셀과 장비 인계(영문)](concepts/workcell.md).

### 장비 연동

에이전트의 절차는 도구와 Device Bridge를 통해 실험실의 기능을 사용합니다.
이 어댑터는 학습된 로봇 정책, 장비 API, PC로 조작하는 계측기를 수용하며,
장비별 실행을 연구 계획과 분리합니다.

![에이전트 도구와 Device Bridge를 통한 로봇 정책, API 제어 장비, PC 조작 계측기 연동](assets/presentation/integration-architecture.webp)

- 도구 호출, 데이터 규약, 외부 연결 — [API 및 연결 매트릭스](../system/agents/agent_api_connection_matrix.md).

## Orchestration Route

[![에이전트 실행 경로, 제어 게이트, Device Bridge와 근거 연결을 보여주는 메인 GUI 런타임 맵](assets/readme/orchestration-route.svg)](assets/readme/orchestration-route.svg "원본 크기의 SVG 열기")

메인 GUI의 런타임 맵으로, 설정된 에이전트 인계와 조건부 복귀 경로를
제어·Device Bridge·근거 연결과 함께 보여줍니다.

- 그래프 설정과 실행 상태 확인 — [런타임 맵과 IDE](../system/runtime/runtime_ide.md).

## 실증과 근거

[2026년 12월 22일 검증 범위](gui/gui.md#physical-and-virtual-evidence)를 세 가지로 나눠 봐야 합니다.

| 검증 | 확인한 결과 | 해석 범위 |
|---|---|---|
| 450번 프린터에 직접 배치한 시편 | 빈 베드를 내리고 사용자가 시편을 놓은 뒤 이송, CAS 계량, QM100T 압축, 회수·폐기, 시험대 비움 확인, 분석과 다음 설계 생성까지 자동 진행했습니다. | 배치 이후 실제 1회입니다. 425번 경로에는 중간 복구가 필요했습니다. 두 사례 모두 무인 출력 전 과정을 입증하지 않습니다. |
| 가상 반복 실험 | 20회 후 최종 보고 단계에 도달했습니다. 첫 시편은 시험 입력이었고, 이후 설계 엔진이 LHS 7개와 BoTorch 12개의 STL을 만들었습니다. | 장비 동작은 모의 환경에서 검증했습니다. |
| 서포트 없는 슬라이싱 | 여러 형상에 대해 슬라이서 파일을 만들고 검사했습니다. | 별도 실물 관찰은 첫 층까지였습니다. 무서포트 완제품 출력은 확인하지 않았습니다. |

9월의 [캠페인 아카이브 검증](../system/runtime/evidence/2026-09-28-campaign-archive-audit.md)에서는
**완료된 실험 관측 15개**의 Gyroid STL, 응력–변형률 곡선, 물성,
BO 입력·다음 추천 기록을 대조했습니다. 산출물 해시와 SEA 정규화가 일치하며,
실패 시도와 복구 이력도 보존되어 있습니다. 이는 기록된 다중 사이클 실행의
근거이지, 무인 제조나 대조 실험 대비 과학적 우월성의 증명은 아닙니다.

이전 감독하 혼합 모드 1사이클 실증은 당시의 적층 생략·시편 동일성 한계와
함께 별도 기록으로 유지합니다.

압축시험은 현재의 적용 사례이며, **플랫폼 자체의 범위를 정의하지 않습니다**.

| 확인할 내용 | 근거 |
|---|---|
| 기록된 사이클에서 무엇이 완료되었나요? | [Closed-loop 결과](../system/runtime/evidence/2026-09-28-campaign-archive-audit.md) |
| 기록된 결과를 뒷받침하는 산출물은 무엇인가요? | [산출물 검사와 결과](../system/runtime/evidence/2026-09-28-campaign-archive-audit.md#results) |
| 검증을 어떻게 재현할 수 있나요? | [아카이브 검사 절차](../system/runtime/evidence/2026-09-28-campaign-archive-audit.md#reproduction-protocol) |
| 사이클별 산출물은 어디에 보관되나요? | [루프 아티팩트 보관](../system/runtime/loop_artifact_archiving.md) |

에이전트별 API, 로컬 모델, 가상 장비 검증은 각 상세 문서에 기록되어 있으며,
실제 장비 검증을 대신하지는 않습니다. 비용 비교, 과학적 효용,
독립적인 여러 캠페인에 걸친 신뢰성은 추가 평가 대상입니다.
[문서 정합성 점검](../system/maintenance/code_documentation_audit_20260928.md)에서
메인 구현, 테스트, 캠페인 근거, 별도 RPT 개발 상태를 구분합니다.

## 에이전트 상세 문서

각 문서는 역할 구조도와 현재 상태로 시작하며, 워크플로우, 도구,
인터페이스, 아티팩트, 검증 내용을 이어서 설명합니다.

| 에이전트 | 담당 역할 | 상세 문서 |
|---|---|---|
| Orchestrator | 범위가 있는 연구 의도를 해석하고 인계를 조율하며 확정 Setup은 다음 새 실행에만 수용 | [Orchestrator](../system/agents/orchestrator_agent.md) |
| Design | 후보 적합성을 검토하고 설계 명세를 생성 | [Design](../system/agents/design_agent.md) |
| Specimen Making | 제작 적합성을 평가하고 준비 도구를 호출 | [Specimen Making](../system/agents/specimen_agent.md) |
| Vision | 관측을 수행하고 시각적 근거를 검토 | [Vision](../system/agents/vision_agent.md) |
| Manipulation | 로봇 스킬을 선택하고 이송 완료를 검토 | [Manipulation](../system/agents/manipulation_agent.md) |
| Lab Equipment | 저장된 워크플로우를 실행하고 데이터 획득 결과를 검토 | [Lab Equipment](../system/agents/equipment_agent.md) |
| Analysis | 측정 데이터를 파싱하고 물성·SEA 및 BO에 전달할 근거를 산출 | [Analysis](../system/agents/analysis_agent.md) |
| Knowledge | Markdown 지식을 정리하고 범위에 맞는 맥락을 검색 | [Knowledge](../system/agents/knowledge_agent.md) |
| Bayesian Optimization | 최적화 전략을 선택하고 수치 도구의 제안을 검토 | [BO](../system/agents/bo_agent.md) |
| Guardian | 실행 근거를 검토하고 계속 진행할지 판단하는 데 의견을 제공 | [Guardian](../system/agents/guardian_agent.md) |

## 플랫폼 기여

지원 플랫폼은 실험 로직을 장비 인터페이스, 모델 백엔드, 운영자
워크스페이스와 분리합니다. 이러한 확장 지점은 실증된 시스템을 재사용할 수
있게 하며, 다른 실험실에 적용할 때는 별도의 연동과 검증이 필요합니다.

[플랫폼 아키텍처](../system/modularity.md) ·
[Runtime IDE](../system/runtime/runtime_ide.md) ·
[인터페이스 규약](../system/agents/agent_api_connection_matrix.md)

## Device Bridge 상세 문서

| 기능 | 인터페이스 역할 | 상세 문서 |
|---|---|---|
| 프린터 플릿 | 프린터 제공자를 선택하고 조율 | [Printer Fleet](../system/device_bridges/printer_fleet_bridge.md) |
| Bambu Lab | 프린터 제어와 제작 아티팩트 관리 | [Bambu X2D](../system/device_bridges/bambu_x2d_bridge.md) |
| Prusa | 해당 제공자가 포함된 배포본용 참고 자료입니다. 현재 등록 화면은 Bambu LAN을 사용합니다. | [Prusa MK4S](../system/device_bridges/prusa_mk4s_bridge.md) |
| 로보틱스 | 학습 정책 실행, 리플레이, 로봇 워크스페이스 | [LeRobot](../system/device_bridges/lerobot_bridge.md) |
| PC 조작 계측기 | 저장된 GUI 워크플로우와 데이터 획득 | [Windows PyAutoGUI](../system/device_bridges/windows_pyautogui_bridge.md) |
| 시험 영역 비전 | 카메라 관측과 검증 근거 | [UTM Vision](../system/device_bridges/utm_vision_bridge.md) |
| 가상 장비 | 실제 장비 없이 검증하기 위한 결정론적 대체 장비 | [Base and Simulators](../system/device_bridges/base_simulator_bridges.md) |

## 시작하기

[GUI 구조·화면 안내](../system/runtime/gui/visual_structure.md)와 [운영 가이드](gui/gui.md)에서 Main, Live, 에이전트 보고서, 장비별 설정, Runtime IDE와 Replay를 확인하세요. 화면 예시는 분리된 검증 환경에서 촬영했습니다. 실제 장비 상태는 연결된 설치본에서 확인해야 합니다.

| 독자 | 시작할 문서 |
|---|---|
| 연구자·리뷰어 | [제어 모델](../system/runtime/three_level_control_model.md) → [기록된 결과](../system/runtime/evidence/2026-09-28-campaign-archive-audit.md) |
| 운영자 | [설치](../runtime/install/README.md) → [첫 실행 튜토리얼](tutorials/first_autonomous_run.ko.md) → [Device Bridges](../system/device_bridges/README.md) |
| 개발자 | [런타임 상세 문서](../system/runtime/current_code_snapshot.md) → [에이전트 API](../system/agents/agent_api_connection_matrix.md) |
| 기여자 | [기여 가이드](project/CONTRIBUTING.md) → [문서 작성 규칙](../system/standards/documentation_standard.md) |

실제 장비를 연결하기 전에 [운영 조건과 한계](../system/runtime/guardian_graphwide_safety.md)를
확인하세요. 취약점 제보 절차는 [보안 정책](../.github/SECURITY.md)에 안내되어 있습니다.

## 인용과 라이선스

저장소의 [인용 정보](paper/CITATION.cff)와 [라이선스](../runtime/LICENSE)를 참고하세요.
논문 원고는 별도로 관리하며, 출판 정보는 확정되는 대로 기록합니다.
