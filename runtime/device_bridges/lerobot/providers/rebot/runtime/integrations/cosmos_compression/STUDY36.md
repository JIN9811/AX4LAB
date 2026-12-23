# AX4LAB 36 mm 압축 실험 기록

2026-12-12 · 50 × 50 × 50 mm PLA Gyroid · 외부 장치 제어 없이 실행

[비교 영상](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/joint/comparison.mp4) · [FD 그래프](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/joint/comparison.png) · [곡선 CSV](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/joint/curves.csv) · [평가 JSON](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/joint/metrics.json) · [AX4LAB 전달 파일](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/joint/ax4lab.json)

## 1. 질문과 결과

시편 형상과 PLA 물성의 근삿값에서 출발했을 때 UTM 곡선을 추가로 학습하면 다른 시험을 더 잘 예측하는지 비교했다. Newton 계산은 수치 검사를 통과하지 못했다. 아래 비교에는 별도로 만든 1차원 압축 근사식과 Cosmos Predict를 사용했다. 이 결과로 실제 균열 모양이나 국부 좌굴을 검증할 수 없다.

공통 관측 구간 0.1–36.0 mm에서 0.1 mm마다 하중을 비교했다. 시험별 RMSE를 먼저 구하고 세 값을 평균했다. 단위는 kN이다.

| 평가 대상 | A | A 추가 학습 | B 전체 적합 | B 해당 시험 제외 | 다른 두 곡선 평균 |
|---|---:|---:|---:|---:|---:|
| 3Axis_1 | 0.917 | 0.917 | 1.206 | 1.847 | 1.865 |
| 3Axis_2 | 2.398 | 2.396 | 0.793 | 1.108 | 1.063 |
| 3Axis_3 | 2.338 | 2.336 | 0.804 | 1.025 | 0.944 |
| 평균 | 1.884 | 1.883 | 0.935 | 1.327 | 1.290 |

B의 시험 제외 예측 오차가 A보다 평균 29.6% 작았다. 1번은 오히려 0.930 kN 증가했다. 두 실측 곡선의 단순 평균은 B보다 평균 0.036 kN 낮았다. 전체 시험을 사용한 B는 같은 자료에 대한 적합도만 나타낸다. 순수 근사식으로도 A 1.857, B 시험 제외 1.319 kN이었다. 이번 실행에서 영상 결합이 FD 정확도를 추가로 개선했다는 근거는 없다. 실측을 이미 확인한 프로젝트라 전향적 맹검으로 해석하지 않는다.

## 2. 데이터와 물성 역추정

- 기존 `gyroid_sheet_50x50x50mm_a7a8f3ef0056.stl`에서 만든 표면과 사면체 메시를 썼다. 50 mm로 외곽을 정규화한 뒤 사면체 부피 합으로 계산한 고체 체적률은 20.849%다. 측정 질량이 없는 상태의 모델 값이다.
- 실측 원본은 [3Axis_1](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/fd-comparison/raw/Compression_3Axis_1.csv), [3Axis_2](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/fd-comparison/raw/Compression_3Axis_2.csv), [3Axis_3](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/fd-comparison/raw/Compression_3Axis_3.csv)다. 0번과 한글 파일은 제외했다. kgf에 9.80665를 곱해 N으로 환산했다. 반복 변위는 평균하고 원본 영점을 보존했다. 3번은 0.01 mm에서 시작해 CSV의 0 mm는 결측이다. 파일 번호를 출력 방향으로 간주하지 않았다.
- 공칭 크로스헤드 속도 2 mm/min에서 36 mm까지 1,080초다. 초기 접촉 간격을 50 mm로 둔 이상적 종단 간격은 14 mm다. 기계 순응도와 안착 변형은 별도로 측정되지 않았다. 장비 이동량을 시편 내부의 균일 변형률로 해석할 수 없다.
- A는 원시 시험 파일을 읽지 않는다. [PLA 모재 참고](https://doi.org/10.1007/s43621-025-02491-0)와 [Gyroid 실험의 표 2·3](https://www.mdpi.com/2073-4360/16/8/1175)에서 출발했다. 유효 강성은 3,200 MPa × 체적률², 유효 항복은 3.49 MPa × (체적률/0.2)^1.5, 조밀화 개시 가정은 0.371이다. 지수와 잔류비 0.7, 감쇠 변형률 0.08, 조밀화 계수 1은 이번 근사식의 가정이다. 참고 논문의 셀 크기와 시험 속도가 다르다. 세 문헌 조건의 민감도는 `study/A/literature_sensitivity.npz`에 있다.
- [압축식](rom.py)은 항복 전 탄성, 항복 후 지수 연화, 후기 2차 조밀화 항을 합친다. B는 학습 시험들에서만 강성·항복·잔류비·감쇠·조밀화 개시·조밀화 크기·초기 안착의 7개 유효 계수를 범위 제약 최소제곱으로 추정한다. [전체 적합값](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/B-fit/model.json)에서 강성 90.04 MPa, 항복 3.89 MPa, 안착 0.352 mm다. PLA 고유 물성의 측정값으로 사용할 수 없다. 부분집합별 계수 범위와 야코비안 조건수를 기록했다. 3번 제외 시 조밀화 개시가 탐색 하한에 걸렸다. 분할별 하중 표준편차는 27.1 mm에서 0.710 kN으로 가장 크다. 신뢰구간 추정에는 시험이 더 필요하다.

## 3. 영상과 FD의 연결

[공식 Predict 2.5 저장소](https://github.com/nvidia-cosmos/cosmos-predict2.5/tree/a2c298b0a3df3778b973fe65e9e58877b292d8a7)의 2B post-trained DiT와 Wan VAE를 사용했다. 가중치 스냅샷은 `85f8ae7bfe8f5525c8d103429524dcf12f98bf7b`이다. 텍스트는 빈 문자열 임베딩을 썼다.

1. 합성 입력은 초기 메시 위에서 축방향 압축과 측면 팽창을 가정해 만들었다. 상하 경계는 지정 이동량을 따른다. VTK로 실제 프로젝트의 UTM 자산을 렌더했다. 감지되지 않은 벽 파손이나 자가 접촉을 이 변형식이 풀지는 않는다.
2. DiT 출력 투영에 rank 8 어댑터를 붙였다. 공통 게이트가 이동량·간격·하중·붕괴·조밀화 특징을 받아 영상 잔차를 조절하고, 근사식 계수에도 최대 ±2%의 곱셈 보정을 준다. 학습 목적함수는 영상 흐름 오차, 하중과 누적 외부 일의 오차, 음의 하중 벌점이다. A의 기계 목표는 근사식 자체이며 B는 각 학습 세트의 실측이다. 영상 오차에서 계수로, 하중 손실에서 공통 게이트로 전달되는 미분값을 각 실행에서 확인했다. Newton이나 렌더러 전체를 미분하지 않았다.
3. A는 6회 업데이트했다. A 추가 학습 대조군과 각 B는 모두 동일한 A에서 6회씩 더 학습했다. 한 시편의 합성 영상 두 구간으로 연결을 검증한 소규모 실험이다. 새로운 형상에 대한 일반화는 확인되지 않았다.
4. 주 영상은 합성 미래 영상 전체를 조건으로 받는 저잡음 영상 변환이다. 초기 잡음 비율 0.18, Euler 4단계, 난수 시드 3614를 사용했다. 각각 93프레임인 두 구간을 18 mm에서 연결했다. 직전 생성 영상의 마지막 장을 재인코딩하고 중복 1장을 제외했다. 416 × 240, 185프레임, 16 fps다. [비교 영상](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/joint/comparison.mp4)은 A와 전체 적합 B를 나란히 보여준다. 가는 선은 실측 FD다.
5. 렌더 조건은 어댑터 조정 전의 형상이다. 조정 후 FD와 같은 계수로 계산한 표면을 각 `joint/<조건>/surface.npz`에 따로 저장했다. 여섯 조건에서 두 형태 간 점 위치 차이는 최대 0.0038 mm, 두 FD 차이는 최대 63.62 N이다. 영상 속 빨간 시편의 위아래 경계와 합성 입력의 차이는 최대 2픽셀이다. 이 값은 실물 오차를 뜻하지 않는다. 실측 동기 영상이 없어 실물 RGB-D 지표는 null이다.
6. `initial_only.py`는 학습된 A와 전체 적합 B에 같은 첫 프레임만 주고 나머지를 잡음에서 생성하는 대조 실험이다. 각 구간 20단계로 실행한다. 추론 단계에서 이후 합성 프레임을 읽지 않는다. 합성 영상이 학습 자료인 점은 동일하다.

**첫 장만 입력한 결과**  [A 영상](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/initial-only/A/predict.mp4)과 [B 영상](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/initial-only/B-fit/predict.mp4) 모두 중간부터 상부 압반이 사라지고 색이 번졌다. 종단의 시편 높이도 목표 간격과 맞지 않았다. 이 설정에서 미래 영상을 독립적으로 예측하는 데 실패했다. 빈 텍스트와 작은 학습량, 추론 설정의 영향을 분리하지 않았으므로 모델 계열의 한계로 일반화할 수 없다.

## 4. Newton 수치 검증

[Newton ImplicitMPM](https://newton-physics.github.io/newton/stable/api/_generated/newton.solvers.SolverImplicitMPM.html) 1.6.1을 CUDA에서 실행했다. 압반 반력은 각 충돌체의 수직 충격량을 실제 계산 시간 간격으로 나눈 값이다. 상부 압반만 이동하므로 외부 일은 상부 반력으로 적분했다. 내부 에너지 이력을 확보하지 못해 운동에너지 대 외부 일의 비율만 진단용으로 썼다.

| 실행 | 종단 이동 | 입자 중심 최대 침투 | 최대 반력 차이율 | 최대 운동에너지/외부 일 | 학습 사용 |
|---|---:|---:|---:|---:|---|
| [SI 계산](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/mpm-pic/audit-revised.json) | 36 mm | 0.378 mm | 156.7% | 64.01% | 제외 |
| [mm 단위 계산](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/mpm-mm-gimp/audit-revised.json) | 36 mm | 0.381 mm | 200.0% | 3.09% | 제외 |

두 실행은 단위계와 시간 간격이 동시에 다르므로 차이의 단일 원인을 확정할 수 없다. 1.25 mm 격자와 수치 가속을 사용했다. 실제 시험 시간과 다르다. 10 mm 고체 쿠폰의 기준 반력 검증도 통과하지 못했다. [Newton 진단 영상](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/mpm-pic/proxy.mp4)은 입자 이동을 가까운 8개 이웃으로 표면에 사상한 뒤 균일 이동량에 맞춰 재생한다. 접촉 침투를 숨기는 위치 보정은 하지 않았다. 원래 감사 파일의 하부 반력을 포함한 일과 5% 기준은 폐기했다. 이 실행에서는 `audit-revised.json`이 정본이고 새 실행에서는 수정된 `audit.json`을 생성한다.

## 5. 재실행과 연동 범위

이 폴더에서 아래 명령을 실행한다. 첫 인수는 새 실험 경로다. `all`은 기존 경로에 덮어쓰지 않는다. `pilot`은 Newton을 건너뛰고 근사 모델만 재실행한다. `newton`은 수치 진단만 수행한다.

```bash
./study36.sh /home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212 test
./study36.sh /home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212 report
./study36.sh "/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-$(date +%Y%m%d-%H%M%S)" all
```

기존 로컬 메시·시험 파일·PyVista vendor·UTM 자산과 캐시된 가중치를 사용한다. 경로 설정은 [실행 스크립트](study36.sh)에 모았다. 이번 결과는 단계를 개별 실행해 생성했고 최종 test와 report 경로를 다시 실행했다. PNG·입력 MP4 해시는 이번 실행 직후 기록했다. 재실행 코드는 렌더 직후와 인코딩 전후에도 대조한다.

[Isaac Lab HDF5](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/isaaclab.hdf5)는 어댑터 적용 전 A, B 전체 적합, B 시험 제외 1·2·3 순서로 5개 에피소드를 담는다. 각 184단계와 종단 시각을 다시 읽어 확인했다. [USD 예시](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/A/proxy-replay.usda)는 현재 PC의 UTM 자산을 참조한다. [재생 어댑터](replay36.py)는 기록한 다음 변위만 허용한다. 실시간 Isaac Sim 물리 세션, AX4LAB 서버 전송, 실제 UTM·로봇 제어는 수행하지 않았다.

다음 물리 검증은 무마찰 고체 쿠폰에서 단위와 증분을 하나씩 바꾸고 하중과 외부 일의 수렴성을 확보하는 단계다. 추가 시편은 출력 방향과 질량, 초기 접촉점, 동기 영상을 기록하고 1번과 2·3번의 차이를 확인해야 한다.
