<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [user, operator, researcher]
scope: [gui_tutorial, operator_workflow]
summary: Live에서 가상 시편 한 개로 한 사이클을 실행하고 시편 기록과 단계별 근거를 검토하는 실습.
source_of_truth:
  - runtime/web/templates/index.html
  - runtime/web/static/app.js
  - runtime/web/templates/planning.html
  - runtime/web/static/planning.js
  - runtime/utils/test_mode_execution_profiles.py
  - runtime/web/templates/test_mode_settings.html
  - runtime/web/static/run_review_picker.js
  - runtime/web/static/virtual_lab_progress.js
  - runtime/app/test_scenario.py
last_verified: 2026-12-22
verified_against: d6df050
related_docs:
  - system/runtime/gui/visual_structure.md
  - system/runtime/test_mode.md
supersedes: []
-->

# 첫 자율 실험 — 단계별 따라 하기

[English](first_autonomous_run.en.md) · [전체 튜토리얼](first_autonomous_run.md)

## 목표와 준비물

Live의 오케스트레이터(ORC) 대화에서 **가상 시편 한 개**를 시험하고 최종 보고까지 따라갑니다. 마치면 런 ID, 시편 ID, 가상 출처가 표시된 결과를 함께 남깁니다.

설치된 AX4LAB, 접속 가능한 모델 서버, 브라우저가 필요합니다. 새로 설치한다면 [Requirements](../project/REQUIREMENTS.md)를 먼저 읽으세요. 모델 연결 전에도 [압축 리허설](experiment_recipes.ko.md)에서 계산을 확인할 수 있습니다.

> **Test 모드에서도 장비가 실제로 동작할 수 있습니다.** 명령을 보내기 전에 2단계의 네 항목을 모두 확인하세요. 실습은 유휴 세션에서 시작합니다. 진행 중이거나 일시정지된 실험은 원래 세션에 보존하세요.

## Step 1 — 서버와 메인 화면 열기

이미 실행 중인 서버가 있으면 그대로 사용합니다. 새로 시작할 때는 설치한 Linux 작업공간의 최상위 폴더에서 실행합니다.

```bash
bash runtime/install/run_local.sh
```

[Main](http://localhost:7861)을 엽니다. 접속되지 않으면 실행 터미널을 확인하세요. 선택 설치한 `ax4lab up` 별칭은 어느 작업공간을 가리키는지 먼저 확인합니다. 소스를 옮겼다면 [설치 안내](../../runtime/install/README.md)에 따라 가상환경을 다시 만드세요.

![모델 상태와 Run Control이 있는 Main](../gui/assets/screenshots/2026-12-22/main-dashboard.png)

**Runtime Backend**, **Current Models**, **Run Control**을 확인합니다. 모델이 등록만 돼 있다면 서버에서 해당 모델을 실제로 제공하는지 [모델 연결 절차](user_manual.ko.md#모델을-사용하는-기능-실행-전)에 따라 확인하세요.

## Step 2 — 가상 실행 프로필 선택하기

1. **Run Control → Test Mode Settings**를 열고 현재 **Total Cycles**와 프로필 설정을 적어 둡니다. 사이클 수는 세 가지 테스트 경로가 공유합니다.
2. **Virtual Bridge · Virtual Lab**을 선택합니다. **Physical boundaries**에서 **SpecimenMakingAgent**, **VisionAgent**, **ManipulationAgent**, **LabEquipmentAgent** 네 항목 모두 **Preflight only**인지 확인합니다.
3. 이번 실습은 **Total Cycles**를 `1`로 맞춥니다. 값을 바꿨다면 **Save profile**을 누릅니다. **Reload**로 저장된 리비전과 네 항목, 사이클 수를 다시 확인합니다. 실행 중이거나 재개한 런은 원래 설정을 유지합니다.

![Test Mode Settings의 네 장비 실행 범위](../gui/assets/screenshots/2026-12-22/test-mode-settings.png)

화면의 **15**는 수정 전 기본값입니다. 이 실습에서는 다시 불러온 값이 **1**인지 확인합니다. 탭 선택은 해당 프로필을 편집하는 동작입니다. 실행할 경로는 4단계 명령에서 지정합니다.

| 기본 프로필 | 개별 설정을 변경하기 전의 동작 |
|---|---|
| Virtual Bridge | 네 장비 경로에 가상 결과나 사전 점검을 사용합니다. 에이전트 단계는 그대로 실행합니다. |
| Installed Printer | 실제 프린터에 배출 전용 작업을 보낼 수 있습니다. 본체 출력과 냉각은 생략하며 후속 장비도 실제로 동작할 수 있습니다. |
| Physical Print | 실제 출력과 냉각, 설정된 배출을 수행할 수 있고 후속 장비도 실제로 동작할 수 있습니다. |

하나라도 **Real device**이거나 저장 상태가 불분명하면 **여기서 멈춥니다**. 세부 동작은 [Test Mode](../../system/runtime/test_mode.md)를 참고하세요.

## Step 3 — Live 대화창 열기

1. Main의 **Experimental Package**에서 설치된 **AX4LAB Closed-Loop Autonomous Research Graph**를 선택하고 **Setup & requirements**를 확인합니다. 1단계 화면에는 **Not dry-run**이 표시됩니다. **Dry run**으로 장비를 움직이지 않고 경로를 검사할 수 있습니다. 보류가 남으면 [패키지 상태](../gui/gui.md#check-the-selected-package)를 확인합니다.
2. **Inference**에서 준비한 백엔드를 선택합니다. **Mode**를 **live**로 바꾸고 **Open Live**를 누릅니다. 창이 뜨지 않으면 해당 사이트의 팝업 허용을 확인합니다.
3. Live에서 **Chat → ORC**를 선택해 런타임 대화창을 엽니다. 선택기가 보이면 대상은 **Orchestrator**, 메시지 유형은 **Ask**로 맞춥니다.

![Cycle 0의 Live 대화창과 Chat, ORC 탭](../gui/assets/screenshots/2026-12-22/live-chat.png)

예시 화면은 **Chat** 탭입니다. 바로 옆 **ORC**를 선택한 뒤 **Message runtime…** 입력창과 상단의 실험 패키지 이름을 확인하세요.

**Open Live**는 대화할 세션을 엽니다. Main의 **Start test**는 마지막으로 열어 본 설정 탭의 이름을 보내지 않고 테스트 실행을 직접 요청합니다. 이번 실습에서는 ORC 대화창을 사용합니다. 일반 **Chat**은 런타임으로 지시를 보내기 전에 질문하고 초안을 작성할 때에도 사용할 수 있습니다.

## Step 4 — 테스트 요청과 실험 계획 검토하기

2단계에서 저장된 **Total Cycles**가 1인지 확인한 뒤, 유휴 세션의 ORC 입력창에 첫 메시지로 아래 예시를 한 번만 보냅니다.

```text
테스트 모드, 가상 브릿지
```

테스트 시나리오가 계획 질문과 통상적인 검토 요청에 답하고 실행으로 이어질 수 있습니다. 대화와 함께 **ORC → Report**의 **Research draft** 또는 **Experiment Contract**를 확인합니다. 에이전트 화면에서 채팅 창을 접으면 **Experimental Setup**이 나타납니다.

![ORC 리포트의 계획과 실험 경로](../gui/assets/screenshots/2026-12-22/live-orchestrator.png)

위의 **Cycle 20/20** 화면과 [대화창을 연 리포트](../gui/assets/screenshots/2026-12-22/live-overview.png)는 별도로 보관한 20회 테스트입니다. 현재 런 ID, 사이클 수, 입력 요청을 확인하고 경고가 보이면 [Operator Attention](../gui/gui.md#reading-operator-attention)에서 내용을 확인하세요.

- 목표와 단위, 재료, 외형 치수, 설계변수 범위를 확인합니다. Gyroid sheet에서는 셀 크기와 벽 두께를 확인하세요.
- 가상 경로와 1사이클이 맞는지 확인합니다. 검토가 열려 있으면 **Review setup and route**에서 입력값과 그래프 버전, 단계 전환을 확인합니다. **Planning · not started**는 검토 중인 초안입니다.
- Live 상단의 **Experiment details**에서 실행이 접수된 런 ID를 적고 단계가 진행되는지 봅니다. 실제 시편 배치, 모터, 프린터, UTM 동작을 확인하라는 요청이 나오면 승인하지 말고 선택한 경로를 다시 확인하세요.

다른 가상 테스트에서는 새 유휴 세션의 첫 메시지에 [수량과 경계 정리 옵션](user_manual.ko.md#virtual-test)을 지정할 수 있습니다. 계획을 직접 검토하려면 [ORC 실험 계획 실습](user_manual.ko.md#chat-campaign)을 진행합니다.

## Step 5 — 설계와 시편 준비 확인하기

**DSN → Report**에서 선택된 시편의 형상과 외형 치수, 변수 값을 계약과 대조합니다. **Artifacts**에서 해당 후보의 STL이 생성됐는지 확인하고 후보 ID, 파일명, 제공된 해시를 기록합니다.

![선택 시편을 확인하는 설계 리포트](../gui/assets/screenshots/2026-12-22/live-design.png)

**SPC → Report**로 이동해 같은 시편 ID와 준비 결과를 확인합니다. 썸네일은 제약 검사가 끝나기 전에 나타날 수 있습니다. 질량이나 출력 시간의 공란은 그 시점에 값이 없다는 뜻입니다. 슬라이서 예측값과 저울 실측값을 구분하세요.

## Step 6 — 장비를 따로 실행하지 않고 흐름 관찰하기

![SPC의 시편 준비 단계](../gui/assets/screenshots/2026-12-22/live-specimen.png)

1. **VIS**에서 관측 출처, **MAN**에서 이송 기록, **EQP**에서 시험 결과를 따라갑니다. 단계마다 가상 출처를 확인하고 장비 작업공간에서 별도 실행을 시작하지 않습니다.
2. Main의 **Virtual Lab → Progress** 또는 Live의 **Experiment details → Virtual Lab**을 엽니다. **실험**에서 같은 런 ID, **시편**에서 같은 시편을 고릅니다. **최근 실험 따라가기**는 새 런이 시작되면 대상이 바뀔 수 있습니다.
3. 공정 버튼이나 슬라이더로 기록 시점을 선택합니다. **재생**은 저장된 기록을 순서대로 보여주고 **마지막**은 최신 지점으로 돌아갑니다. **작업 이력**에서 시각과 상태를 읽습니다. 장비 그림은 공정 순서를 나타냅니다.

![Virtual Lab Progress의 시편 선택, 작업 이력과 곡선](../gui/assets/screenshots/2026-12-22/virtual-lab.png)

**확인할 점**은 단계가 넘어가도 같은 런과 시편이 연결되는지입니다. 곡선이 아직 저장되지 않은 시점에는 차트가 비어 있을 수 있습니다. 진행이 멈추면 먼저 해당 에이전트의 **Timeline**을 확인하세요. [Virtual Lab 설명](../gui/gui.md#virtual-lab)도 참고할 수 있습니다.

## Step 7 — 분석과 BO 결과 읽기

**ANL → Report**에서 시편, 하중–변위(N, mm)와 응력–변형률 축, 평가 구간, 질량당 흡수 에너지(SEA)에 사용한 질량 출처를 확인합니다. 가상 결과에는 모의 측정임을 표시합니다.

![ANL의 응답과 단위 확인](../gui/assets/screenshots/2026-12-22/live-analysis.png)

**BO → Report**를 엽니다. 초기 라틴 하이퍼큐브 샘플링(LHS)은 지정한 범위에 설계점을 분산합니다. 베이지안 최적화(BO)는 채택한 관측값으로 후속 후보를 고릅니다. 한 사이클만 요청했다면 새 후보 없이 최종 보고로 끝날 수 있습니다.

![BO의 관측값과 후보 상태](../gui/assets/screenshots/2026-12-22/live-bo.png)

여기서 **OBSERVATIONS 20**은 별도 테스트에서 얻은 모의 관측값 20개입니다. 1회 실습에서는 사후분포 그래프가 생기기 전에 실험이 끝날 수 있습니다.

가우스 과정 모델이 만들어졌다면 평균, 불확실성, 획득함수를 확인합니다. 변수가 둘이면 2D 또는 3D 화면에서 두 좌표를 함께 봅니다. 한 경로의 1D 단면만으로 전체 공간을 판단하기 어렵습니다. 평가 구간을 나눠 읽는 예는 [실험 결과 검토](user_manual.ko.md#measurement-audit)에 있습니다.

## Step 8 — 산출물과 다시보기 찾기

1. 해당 에이전트의 **Artifacts**를 엽니다. **All files**로 필터를 초기화하고 파일을 열기 전 **Cycle**과 **Attempt**를 확인합니다.
2. 남아 있는 STL, 곡선 데이터, BO 결과에 런·시편·후보 ID와 시도 번호를 함께 기록합니다. `runs/<run-id>/`의 참조를 따라 `artifacts/`에 따로 저장된 파일도 확인합니다.
3. Main의 **Mode → replay · read-only review**에서 **Experiment session**을 런 ID로 고르고 **Open recording**을 누릅니다.

![산출물 필터와 저장 파일](../gui/assets/screenshots/2026-12-22/live-artifacts.png)

![Main의 다시보기 모드와 세션 선택](assets/screenshots/2026-12-22/main-replay.png)

새 창의 **REPLAY** 표시를 확인하고, 저장된 시점을 선택해 같은 시편의 보고서를 대조합니다. 저장된 지점만 선택할 수 있습니다. 해당 세션이 보이지 않으면 [Replay](../gui/run_replay.md)에서 기록 보관 설정을 확인하세요.

## Step 9 — 완료 확인 또는 오류 진단하기

원래 런에 종료 결과와 완료 1회가 표시되고 수행한 단계의 근거가 연결되면 실습을 마칩니다. 자동 답변이 멈추면 같은 세션의 요청과 **Timeline**을 확인하세요. 보류나 실패가 남아 있으면 첫 명령을 다시 보내지 말고 해당 단계의 사유부터 확인합니다.

| 증상 | 먼저 확인할 항목 |
|---|---|
| Live 창이 안 열림 | **live → Open Live**와 팝업 허용 |
| ORC가 답하지 않음 | 백엔드, 모델, API 할당량과 현재 입력창 |
| 초안에서 멈춤 | 빠진 입력값, 미확정 제안, 현재 검토 요청 |
| `Invalid test BO settings` | [BO 작업공간](../gui/gui.md#objective-and-bo-workspace)에 저장한 초기 설계 수와 Gyroid 범위를 확인합니다. 이 실습의 **Total Cycles**는 1로 유지합니다. |
| 예상하지 못한 물리 확인 요청 | 승인 보류 후 저장한 프로필과 런에 적용된 경로 |
| 카드가 비거나 갱신되지 않음 | **Experiment details → Event stream / State sync**, 런, 사이클, **Timeline** 확인 후 **Refresh runtime state** 한 번 |
| 일시정지 또는 오류 | 중단 사유와 [같은 런의 복구 절차](../gui/run_resume.md#saved-runs) |

## 다음 실습

임시로 바꾼 테스트 설정을 복원하고 다시 읽어 확인합니다. 직접 실행한 유휴 서버를 끝내려면 평소 종료 절차나 올바른 작업공간에 연결된 `ax4lab down`을 사용합니다. 이어서 [운영자 실습](user_manual.ko.md)과 [프린터 설정](device_workspace_3dp_usage.ko.md)을 진행합니다.

## 검증 범위

2026년 12월 22일 `d6df050` 버전을 기준으로 절차를 확인했습니다. 캡처는 격리된 설치 예시라 실습의 현재 상태와 다를 수 있습니다. 별도 TEST 20사이클 검증에서는 첫 시편에 시험용 입력을 쓰고 이후 LHS 7개와 BoTorch 12개로 STL 19개를 생성했습니다. 해당 검증의 출력·이송·계량·압축은 모의 장비로 진행했습니다. 이 횟수는 그 검증에만 해당합니다.
