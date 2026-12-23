<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [operator, researcher, developer]
scope: [experiment_recipes, live_gui, module_contracts]
summary: 세 가지 압축 경로와 변형률 0~50%의 다섯 지표를 재현하고, 장비를 시작하지 않고 ORC에 설정을 전달하는 방법.
source_of_truth:
  - runtime/app/experiment_recipes.py
  - runtime/graphs/recipe_bindings.py
  - runtime/agents/analysis/compression_rehearsal.py
  - runtime/web/static/experiment_recipes.js
  - runtime/agents/analysis/research_protocols.py
  - runtime/experiments/disconnected_lab/sea.py
  - runtime/web/templates/planning.html
  - runtime/web/static/route_review.js
  - runtime/web/static/research_setups.js
  - runtime/app/system_changes.py
  - runtime/mcp_tools/mesh_quality.py
  - runtime/agents/equipment/qm100t_cycle.py
last_verified: 2026-12-22
verified_against: d6df050
related_docs:
  - runtime/install/README.md
  - system/runtime/experiment_recipes.md
supersedes: []
-->

# 장비 없이 첫 압축 실험을 검토하기

[English](experiment_recipes.en.md) · [튜토리얼 목록](first_autonomous_run.md)

설치된 모듈 간에 시편, 하중 곡선, 측정값이 순서대로 전달되는지 확인합니다. 리허설에서 모듈 간 전달은 모의로 진행하고 수치는 Analysis 코드가 계산합니다. LLM이나 장비 없이 재현할 수 있습니다. 설계와 최적화를 포함해 여러 사이클을 모의 실행하려면 [Virtual Lab 실습](first_autonomous_run.ko.md)을 따르세요.

## 1. 설치부터 확인하기

새 Linux 환경은 [설치 안내](../../runtime/install/README.md)에 따라 Python과 uv를 준비합니다. 저장소 루트에서 변경 내역을 먼저 확인한 뒤 한 번 설치합니다.

```bash
bash runtime/install/bootstrap_linux.sh --dry-run
bash runtime/install/bootstrap_linux.sh
```

이미 설치한 환경은 저장소 루트에서 아래 명령부터 실행합니다.

```bash
cd runtime
../.venv/bin/python -m app.experiment_recipes --route transfer
```

JSON 결과에서 `status: rehearsed`, `source: synthetic`, `measurement`의 **200 N**, `trace`의 여섯 항목을 확인합니다. `physical_ready`와 `execution_enabled`는 모두 `false`로 남습니다. 이 명령은 배포된 기본 폐루프 그래프를 씁니다. Live는 현재 적용된 그래프와 활성 모듈을 확인하므로, 두 결과의 차이를 보면 어느 쪽에서 모듈 연결이 빠졌는지 찾을 수 있습니다.

## 2. 화면에서 실험 조건 바꾸기

실행 중인 서버를 사용합니다. 서버가 없는 유휴 환경에서는 저장소 루트에서 `bash runtime/install/run_local.sh`로 기동할 수 있습니다. [기본 로컬 포트의 Live](http://127.0.0.1:7861/live) 또는 설정한 주소를 엽니다. Live가 모델 연결을 기다릴 때도 앞의 CLI 실습은 가능합니다.

1. **Chat** 또는 **ORC**에서 **Research brief → Experiment rehearsal**을 엽니다. ORC 검토가 열려 있으면 먼저 검토를 마치거나 **Try in rehearsal**이 보일 때 사용합니다.
2. **Starting point**는 **Before transfer**, 측정은 **Peak force (N)**, **Gauge height (mm)**는 20, **Loading axis**는 z로 둡니다. 메시에서 높이를 읽어 오지 않으므로 하중 방향의 초기 높이를 입력합니다.
3. **Rehearse**를 누릅니다. **Synthetic curve**, **No device commands**, 여섯 단계와 **200 N**을 확인합니다. 단계 위에 마우스를 올려 담당 모듈, 그래프 노드와 유형을 확인합니다.
4. 측정값을 **Specific energy absorption to 50% compressive strain (J/g)**로 바꾸고 **Mass (g)**에 10을 넣어 다시 계산합니다. 결과는 **0.1 J/g**입니다. 입력을 수정하면 이전 결과가 사라지고 다시 계산에 성공할 때까지 내보내기가 비활성화됩니다.

![Before transfer에서 여섯 모의 단계와 최대 하중 200 N을 계산한 화면](assets/screenshots/2026-12-22/rehearsal-1920.png)

2026년 12월 22일 촬영한 화면은 로컬 리허설 API에서 합성 곡선으로 계산한 예시입니다. 장비 상태 표시는 격리된 예시 세션의 값입니다.

| 시작점 | CLI 경로 | 표시될 순서 |
|---|---|---|
| **Before transfer** | `transfer` | 픽업 대상 감지 → 이송 → 배치 확인 → 압축 → Analysis → Guardian 검토 |
| **Placed specimen** | `compression` | 압축 → Analysis → Guardian 검토 |
| **Loading curve** | `analysis` | Analysis → Guardian 검토. 직접 준비한 JSON은 이 경로에서만 사용합니다. |

### 계산 직접 확인하기

높이 20 mm의 예시 곡선에는 (0 mm, 0 N), (5 mm, 100 N), (10 mm, 200 N)이 있습니다. 공학 변형률 50%에 해당하는 10 mm까지 계산합니다. 삼각형 면적은 ½ × 10 mm × 200 N = 1,000 N·mm = 1,000 mJ = 1 J입니다. 질량 10 g으로 나누면 0.1 J/g입니다. 이 값은 하중을 가한 구간의 일입니다. 하중 제거 구간이 없으면 한 사이클의 소산 에너지는 구할 수 없습니다.

| 측정 항목 | 예상 결과 | CLI 지표 |
|---|---|---|
| 최대 하중 | 200 N | `peak_force_n` |
| 최대 하중 시 변위 | 10 mm | `displacement_at_peak_mm` |
| 최대 하중 시 변형률 | 0.5, 무차원 | `strain_at_peak` |
| 높이 50%까지의 흡수 에너지 | 1,000 mJ | `energy_absorption_50pct_mj` |
| 압축 변형률 50%까지의 질량당 흡수 에너지 | 10 g일 때 0.1 J/g | `specific_energy_absorption_j_per_g` |

같은 최대 하중이 여러 번 나오면 첫 지점의 위치를 씁니다. **Maximize**와 **Minimize**는 목표 방향을 정하며 계산값은 바뀌지 않습니다. 리허설에서는 다섯 수치를 연습할 수 있습니다. 이 경로에서 계획용으로 등록된 측정 방법은 최대 하중과 질량당 흡수 에너지(SEA)입니다. ORC 검토에서 실제로 제안한 지표, 방법, 단위와 경로를 다시 확인하세요.

## 3. 내 곡선으로 다시 계산하기

**Loading curve**를 선택하고 **Loading points · optional JSON**에서 파일을 엽니다. 다음 예시를 `points.json`으로 저장하면 CLI에서도 같은 입력을 쓸 수 있습니다.

```json
[
  {"displacement_mm": 0, "force_N": 0},
  {"displacement_mm": 5, "force_N": 100},
  {"displacement_mm": 15, "force_N": 300}
]
```

- 유한한 숫자 쌍 2~16,384개를 순서대로 제공합니다. 브라우저에서 받는 곡선 파일의 상한은 4,000,000바이트입니다. (0, 0)에서 시작하고 변위는 계속 증가하며 힘은 0 이상이어야 합니다. 변위가 초기 높이의 절반 이상까지 도달해야 합니다.
- 장비 CSV는 먼저 영점을 맞춘 하중 구간으로 변환합니다. 원본, 단위와 변환 기록을 보존합니다. 실제 하중 감소는 그대로 두되 중복 변위와 복귀 구간은 입력에서 제외합니다.
- 높이 20 mm, z축, **Peak force (N)**에서 **Rehearse**를 누릅니다. 5 mm와 15 mm 사이를 보간해 구한 10 mm 지점은 **200 N**입니다. 300 N 지점은 계산 구간 밖입니다.

**Unverified input**은 계산을 위해 현재 AX4LAB 서버에 전달한 사용자 입력입니다. **Use example**로 선택한 파일을 지우고 **Rehearse**를 누르면 합성 곡선으로 돌아갑니다. 같은 값이 나와도 두 곡선의 출처가 같거나 실장비에서 측정했다는 뜻은 아닙니다.

`runtime/`에서 파일 경로를 맞춰 아래 두 계산을 반복합니다.

```bash
../.venv/bin/python -m app.experiment_recipes --route analysis --points points.json
../.venv/bin/python -m app.experiment_recipes --route analysis --metric specific_energy_absorption_j_per_g --points points.json
```

두 번째 명령은 예시 질량 10 g을 사용합니다. 질량이나 높이를 다르게 쓸 때는 Live에서 조건을 바꿔 레시피를 저장한 뒤 `--recipe`로 지정합니다.

## 4. 공유하거나 계획으로 넘기기

### 계산 재현하기

1. 계산에 성공하면 **Reproduction details**에서 측정 방법과 **Result SHA-256**을 기록합니다. **Save recipe**로 설정과 레시피 검사용 해시를 JSON으로 받습니다. 직접 넣은 점 데이터는 승인된 방법으로 따로 전달합니다.
2. 다른 환경에서 **Load recipe**를 누르면 문서 형식과 해시를 확인합니다. 기존 리허설이 교체되고 선택한 점 데이터는 지워집니다. **Before transfer**와 **Placed specimen**은 그곳의 모듈 연결로 자동 재계산됩니다. **Loading curve**에서는 원본 점 파일을 고르거나 예시를 사용한 뒤 **Rehearse**를 누릅니다.
3. 출처, 지표, 단위와 결과 해시를 비교합니다. 화면의 값이 같아도 경로, 목표, 그래프, 모듈 연결, 입력점 또는 출처 표시가 다르면 결과 해시가 바뀔 수 있습니다.

CLI로 재현할 때는 `runtime/`에서 분석용 레시피와 함께 `../.venv/bin/python -m app.experiment_recipes --recipe recipe.json --points points.json`을 씁니다. 파일명은 실제 받은 이름으로 바꿉니다. 내장 예시에는 `--points`를 생략합니다. 저장한 레시피에 `--route`나 `--metric`을 함께 넣어 덮어쓸 수 없습니다. `--export`는 이동 가능한 레시피 문서만 출력합니다.

### 리허설에서 계획으로 이동하기

| 목적 | 사용할 기능 |
|---|---|
| ORC에 질문 준비 | **Use in brief**로 질문과 조건을 채웁니다. 축, 변형률 구간, 질량 출처와 단위를 다시 봅니다. **Create draft**를 눌러야 계획을 위해 전달됩니다. 합성 결과는 질문에 포함되지 않습니다. |
| 제안받은 경로 확인 | 단일 지표의 지원 경로로 ORC가 검토한 경우 **Try in rehearsal**이 나타납니다. 경로와 지표만 가져오므로 예시 치수, 목표와 필요한 질량을 다시 봅니다. |
| 다른 시편이나 일정 비교 | [연속 실험 실습](user_manual.ko.md#chat-campaign)을 따릅니다. **Experiment setups → Save setup**으로 그래프 버전에 연결된 연구 입력을 저장하고 **Load as draft**로 다시 열어 검토합니다. |
| 중단된 런 이어가기 | [Saved runs](../gui/run_resume.md#saved-runs)에서 원래 체크포인트와 허용된 복구를 확인합니다. 레시피나 설정을 열어도 중단된 런은 재개되지 않습니다. |

### 장비 사용 전 차단 원인 확인하기

- **Blocked → Resolve before rehearsal**에서 누락된 작업을 확인합니다. Runtime IDE의 적용 그래프, 단계, 활성 담당 모듈을 봅니다. SEA에는 g 단위의 양수 질량을 넣습니다. 해시가 맞지 않으면 원래 설치 환경에서 다시 내보냅니다.
- **Before a physical run**은 별도 준비 목록입니다. 새 큐머시스 시험기는 **Lab Equipment → New equipment profile → Equipment module → Qmesys QM100T**를 선택합니다. **New Profile**은 프로필을 만들고 **Apply**는 선택 장비를 전환합니다. 연결과 스킬은 따로 설정해야 합니다.
- 한 레지스트리에서 같은 ID와 버전의 QM 스킬은 한 프로필에만 배포할 수 있습니다. 두 번째 시험기도 같은 버전이 필요하면 레지스트리를 분리합니다. 중지 스킬 두 버전(0.5.2와 0.5.3), 측정, RAW 수집이 모두 같은 Windows 워커를 쓰는지 확인합니다.
- **Test 모드에서도 하드웨어를 사용할 수 있습니다.** 리허설에서 벗어나기 전에 선택한 [장치별 실행 범위](first_autonomous_run.ko.md)를 확인합니다. 실측 결과는 [시편부터 분석까지 근거 확인](user_manual.ko.md#measurement-audit)을 따릅니다. 합성값, 사용자 입력과 실측값을 구분해 보관하세요.

### 계획한 시편을 제작할 때

`disconnected_components`가 뜨면 [Design Workspace](../gui/design_workspace.md)에서 원본과 최종 STL을 같은 치수로 비교합니다. **Remove tiny boundary fragments (≤0.1%)**는 경계의 작은 분리 조각에만 적용합니다. 리허설로 STL이나 기존 정리 설정이 바뀌지 않습니다.

**Gyroid → Sheet / wall**에서 편집할 때 면 수를 추정합니다. 생성 후 **Triangles**에서 실제 면 수를 확인합니다. 삼각형이 200만 개를 넘고 400만 개 이하이면 출력 가능성 검사를 나눠 진행합니다. 예를 들어 한 변 30 mm, 셀 5.8593 mm, 벽 0.6077 mm인 정육면체는 약 213만 면으로 **Batched** 검사를 사용합니다. `Mesh face budget exceeded`는 검사 한도를 뜻합니다. 실제 치수를 바꾸기 전에 해상도와 검사 조건을 먼저 검토하세요.

## 5. System에서 동작 확인하기

이 선택 실습에는 소스 체크아웃과 로컬 모델이 필요합니다. **Live → System**에서 `planning.js의 currentLiveRuntimeMap은 언제 지도를 표시하지 않나요?`라고 묻고 실제 함수를 대조합니다. 세션, 지도 배치 정보, 일치하는 그래프 ID와 노드가 필요합니다. 기록된 그래프 해시가 있으면 그 값도 일치해야 합니다. 로컬 소스는 로컬 환경에서만 다루고 외부 모델에는 공개 질문만 보냅니다.

변경 제안이 있으면 차이와 테스트 결과를 봅니다. **Review only**는 체크아웃을 바꾸지 않습니다. **Apply to main**은 로컬 main의 BO 그래프 색상, 선 굵기와 일부 글꼴 크기에 한정됩니다. 확인할 때 세션과 소스를 다시 검사합니다. 검토 시간이 만료됐거나 파일이 바뀌었다면 새 차이를 요청하세요. 적용해도 커밋이나 서버 재시작은 이뤄지지 않습니다.

이 실습의 인터페이스는 [실험 레시피 계약](../../system/runtime/experiment_recipes.md)에 정리되어 있습니다.
