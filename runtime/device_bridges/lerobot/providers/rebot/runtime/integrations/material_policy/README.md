# AX4LAB 재료 설계 정책 · PLA Gyroid 50

입력은 목표 하중–변위 곡선이다. 출력은 25개 설계의 순위, 예측 곡선, AX4LAB에서 생성한 후보 STL이다. 새 시험의 원시 Qmesys CSV를 같은 후보에 연결하면 물성 모델과 설계 정책을 갱신하고 새 버전을 기록한다. 이 모듈은 파일로 연결되며 장비 제어, 출력 전송, 영상 생성, AX4LAB 서비스 자동 등록을 하지 않는다.

## 재현

현재 장비에서 아래 명령은 기존 Cosmos 3 가상환경과 별도 설치한 의존성을 이용한다. 실행 경로는 `outputs/rebot-vr-moveit`이다. 저장 경로는 새 절대 경로를 사용한다.

```bash
cd /home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/integrations/material_policy
S=/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/material-policy
./run.sh test
./run.sh reproduce "$S/repeat-$(date +%Y%m%d-%H%M%S)"
```

`reproduce`의 두 번째 인수로 목표 CSV 절대 경로를 주면 해당 곡선을 쓴다. 생략하면 [비교용 예제](example_target.csv)를 쓴다. 헤더는 `displacement_mm,force_N`이고 변위는 0에서 36까지 증가해야 한다. 첫 행은 0,0이다. 점 사이는 선형 보간한다. 압축 하중을 양수로 정의한다.

- `setup`은 기존 Cosmos Python에 추가로 필요한 패키지를 `$S/vendor`에만 설치한다. 현재 장비에는 이미 설치했다. [버전 목록](overlay-requirements.txt)은 해당 가상환경에 추가할 패키지다. 기존 환경은 Python 3.13, Torch 2.14.1+cu130, Transformers 5.24.0, SciPy 1.18.1, NumPy 2.5.5, scikit-image 0.26.0이다.
- 처음에는 로컬 Cosmos3-Edge 체크포인트에서 GPU로 특징을 계산한다. 이후 `$S/edge.npz`의 프롬프트 순서, 모델 리비전, 차원과 유한성을 확인해 재사용한다. 재추출은 `./run.sh encode --snapshot "$SNAPSHOT" --out "$S/new-context.npz"`로 한다. 기본 출력 폴더에 있는 기존 파일을 덮어쓰지 않는다.
- 다른 장비에서는 [진입점](run.sh)의 `AX4_COSMOS_PYTHON`, `AX4_EDGE_SNAPSHOT`, `AX4_ISAAC_PYTHON`, `AX4LAB_ROOT`, `AX4_COMPRESSION_DATA`를 설정한다. 원본 메시와 파서가 포함된 상위 체크아웃, AX4LAB 형상 코드, 원시 시험 CSV 3개, Newton 감사 결과와 힘 CSV가 필요하다. Newton 결과가 없는 독립 실행은 `replay`에서 `--newton`을 생략할 수 있다.
- `v0`은 UTM 파일을 열기 전에 저장한다. `v1`부터 `v3`까지 기존 3Axis 시험을 순서대로 반영한다. 결과는 각 폴더의 `models.pt`, `policy.json`, `prediction.csv`, `ledger.json`, `world.npz`, `provenance.json`과 SHA-256 목록에 있다. `holdout.csv`의 `fit_all_N`은 전체 적합이고, `hold1_N`부터 `hold3_N`까지가 해당 시험을 제외한 예측이다.

## 기존 체크포인트 사용

아래 첫 명령은 모델을 그대로 두고 목표만 교체한다. 두 번째 명령은 AX4LAB의 실제 Gyroid 생성기와 직렬화 검사 및 벽 두께 검사를 실행한다. `GOAL`은 사용자의 목표 CSV 경로다.

```bash
R="$S/study36"
./run.sh retarget --checkpoint "$R/replay/v3" --target "$GOAL" --out "$S/custom"
./run.sh propose --checkpoint "$S/custom" --ax4lab "$HOME/autonomous_researcher" --out "$S/custom-candidate"
```

아래 명령은 이번 예제에서 생성한 후보의 새 실측값을 받을 때 쓴다. `CSV`는 그 시편의 Qmesys 원본이고 `TRIAL_ID`는 새 시험 식별자다. 새 목표를 사용했다면 체크포인트와 후보 폴더를 한 쌍으로 바꾼다. 파일 자체로 시편의 실물 신원까지 알 수 없으므로 실제 시편과 해당 시험의 대응은 시험 기록에서 확인해야 한다.

```bash
./run.sh observe --checkpoint "$R/replay/v3" --proposal "$R/candidate" \
  --trial-id "$TRIAL_ID" --csv "$CSV" --out "$S/v4"
./run.sh propose --checkpoint "$S/v4" --ax4lab "$HOME/autonomous_researcher" --out "$S/candidate-v4"
```

원본의 Time, Load, Disp, Table 열과 sec, kgf 또는 N 또는 kN, mm, mm 단위를 확인한다. kgf는 9.80665배 해 N으로 변환한다. 공통 변위 0.1–36.0 mm 구간에서 동일한 하중 곡선은 파일명이나 숫자 표기가 달라도 중복으로 거절한다. 공칭 속도는 2 mm/min이고 기계 변위가 단조 증가한 경우만 지원한다. 하중 단위, 속도, 곡선 범위, 기존 버전 및 STL 해시가 맞지 않으면 새 버전을 발행하지 않는다.

## 무엇을 학습하는가

1. [형상](study.py) · 원본 STL에서 변환한 전체 메시를 이용한다. 표면에서 셀 주기와 벽 두께를 역산하고 부피율을 확인한다. 50 mm 정육면체, PLA, 무캡, 기본 방향을 고정했다. 셀 주기 18–22 mm를 1 mm 간격으로, 벽 두께 1.0–1.4 mm를 0.1 mm 간격으로 구성한 연구용 격자다. 절단 형상의 부피율은 Sobol 점 262,144개로 추정하고 선택한 후보는 완성된 STL로 재확인한다.
2. [압축 모델](learning.py) · [기존 축약식](../cosmos_compression/rom.py)의 초기 유효 계수는 상대밀도 ρ에 대해 E = 3200ρ² MPa, 항복 응력 = 3.49(ρ/0.2)^1.5 MPa다. [PLA Gyroid 압축 연구](https://www.mdpi.com/2073-4360/16/8/1175)를 참고한 근사 가정이며 이번 시편의 실측 재료 상수로 해석할 수 없다. [PhysicsNeMo](https://developer.nvidia.com/physicsnemo)의 FullyConnected가 강성, 항복, 잔류 하중비, 연화, 조밀화 시작점과 강도, 초기 안착량을 제한된 범위에서 보정한다. 압축력 제곱오차, 변위당 에너지 오차 제곱의 0.25배, 보정량 정규화를 함께 사용한다. 관측된 설계의 보정만 보간하고, 셀 2 mm와 두께 0.2 mm를 거리 단위로 둔 최근접 관측점에서 멀어지면 보정량을 exp(−거리²/2)로 줄인다. 이 값은 신뢰구간이 아니다.
3. [설계 정책](learning.py) · [Cosmos 3 Reasoner](https://docs.nvidia.com/cosmos/latest/cosmos3/model_reference.html)의 고정된 텍스트 모델에서 각 설계의 마지막 은닉 상태를 평균한다. 2,048차원 특징에서 학습 가능한 8차원 투영과 설계 치수를 사용해 후보별 응답을 표현한다. 목표와 응답 간 하중 MSE와 평균 하중 편차 제곱의 0.25배를 더한 값의 음수를 보상으로 둔다. 전체 설계를 평가한 모델을 교사로 사용해 75개 합성 목표에 대한 선택 분포와 응답을 학습한다. 새 UTM 결과에 따라 물성 계수를 갱신한 후 정책 투영과 출력 가중치를 다시 학습한다. Cosmos 본체는 고정한다. 정책 확률은 실제 성공 확률이 아니다.
4. [Newton 검증](../cosmos_compression/physics_newton.py) · 메시와 힘 파일 해시, 교사 사용 승인, 전체 변위, 하중, 반력 불균형 ≤2%, 침투 ≤0.1 mm, 운동에너지/외부 일 ≤1%를 검사한다. 통과한 경우만 동일 형상의 보조 곡선으로 허용한다. 이번에는 두 실행 모두 제외했다.
5. [Isaac Lab](isaac_replay.py) · 한 번의 설계 결정을 한 에피소드로 저장한다. 관측은 목표 곡선, 행동은 두 설계 변수, 후속 관측은 응답 곡선이다. 예측과 실측은 별도 HDF5로 관리하고 모든 텐서와 선택 보상을 다시 읽어 확인한다. Isaac Sim 압축 해석과 실물 실행은 하지 않는다.

[정책 비교](compare.py)는 기존 4개 버전에 대해 동일한 학습 예산으로 치수만 입력한 경우와 고정 무작위 벡터를 더한 경우를 재학습한다. 평가 목표 128개는 별도로 생성한다. 대리모델을 전수 계산한 선택과의 일치율은 실제 하중 예측의 정확도와 구분한다.
