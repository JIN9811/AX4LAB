<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [researcher, developer, instructor]
scope: [agent_harness, recorded_review, design_handoff, experiment_recipes, optimization, recovery]
summary: Jupyter에서 하네스를 조립하고 Gyroid 설계부터 분석, 최적화, 복구, MCP 기록 조회까지 실습합니다.
source_of_truth:
  - runtime/workshops/harness/01_Build_the_harness.ipynb
  - runtime/workshops/harness/02_Audit_the_trace.ipynb
  - runtime/workshops/harness/03_Design_handoff.ipynb
  - runtime/workshops/harness/04_Plan_and_build.ipynb
  - runtime/workshops/harness/05_Workcell_route.ipynb
  - runtime/workshops/harness/06_Measure_and_score.ipynb
  - runtime/workshops/harness/07_Optimization_loop.ipynb
  - runtime/workshops/harness/08_Memory_and_recovery.ipynb
  - runtime/workshops/harness/09_Review_the_campaign.ipynb
  - runtime/workshops/harness/10_Set_up_a_lab.ipynb
  - runtime/workshops/harness/11_Virtual_campaign.ipynb
  - runtime/workshops/harness/12_Reproduce_a_report.ipynb
  - runtime/workshops/harness/start.py
  - runtime/workshops/harness/requirements.lock
  - runtime/workshops/harness/lab.py
  - runtime/workshops/harness/lab_profile.py
  - runtime/workshops/harness/virtual_campaign.py
  - runtime/workshops/harness/compare.py
  - runtime/reporting/bundle.py
  - runtime/reporting/reproduce.py
  - runtime/workshops/harness/campaign.py
  - runtime/app/planning_schedule.py
  - runtime/mcp_tools/tpms_geometry.py
  - runtime/experiments/workcell.py
  - runtime/utils/utm_specimen_presence.py
  - runtime/graphs/recipe_bindings.py
  - runtime/app/experiment_recipes.py
  - runtime/utils/utm_csv.py
  - runtime/agents/analysis/loading_curve.py
  - runtime/experiments/benchmark.py
  - runtime/policies/guardian_recovery.py
  - runtime/app/run_recovery.py
  - runtime/knowledge/rag.py
  - runtime/app/routes/tutorials.py
  - runtime/web/templates/tutorial_workshop.html
  - runtime/workshops/harness/launch.py
  - runtime/workshops/harness/workshop.py
  - runtime/workshops/harness/data/cycle.json
  - runtime/agents/harness/profiles.py
  - runtime/agents/harness/native_session.py
  - runtime/agents/harness/turn_trace.py
  - runtime/mcp_tools/recorded_review.py
  - runtime/agents/design/execution.py
  - runtime/graphs/modules/design/module.yaml
last_verified: 2026-12-28
verified_against: cc2fab9 working tree, workshop source manifest 2026-12-28
related_docs:
  - docs/concepts/agent_harness.ko.md
  - system/runtime/agent_harness.md
  - docs/tutorials/harness_workshop.en.md
  - docs/tutorials/user_manual.ko.md
supersedes: []
-->

# Jupyter로 하네스 조립부터 실험 결과 검토까지

[English](harness_workshop.en.md) · [하네스 개념](../concepts/agent_harness.ko.md) · [런타임 레퍼런스](../../system/runtime/agent_harness.md)

## 목표

답변의 **31.32 g**이 어떤 호출에서 왔는지 직접 추적합니다. 기본 30분 동안 기록 조회 하네스를 조립하고 근거 연결을 검사합니다. 추가 15분 동안 모델의 제안 하나를 바꿔 Design이 Specimen에 전달하는 결과를 비교합니다. 한글 해설과 영문 안내가 같은 코드 셀을 사용합니다.

두 번째 과정인 **04~09**에서는 Gyroid 시편을 만들고, 이송 절차와 압축 데이터를 분석하고, 다음 설계를 제안합니다. 마지막에는 직접 계산한 결과를 MCP로 다시 읽습니다.

**10~12**는 다른 연구실에서 바로 시작할 수 있는 **40분 실습**입니다. 실습 폴더를 설정하고 가상 실험 10회를 실행합니다. 다른 조와 보고서 ZIP을 교환해 질량에 따른 결과 차이를 비교합니다.

## 실습 시작

**Main → Run Control → Tutorials**에서 단원을 선택합니다. AX4LAB이 별도 탭을 열고 메인 서버와 같은 Python 환경 및 저장소 코드로 Jupyter를 시작합니다. 다른 단원을 열면 기존 세션을 재사용합니다. 실습은 운영 PC에서 실행됩니다. 메인 화면에 `127.0.0.1` 또는 `localhost`로 접속하세요.

기본 실습 폴더는 `~/AX4LAB-Workshop`입니다. AX4LAB 서버 종료 시 관리 중인 커널도 함께 종료되므로 편집한 내용은 먼저 저장하세요. 다시 열 때 편집한 사본은 보존하고 수정하지 않은 단원은 새 버전으로 갱신합니다. 가운데 경계선을 끌어 폭을 조절하고, 작은 화면에서는 **Notebook**과 **Workcell**로 전환합니다.

### 다른 PC에서 수업할 때

Tutorials에서 **Offline kit**을 내려받아 압축을 풉니다. `start.py`가 있는 폴더에서 Python 3.11~3.13으로 `python start.py`를 실행합니다. 첫 실행에는 인터넷 연결이나 패키지 캐시가 필요합니다. 실행기가 uv 또는 pip를 사용해 지정한 버전의 패키지를 전용 환경에 설치합니다. 인터넷이 없는 강의장에서는 수업 전에 각 PC에서 `doctor`를 한 번 실행해 두세요. 수업별로 폴더를 분리하려면 아래 순서로 실행합니다.

```sh
python start.py init --room ./class --name "Materials lab" --printers Atlas Boreas
python start.py doctor --room ./class
python start.py workshop --room ./class
```

마지막 명령이 Jupyter를 엽니다. 같은 PC에서 두 번째 수업을 시작할 때는 다른 폴더와 `--port 8932`를 지정합니다. 로그인 화면이 뜨면 터미널의 개인 접속 링크를 같은 브라우저에서 엽니다. 새 수업은 새 폴더에서 시작합니다. 원본 키트의 실행 완료 노트북은 결과 대조용으로 보관하세요.

### 실습 환경 설정부터 보고서 재현까지

1. **실습 폴더를 설정합니다.** `class/lab.json`에서 장비 이름, 난수 시드, 실험 횟수와 작업 시간을 바꿀 수 있습니다. 기본값은 프린터 두 대, 출력 120분, 이송 2분, 시험 30분입니다. 처음 네 설계는 라틴 하이퍼큐브 표본추출(LHS)로 정합니다. 출력은 병렬로 진행하고 이송과 시험은 한 번에 한 시편씩 처리합니다. 이후 베이지안 최적화(BO)는 직전 점수를 반영해 다음 설계를 선택합니다. 기본 조건의 가상 경과 시간은 1,218분입니다.
2. **11번을 실행합니다.** `DOMAIN`을 `"gyroid"` 또는 `"airless_straight"`로 설정합니다. 형상, 시편별 그래프 6단계와 장비 시간표를 확인합니다. CPU에서 AX4LAB의 형상 생성, 최적화, CSV 분석과 점수 계산 코드를 실행합니다. 질량은 형상 부피와 밀도 1.24 g/cm³로 추정하고 하중 곡선은 교육용 수식으로 생성합니다. 실제 재료 성능을 판단할 수 없으며 해석 솔버, 모델 추론과 장비 구동이 필요하지 않습니다.
3. **ZIP을 교환합니다.** 12번에서 `ARCHIVE = None`이면 11번의 최근 결과를 사용합니다. 새 PC에서는 동봉한 예제를 엽니다. 다른 조의 6단계 재현 ZIP을 노트북 폴더에 복사한 뒤 `ARCHIVE`에 파일명을 입력해도 됩니다. 받은 ZIP의 파이썬 코드를 실행하지 않고 설치된 분석기로 입력을 읽어 출력 해시를 비교합니다. `comparison.json`과 분석 가능한 행이 있을 때 생성되는 `mass-sensitivity.csv`를 확인합니다. `MASS_FACTOR = 1.10`이면 압축 일은 유지되고 단위 질량당 에너지 흡수량(SEA)은 9.09% 감소합니다. 원래 관측값은 보존됩니다.

터미널에서 실습하려면 압축을 푼 폴더에서 아래 명령을 실행합니다. 마지막 명령의 예제 파일 경로를 직접 생성한 `reproduction.zip` 경로로 바꾸면 본인 결과도 비교할 수 있습니다.

```sh
python start.py run --room ./class --lhs 4 --bo 6
python start.py run --room ./class --domain airless_straight
python start.py replay runtime/workshops/harness/data/examples/reproduction.zip --room ./class --mass-factor 1.10
```

터미널 결과는 `class/results/`에, 노트북 결과는 `class/runtime/workshops/harness/results/`에 저장합니다. 각 실험 폴더에 `report.html`, `cycles.csv`, `reproduction.zip`이 있습니다. `run` 명령에 `--meshes`를 추가하면 STL도 포함합니다. Tutorials의 **Example study**에서 예제 보고서를 바로 열 수 있습니다.

**모델 연결은 선택 사항입니다.** `doctor`는 사용 가능한 연산 장치와 설치된 그래프를 표시합니다. `lab.json`에서 `model`과 `/v1`로 끝나는 `base_url`을 설정합니다. 인증이 필요하면 `AX4LAB_WORKSHOP_TOKEN` 환경 변수를 사용합니다. `python start.py doctor --room ./class --check-model`은 모델 목록만 조회합니다. 실제 추론은 **새 질문 실행** 절을 참고하세요.

**전체 설치 환경과 연결할 때**는 전체 Linux 저장소에서 `bash runtime/install/bootstrap_linux.sh`로 환경을 준비한 다음 저장소 최상위에서 `python runtime/workshops/harness/start.py control --room ./class`를 실행합니다. 작업 폴더를 옮겼다면 실습 폴더의 절대 경로를 지정합니다. `bindings.json`은 수업별 저장 경로를, `installation.json`은 설치 환경의 리소스를 지정합니다. 실제 장비는 기존 제어 화면과 Device Bridge에서 설정합니다. 실습용 장비 이름만으로 실제 장비를 선택하지 않습니다.

## 셀별 진행 순서

| 실습 | 바꿔 볼 값 | 확인할 결과 |
|---|---|---|
| [01 · 하네스 조립](../../runtime/workshops/harness/01_Build_the_harness.ipynb) · 18분 | `ROLE`을 `"manipulation"`으로 바꾸고 수동 조회 도구도 바꿉니다. 질문 A·B·C를 비교합니다. | 조정자는 위임 도구를 봅니다. 담당자는 자기 도구만 봅니다. 수동 조회는 모델 호출에 포함되지 않습니다. |
| [02 · 근거 추적](../../runtime/workshops/harness/02_Audit_the_trace.ipynb) · 12분 | `STOP = 3`에서 진행 상태를 보고 결과 순서를 뒤집습니다. 사본에서 호출 ID 하나만 교체합니다. | 결과 순서가 달라도 담당자는 같습니다. 다른 질문의 ID를 붙이면 `receipt call_id`가 표시됩니다. 질량 누락과 0도 구분합니다. |
| [03 · 설계 인계](../../runtime/workshops/harness/03_Design_handoff.ipynb) · 15분 | 승인, 반려, 존재하지 않는 후보 ID를 비교합니다. 요청한 벽 두께를 수정하고 준비 단계부터 재실행합니다. | 작업 자체는 모두 완료될 수 있습니다. 유효한 승인에서만 시편 인계 자료가 생성됩니다. |
| [04 · 계획과 시편 생성](../../runtime/workshops/harness/04_Plan_and_build.ipynb) · 15분 | `LANES`를 1에서 2로 바꿉니다. LHS 난수 시드를 바꾸고 첫 설계를 렌더링합니다. | 시편 8개는 초기 4개와 후속 4개로 나뉩니다. 초기 출력은 최소 4회에서 2회로 줄어듭니다. 첫 설계에서 Gyroid STL과 PNG가 생성됩니다. |
| [05 · 작업셀 이송](../../runtime/workshops/harness/05_Workcell_route.ipynb) · 15분 | `SIDE`를 오른쪽에서 왼쪽으로 바꿉니다. 빈 시험판과 시편이 있는 영상을 비교하고 그래프 사본에서 검증 단계를 분리합니다. | 프린터와 이송 작업이 바뀝니다. 두 영상의 검출 결과가 다릅니다. 원본은 6단계를 거치고 사본은 빠진 연결을 알려 줍니다. |
| [06 · 계측과 분석](../../runtime/workshops/harness/06_Measure_and_score.ipynb) · 15분 | 저울 값 하나를 흔들어 봅니다. 용기 2 g과 압축 CSV를 고정하고 `gross_g`을 12에서 22로 바꿉니다. | 불안정한 측정은 보류됩니다. 순질량이 두 배가 되면 SEA는 절반이 되고 두 최대 하중은 그대로입니다. |
| [07 · 최적화](../../runtime/workshops/harness/07_Optimization_loop.ipynb) · 15분 | `acquisition`을 바꿔 같은 횟수의 무작위 탐색과 비교합니다. | 다음 후보와 현재 최적점은 다를 수 있습니다. 첫 곡선의 점수를 기준으로 수업용 함수가 나머지 관측값을 만듭니다. |
| [08 · 기억과 복구](../../runtime/workshops/harness/08_Memory_and_recovery.ipynb) · 10분 | 최근 결과와 최고 점수를 비교합니다. 임시 CSV 한 바이트를 바꾸고 백업으로 복원합니다. 복구를 두 번 요청해 봅니다. | Guardian은 응답 전달 실패와 세션 중단을 구분합니다. 체크포인트가 변경을 감지하고 복구 권한은 한 번만 기록됩니다. |
| [09 · 결과 검토](../../runtime/workshops/harness/09_Review_the_campaign.ipynb) · 15분 | MCP 도구 3개의 결과를 각 리소스와 대조합니다. 가이드를 검색하고 사본에서 평가 구간 최대 하중을 삭제합니다. | 시편 ID와 CSV 해시가 유지됩니다. 전체 최대 하중이 있어도 평가 구간의 값은 미상으로 남습니다. |
| [10 · 실습 환경 설정](../../runtime/workshops/harness/10_Set_up_a_lab.ipynb) · 10분 | 수업 설정, 그래프, 두 형상의 설계 패키지를 살펴봅니다. | Gyroid의 하중축은 Z, 타이어는 Y입니다. |
| [11 · 가상 실험](../../runtime/workshops/harness/11_Virtual_campaign.ipynb) · 20분 | LHS 4회와 BO 6회를 실행하고 프린터 한 대와 두 대를 비교합니다. | 이송과 UTM은 순차 처리되며 보고서에 가상 점수 10개가 있습니다. |
| [12 · 보고서 재현](../../runtime/workshops/harness/12_Reproduce_a_report.ipynb) · 10분 | ZIP을 열고 질량 배수를 1.10에서 1로 바꿉니다. | 하중 곡선은 유지되고 두 번째 계산에서 원래 점수가 나옵니다. |

**Shift + Enter**로 한 셀씩 실행합니다. **Harness**에서 담당자를 골라 **Evidence**의 결과와 호출 ID를 대조합니다. **Source**에서 설치된 함수와 줄 번호를 봅니다. 예제에는 팔 방향과 실측 자세가 없습니다. Virtual Lab은 참고용 배치를 표시하며 근거가 연결된 수치만 겹쳐 보여줍니다. 3D 서비스가 없는 노트북에서는 수치 패널로 실습합니다.

## 시편 하나를 끝까지 따라가기

실험 과정 전체는 **04**에서 시작해 85분 동안 진행합니다. 45분 수업은 **04 → 05 → 06**, 데이터 중심 30분 수업은 **06 → 07**을 권합니다. 첫 셀에서 직전 결과를 읽고 **Room handoff** 또는 **Bundled example**을 표시합니다. 05~09에서 `USE_ROOM = False`로 설정하면 동봉된 예제를 사용합니다. 내 결과를 이어 가려면 기본값을 유지하고 값을 바꾼 단계부터 뒤의 노트북까지 차례대로 다시 실행하세요. 각 커널은 독립적입니다.

**파일 추적**을 위해 JupyterLab의 `runtime/workshops/harness/results/campaign/`을 엽니다. `coupon-01`의 STL에서 만든 PNG를 카메라 검출에 씁니다. `05.json`에는 이송 경로와 레시피가 들어 있습니다. 06에서는 합성 저울 값과 압축 데이터를 입력으로 넣고 CSV 원문, 질량, 평가 구간, 점수를 저장합니다. 07은 그 점수를 최적화에 사용하고 09는 08의 요약을 로컬 MCP로 읽어 문서 검색 결과와 함께 저장합니다. **Steps**에서 계산 단계를 고르고, **Evidence**에서 해당 노트북의 결과를 모아 봅니다. **Source**는 설치된 함수의 코드를 엽니다.

### 압축시험 평가 구간

이 실습의 평가 구간은 시편 높이의 절반까지입니다. 높이 20 mm이면 변위 한계는 10 mm입니다. 8 mm와 12 mm 사이를 선형 보간하면 평가 구간 최대 하중은 **166.71305 N**입니다. 전체 최대 하중 **372.6527 N**은 구간 밖에 있습니다. 구간 안의 하중을 변위에 대해 적분하고 N·mm를 1,000으로 나누면 J입니다. 순질량 10 g일 때 비에너지흡수량(SEA)은 1.01008495 J / 10 g = **0.101008495 J/g**입니다.

**반례를 만드세요.** `last_load_kgf`를 38에서 45로 바꾸고 06~09를 실행합니다. CSV 해시와 전체 최대 하중은 달라지고, 평가 구간 최대 하중과 SEA는 그대로입니다. Analysis의 측정값과 Equipment의 원본 해시로 확인합니다. 검색한 문단으로 계산법을 설명하고, 해당 실행의 수치는 MCP 결과에서 찾습니다.

**실습 범위**는 AX4LAB의 일정 해석, 형상 생성, 합성 영상 검출, 리허설 그래프, 계측 분석, 기록 조회 모듈까지입니다. 합성 곡선은 형상과 독립적입니다. 이송 레시피는 자체 기준 곡선을 씁니다. 실제 출력, 로봇 궤적 실행, 압축시험은 수행하지 않습니다. CPU용 `lightweight_pool`은 수업용 응답 함수에서 후보 선정 전략을 비교합니다. 재료 성능을 예측하지 않습니다. 01의 기록과 보충 실습의 15사이클 데이터는 각각 별도입니다.

## 새 질문 실행

기본값 `MODE = "replay"`는 의존성 설치 후 모델 없이 실행됩니다. 교육용 시편 한 개와 실제 로컬 모델이 남긴 세 기록을 사용합니다. 별도 보충 실습의 15사이클 캠페인과는 데이터 출처가 다릅니다. A와 B는 담당자 이름을 명시했고 C는 이름을 뺐습니다. 세 질문 모두 같은 조정자 지침을 사용했습니다.

질문을 바꾸려면 01에서 `MODE = "native"`로 설정하고 Setup부터 재실행합니다. 설치된 네이티브 리뷰 실행 파일과 로컬 추론 연결이 필요합니다. AX4LAB의 7861 서버에서 로컬 연결을 읽거나, 실행 전에 `AX4LAB_WORKSHOP_BASE_URL`과 `AX4LAB_WORKSHOP_MODEL`을 지정합니다. 주소에 `/v1`을 포함합니다. 실행 파일 경로는 `AX4LAB_AGENT_CLI`로 지정할 수 있습니다. 인증값은 셀과 화면에 넣지 않습니다. 다른 기록은 `ARCHIVE`에 runs 폴더, 런 ID, 1부터 시작하는 사이클 번호를 지정합니다. 선택한 추론 서버로 질문과 조회 결과가 전달됩니다.

01 마지막 코드 셀에서 `COMPARE_CATALOG = True`로 설정하면 `/api/workbench/recorded/catalog`의 설치된 담당자 목록과 수업용 두 역할을 비교할 수 있습니다. `SERVER_CYCLE`에 기록된 실행 ID와 사이클 번호를 지정하면 HUD가 시편을 조회합니다. `SERVER_QUESTION`을 비워 두면 조회만 합니다. 질문을 입력하면 서버가 전체 역할 목록을 사용해 새 답변을 한 번 생성합니다.

## 실제 코드 찾기

- [역할과 도구 범위](../../runtime/agents/harness/profiles.py)에서 지침과 역할별 도구를 확인합니다. [기록 조회](../../runtime/mcp_tools/recorded_review.py)에서 대상 사이클과 측정 필드를 봅니다.
- [위임과 호출 관계](../../runtime/agents/harness/native_session.py), [답변 근거](../../runtime/agents/harness/native_gateway.py), [실시간 진행 기록](../../runtime/agents/harness/turn_trace.py)을 차례로 확인합니다.
- [Design 그래프](../../runtime/graphs/modules/design/module.yaml)와 [실행 함수](../../runtime/agents/design/execution.py)가 입력을 고정합니다. [판정 함수](../../runtime/agents/design/decision.py)가 [MCP 체크포인트](../../runtime/mcp_tools/operation_checkpoint.py)를 호출합니다. [실습 어댑터](../../runtime/workshops/harness/owner.py)는 모델 응답만 정해진 값으로 공급합니다. 실장비 작업은 보내지 않습니다.
- [일정](../../runtime/app/planning_schedule.py) · [Gyroid 형상](../../runtime/mcp_tools/tpms_geometry.py) · [작업셀 경로](../../runtime/experiments/workcell.py) · [시편 검출](../../runtime/utils/utm_specimen_presence.py)
- [그래프 연결](../../runtime/graphs/recipe_bindings.py) · [인계 실행](../../runtime/app/experiment_recipes.py) · [CSV 해석](../../runtime/utils/utm_csv.py) · [구간 보간](../../runtime/agents/analysis/loading_curve.py)
- [후보 비교](../../runtime/experiments/benchmark.py) · [재시도 판단](../../runtime/policies/guardian_recovery.py) · [기록 복구](../../runtime/app/run_recovery.py) · [문서 검색](../../runtime/knowledge/rag.py)

## 다음 강의 준비

노트북이나 문서, AX4LAB 모듈이 바뀐 뒤에는 원본 저장소의 실습용 Python 환경에서 `python runtime/workshops/harness/build.py`를 실행합니다. 가이드 페이지를 생성하고 `sources.txt`에 지정한 파일로 노트북 12개을 새로 실행한 뒤 `runtime/web/static/tutorials/AX4LAB-Harness.zip`에 묶습니다. 내부의 `SOURCE_MANIFEST.json`에는 기준 커밋과 미커밋 변경을 포함한 실제 파일별 해시가 기록됩니다. 기존 참가자의 편집 내용은 보존되므로 새 강의에는 새 `--room` 경로를 사용하세요.

## 발표자 메모와 복구

“같은 `attempts`인데 왜 Analysis는 1이고 Manipulation은 4인가요?”라고 묻고 호출 ID에서 담당자를 찾게 합니다. 25 mm 평가 구간의 49.03325 N과 전체 곡선의 4805.2585 N을 비교합니다. 수치의 출처 확인과 문장 전체의 사실 확인은 구별합니다.

모델 연결이 없으면 캡처된 질문을 복원하고 직접 replay로 바꿉니다. 다시 시작할 때는 커널을 재시작하거나 새 `--room`을 지정합니다. 오프라인 패키지로 실행한 경우 해당 터미널에서 Ctrl+C를 누르면 실습 서버가 종료됩니다. 02의 비교 결과는 노트북 옆 `results/`에 매번 새 JSON으로 저장됩니다.

2026년 12월 28일 노트북 12개을 새 커널에서 실행했습니다. 12월 26일 실제 로컬 모델로 실행한 A·B·C의 담당 도구 호출 횟수는 각각 1·2·2회였습니다. 새 추론의 경로는 달라질 수 있습니다. 패키지에는 소스 목록과 실행 결과본이 들어 있습니다.
