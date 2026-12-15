<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [operator, researcher, developer]
scope: [experiment_recipes, live_gui, module_contracts]
summary: 압축 실험의 경로와 측정값을 장비 없이 검증하고 다른 설치 환경에서 재현합니다.
source_of_truth:
  - runtime/app/experiment_recipes.py
  - runtime/graphs/recipe_bindings.py
  - runtime/agents/analysis/compression_rehearsal.py
  - runtime/web/static/experiment_recipes.js
  - runtime/tests/unit/test_experiment_recipes.py
last_verified: 2026-12-14
verified_against: isolated numerical rehearsal and Live browser fixture
related_docs:
  - runtime/install/README.md
  - system/runtime/experiment_recipes.md
supersedes: []
-->

# 장비 없이 첫 압축 실험을 검토하기

[English](experiment_recipes.en.md) · [전체 튜토리얼](first_autonomous_run.md)

압축 데이터를 어떻게 분석할지 먼저 확인해 봅니다. 예제에서는 시편을 옮기고 시험하는 단계를 모의로 넘겨받고, **측정값은 실제 분석 코드로 계산**합니다. 프린터, 로봇, 시험기, LLM은 필요하지 않습니다.

## 1. 설치부터 확인하기

새 Linux PC라면 [설치 안내](../../runtime/install/README.md)에 따라 Python과 uv를 준비합니다. 이 기능이 포함된 소스의 최상위 폴더에서 처음 두 명령으로 설치합니다. 이미 설치했다면 `cd runtime`부터 실행합니다.

```bash
bash runtime/install/bootstrap_linux.sh --dry-run
bash runtime/install/bootstrap_linux.sh
cd runtime
../.venv/bin/python -m app.experiment_recipes --route transfer
```

`status`가 `rehearsed`, `source`가 `synthetic`이면 성공입니다. 높이 20 mm의 절반인 10 mm까지 하중이 0에서 **200 N**으로 올라갑니다. `physical_ready: false`는 정상입니다. 실제 장비 준비 여부는 확인하지 않습니다.

## 2. 화면에서 실험 조건 바꾸기

기존 Live가 있으면 그대로 엽니다. 새 설치에서는 저장소 최상위에서 `bash runtime/install/run_local.sh`를 실행한 뒤 [Live](http://127.0.0.1:7861/live)를 엽니다. 엔드포인트가 아직 없다면 1단계의 명령으로도 같은 계산을 할 수 있습니다.

1. **Chat 또는 ORC → Research brief → Experiment rehearsal**을 펼칩니다.
2. **Starting point**에서 **Before transfer**를 고릅니다. 카메라 확인 → 이송 → 배치 확인 → 압축 → 분석 → 검토 순입니다. 이미 시편을 놓았다면 **Placed specimen**, 곡선만 분석한다면 **Loading curve**를 고릅니다.
3. **Peak force**, 높이 **20**, 축 **z**로 **Rehearse**를 누릅니다. 200 N과 여섯 단계가 보입니다. 축은 높이를 잰 방향입니다. 형상에서 높이를 자동으로 구하지 않습니다.
4. 비에너지흡수량(SEA)을 골라 질량 **10 g**을 입력합니다. 하중–변위 곡선 아래 삼각형의 면적은 1,000 N·mm, 즉 1 J입니다. 질량으로 나누면 **0.1 J/g**입니다. 최대화·최소화 선택은 설계 목표이며 같은 곡선의 측정값을 바꾸지 않습니다.

![Live에서 이송 전부터 분석까지 확인한 화면](assets/screenshots/2026-12-14/rehearsal-1920.png)

위 화면은 격리된 브라우저 시험입니다. 상단 런과 장비 상태는 예시이며, 가운데 계산에는 실제 리허설 API를 사용했습니다.

## 3. 내 곡선으로 다시 계산하기

**Loading curve**에서 아래 내용을 담은 JSON 파일을 선택합니다. 변위(mm)는 0부터 엄격하게 증가하고 하중(N)은 음수가 아니어야 합니다. 첫 점은 (0, 0), 마지막 점은 높이의 절반 이상이어야 합니다. 최대 16,384점까지 받습니다. 원본 시험기 CSV를 직접 넣는 칸은 아닙니다.

```json
[{"displacement_mm":0,"force_N":0},{"displacement_mm":5,"force_N":100},{"displacement_mm":15,"force_N":300}]
```

높이가 20 mm이면 끝점 10 mm에서 선형 보간한 값은 200 N입니다. 15 mm에서의 300 N은 구간 밖입니다. **Unverified input**은 사용자가 제공한 곡선이라는 뜻입니다. 파일은 계산을 위해 이 AX4LAB 서버에 전송됩니다.

## 4. 공유하거나 계획으로 넘기기

- **Save recipe**는 조건과 검사용 해시만 저장합니다. **Load recipe**로 다른 PC에서 열면 그곳의 설치 모듈과 다시 대조합니다. 직접 넣었던 곡선은 별도로 전달하고 다시 선택합니다. **Reproduction details**에서 결과 해시를 비교합니다.
- **Use in brief**는 질문과 조건만 채웁니다. 합성 결과는 넘기지 않습니다. 조건을 확인한 뒤 **Create draft**를 직접 눌러야 LLM에 전달됩니다. 반대로 ORC 검토 결과가 지원 경로와 일치하면 **Try in rehearsal**로 경로와 지표만 가져올 수 있습니다. 치수와 목표는 다시 확인합니다.
- **Blocked**면 해당 줄에서 Runtime IDE로 이동해 적용한 그래프와 활성 모듈을 확인합니다. **Before a physical run**은 준비 목록입니다. 새 큐머시스 시험기는 **Lab Equipment → New equipment profile → Equipment module → Qmesys QM100T**로 지정합니다. **New Profile**로 생성하고, 실제로 전환할 때만 **Apply**를 누릅니다. 기존 장비의 연결과 스킬은 복제되지 않습니다.
- 한 레지스트리에서 같은 ID와 버전의 QM 스킬은 한 프로필에만 배포할 수 있습니다. 두 번째 시험기도 같은 버전이 필요하면 레지스트리를 분리하세요. 실행 전에는 중지 스킬 두 버전(0.5.2, 0.5.3), 측정, RAW 수집이 모두 같은 Windows 워커를 쓰는지 확인하세요.

실험을 실행하려면 [첫 자율 실험](first_autonomous_run.ko.md)의 별도 설정과 승인 절차를 따릅니다. **Test 모드만으로 장비가 차단되지는 않습니다.**

시편 제작에서 `disconnected_components`가 나오면 [Design Workspace](../gui/design_workspace.md)에서 같은 치수로 원본 STL과 최종 STL을 비교하세요. **Remove tiny boundary fragments (≤0.1%)**는 외곽에 떨어진 작은 조각에만 적용됩니다. 이 리허설은 STL을 수정하지 않으며 기존 캠페인에 옵션을 자동으로 켜지 않습니다.

**Gyroid → Sheet / wall**은 입력 중 예상 면 수를 보여줍니다. 생성 후에는 **Triangles**에서 실제 면 수를 확인하세요. 200만 개를 넘으면 400만 개까지 나눠 검사합니다. 예를 들어 셀 5.8593 mm, 벽 0.6077 mm의 30 mm 정육면체는 약 213만 개로 **Batched**가 표시됩니다. 크기를 줄일 필요가 없습니다. `Mesh face budget exceeded`는 검사 한도 초과입니다. 이때는 조각 제거로 해결하려 하지 말고 설계와 검사 조건을 검토하세요.

## 5. System에서 동작 확인하기

소스에서 설치한 PC에서 로컬 모델을 연결했다면 **Live → System**에 `planning.js의 currentLiveRuntimeMap 함수가 지도를 숨기는 조건을 설명해 줘.`라고 물어보세요. 이 질문에는 코드 변경이 필요 없습니다. 외부 모델을 쓸 때는 공개 질문만 보내고 로컬 소스는 보내지 않습니다.

변경을 요청하면 먼저 차이와 검사 결과를 확인하세요. **Review only**는 적용되지 않습니다. **Apply to main**은 로컬 main의 BO 그래프 색상·선 두께·일부 글자 크기에만 표시됩니다. 확인 시 원본과 세션을 다시 검사하며, 파일이 바뀌었다면 제안을 새로 받아야 합니다. 적용해도 자동으로 커밋하거나 서버를 재시작하지 않습니다.
