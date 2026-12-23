# AX4LAB 36 mm Compression World Model Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 현재 요청은 계획 작성이며 아래 실행은 아직 시작하지 않았다.

**Goal:** 동일한 50 mm PLA Gyroid의 0→36 mm 압축에서 UTM 미사용 모델 A와 실측 보정 모델 B의 미래 영상·변형·FD를 재현 가능하게 비교한다.

**Architecture:** Newton으로 검증 가능한 합성 압축 사례를 만들고, 미분 가능한 기계 상태·반력·영상 결합 손실로 Cosmos Predict 어댑터와 공동 상태 모델을 학습한다. 동일한 A 가중치에서 B를 보정하고 보정 재현과 시험 단위 holdout을 따로 평가한다. Isaac Sim/Lab은 자산·렌더·시험 실행 관리에 사용한다.

**Tech Stack:** Python, 설치된 Newton 1.6.1/Warp 1.17.0, PyTorch, Cosmos Predict2.5 2B + LoRA, Isaac Sim/Isaac Lab, NumPy, 기존 Qmesys CSV 파서, JSON manifests, MP4/USD exports. 실행 시 버전·소스 revision을 고정한다.

**Spec:** [36 mm 비교 설계](/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/docs/superpowers/specs/2026-12-04-compression-world-model-36mm-design.md).

## Global Constraints

- 초기 50 × 50 × 50 mm PLA, 공칭 2 mm/min, 0→36 mm, 1,080 s. 이상적 최종 압반 간격 14 mm.
- 실측 crosshead 변위와 시편 변형량은 구분한다. 힘 N, 내부 길이 m, 외부 표기 mm, 일량 J.
- A에는 대상 UTM 데이터·실측 기반 보정치가 들어가지 않는다. 이미 실측을 본 개발 과정은 전향적 맹검이라고 부르지 않는다.
- 3Axis_1~3을 축이나 반복시험으로 임의 해석하지 않는다. 시험 단위로 split한다.
- 전체 36 mm 상태와 결과가 있어야 full rollout이다. 중단된 결과를 외삽·좌표 축소로 채우지 않는다.
- B의 미확보 관측 항목은 null/mask로 기록한다. 미래 실측을 추론 중 주입하지 않는다.
- Newton VBD/Implicit MPM 전체를 자동미분한다고 가정하지 않는다. 실제 gradient 연결을 검사한다.
- 기존 20 mm baseline, 원시 파일, 로봇/UTM 제어, MTC 작업, 실행 서비스는 이 연구 구현 때문에 변경하지 않는다.
- 배포·실물 시험·커밋/푸시는 이 계획 작성에 포함하지 않는다. 구현의 커밋 단위는 아래 산출물 단위로 나눈다.

## Review Focus

1. 동일 시험의 파생 영상/계수 또는 측정 정규화값이 A/holdout에 유입되는 경우 — Task 1의 의도적 누출 fixture로 거절을 확인.
2. 36 mm crosshead 이동을 실제 72% 균일 변형으로 오인하거나 끝부분을 보간 생성하는 경우 — Task 2/8의 변위 종류·종단 coverage 검사.
3. 서로 분리된 FD head와 RGB가 일치한 것처럼 보이는 경우 — Task 4/5의 반력·geometry 일치 및 gradient 검사.
4. 중간 clip에 실측 프레임을 넣거나 시간·소성 상태를 리셋하는 경우 — Task 7의 연속 상태·입력 출처 검사.
5. 실측 영상이 없는데 시각 정확도와 보정 성능을 주장하는 경우 — Task 6/8의 관측 mask·B-fit/holdout 분리 검사.

## 경로와 파일 경계

실행 저장소는 `/home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit`이며 아래 파일 경로는 이 저장소 기준이다. 생성 데이터는 `/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/` 아래 새 experiment ID에 둔다.

기존 `integrations/cosmos_compression/`에 연구 모듈을 추가한다. 이미 동작한 `compress_newton.py`, `run_cosmos.py`, `run_reproduction.py`는 기존 baseline의 실행기다. 신규 A/B 실행을 거기에 몰래 바꾸어 넣지 않는다. `compare_fd.py::read_qm()`의 단위 검사·원본 해시는 재사용한다. 기존 `metrics()`의 20 mm 고정값은 신규 비교기에서 사용하지 않는다.

공유 타입은 Task 1의 `contracts.py` 한 파일에 정의한다. `ExperimentSpec`, `DataManifest`, `PhysicsRollout`, `PredictionBundle`를 JSON + NPZ로 직렬화하며 대형 tensor를 JSON에 넣지 않는다. 모든 결과에 status, condition_hash, model_revision, input_hashes, observed_range, physical_time_s, displacement_kind가 포함된다.

## Task 1: 조건·데이터 접근·평가 분할 고정

**Files:** Create `integrations/cosmos_compression/contracts.py`, `configs/gyroid50_36mm.json`, `prepare_experiment.py`, `tests/test_experiment_contract.py` (모두 같은 integration 아래).

**Interfaces:** `prepare_experiment(spec_path: Path, out: Path) -> DataManifest`; `validate_access(manifest: DataManifest, arm: str, fold: str | None) -> None`. `ExperimentSpec`는 치수·명령·단위·시드·허용 입력을, `DataManifest`는 raw hash·trial ID·split·available modalities·출처를 가진다.

- [ ] 36 mm/2 mm/min → 1,080 s, 이상 간격 14 mm, kgf → N, 3번 초기 0.01 mm 보존 검사를 작성하고 실패를 확인한다.
- [ ] 실측 파생 물성/정규화값을 A에 넣거나 같은 trial을 train/test에 넣은 fixture가 거절되도록 접근 검사를 구현한다.
- [ ] 시험 ID·파일명은 데이터 계보에만 남기고 모델 입력에서 제외한다. 동일 물리 입력에 trial ID만 바꾸어도 예측이 동일한지 검사한다.
- [ ] 기존 세 CSV·설계 STL·현재 계산 코드의 해시와 관측 목록을 기록한다. 실제 압축 영상·depth·출력 방향·기계 교정값은 파일로 확인된 경우에만 등록한다.
- [ ] A, B-fit, 세 B-holdout fold, A-extra의 입력 명세를 저장한다. fold마다 B는 원래 A에서 시작하며 앞 fold 결과를 이어받지 않는다.
- [ ] `python3 -m pytest integrations/cosmos_compression/tests/test_experiment_contract.py -q`를 실행한다. 원본 해시 불변과 위 fixture 통과가 산출물 기준이다.

**산출물:** 조건 파일·분할·자료 가용성 표. 아직 모델 결과가 아님.

## Task 2: Newton 36 mm 압축 기반 검증

**Files:** Create `physics_newton.py`, `physics_audit.py`, `tests/test_physics_audit.py`; 확장 대상은 integration 내부의 새 모듈이다.

**Interfaces:** `simulate(spec: ExperimentSpec, material: dict, out: Path) -> PhysicsRollout`; `audit_rollout(rollout: PhysicsRollout) -> dict`. Rollout은 절점/입자 좌표, 체적·질량·응력·내부 상태, 압반 반력, 에너지, 시간·변위, 실패 사유를 저장한다.

- [ ] 설치된 Implicit MPM의 재료/접촉/반력 API를 작은 고체 쿠폰으로 연결한다. VBD의 기존 탄성 결과와 새 MPM 결과를 별도 backend ID로 유지한다.
- [ ] 작은 탄성 구간의 해석해, 소성 부하·제하의 잔류 변형, 마찰 없는 압반 접촉, 입자/메시 공극 보존을 검사한다. 제하는 구성식 검사 전용이며 본 36 mm 시험은 단조 압축이다.
- [ ] 문헌의 PLA 항복·경화/연화·방향 의존 자료와 구현식을 대응시킨 `material-priors.json`을 만든다. 관측 곡선에 맞춰 A 범위를 축소하지 않는다. 개별 계수의 출처와 추정/측정 구분을 기록한다.
- [ ] 소규모 Gyroid에서 큰 변형·접촉·반력 회수·에너지 검사를 통과한 backend로 전체 0→36 mm를 실행한다. 2/10/20 mm 확인점은 같은 전체 실행의 중간 checkpoint다.
- [ ] 접촉 관통 0.1 mm 이하, 가압 구간 상하 반력 상대 차이 2% 이하, 운동에너지/누적 내부일 규모 1% 이하를 초기 수치 진단 기준으로 쓴다. 이 값은 실물 정확도 기준이 아니다. 미달 시 실패 원인을 기록하고 정답 데이터에 넣지 않는다.
- [ ] 영점 근처는 상대 잔차를 계산하지 않고 절대 잔차를 보고한다. 가압/에너지 비율의 적용 하한은 실측을 보지 않은 coupon 수치오차 규모로 정해 audit config에 고정한다.
- [ ] 한 대표 조건에서 공간 해상도와 변위 증분을 각각 한 단계 줄여 FD/변형 민감도를 비교한다. 최대 하중·압축 일 변화가 5%를 넘으면 production 해상도를 고정하지 않는다. 연화가 mesh-dependent이면 길이/에너지 정규화부터 구현한다.
- [ ] `python3 -m pytest integrations/cosmos_compression/tests/test_physics_audit.py -q`로 비유한 값·관통·미완주 fixture를 검사하고, Isaac Python으로 실제 coupon 및 36 mm 결과를 생성해 audit JSON을 확인한다.

**진행 조건:** 검증된 전체 롤아웃이 있어야 Task 3 대량 생성으로 간다. MPM 기능이 FDM PLA 손상에 부족하면 필요한 재료 확장을 명시하고 구현한다. 미완주 탄성 계산으로 대신 성공 처리하지 않는다.

## Task 3: 합성 데이터와 Isaac 렌더/실행 어댑터

**Files:** Create `build_dataset.py`, `isaac_compression_scene.py`, `isaac_lab_compression_env.py`, `tests/test_dataset_provenance.py`.

**Interfaces:** `build_dataset(spec: ExperimentSpec, cases: list[dict], out: Path) -> DataManifest`; `render_rollout(rollout: PhysicsRollout, camera: dict, out: Path) -> dict`. Isaac Lab 어댑터는 `reset(case_id)`, `step(platen_displacement_m)`, `close()` 계약으로 geometry·force·camera 상태를 반환한다. 초기에는 단일 환경 실행을 검증한다.

- [ ] 물성·마찰·초기 기울기·제작 두께 오차를 문헌/설계 사전분포에서 샘플링한다. nominal geometry 비교와 제작 편차 민감도를 구분한다.
- [ ] 먼저 8개 pilot case로 메모리·평균/최악 실행 시간을 측정한다. 이후 32개 학습 + 8개 독립 합성 개발 case로 시작하고, 학습 곡선과 비용을 보고 128개 학습 case까지 늘리는 별도 batch를 정한다. 모든 production case는 36 mm 전체 구간을 포함한다.
- [ ] 기존 UTM/시편 자산과 동일 좌표계의 RGB·depth·mask·표면 궤적을 생성한다. 무작위 조명은 geometry/force를 바꾸지 않도록 seed를 분리한다. 합성 영상에 synthetic 출처를 붙인다.
- [ ] simulation 시간이 physical timestamp와 구분돼 있는지, 반복 reset 시 임의 이전 상태가 남지 않는지, Isaac/독립 Newton의 압반 pose와 변형 상태가 같은지 검사한다.
- [ ] `python3 -m pytest integrations/cosmos_compression/tests/test_dataset_provenance.py -q` 및 단일 Isaac Lab case reset→완주→reset을 실행한다. USD 재생만 확인한 경우 Lab execution은 미완료로 남긴다.

**산출물:** 재현 가능한 합성 자료와 실행 어댑터. 이 숫자의 자료만으로 일반화가 확보됐다고 주장하지 않는다.

## Task 4: 공동 상태 모델과 미분 가능한 물리 손실

**Files:** Create `state_model.py`, `physics_losses.py`, `tests/test_joint_physics.py`.

**Interfaces:** `CompressionStateModel.forward(geometry, material, commands, initial_state) -> dict`; `physics_losses(prediction: dict, conditions: dict) -> dict[str, Tensor]`. 출력 키는 `positions_m`, `stress_Pa`, `plastic_state`, `damage_state`, `reaction_N`, `surface_features`, `uncertainty`다. 실제 지원하지 않는 damage state는 능력 플래그로 표시한다.

- [ ] 소형 graph/latent 상태 전이 모델과 geometry decoder를 만든다. 압반 변위는 명령값이며, 자유 표면·응력·내부 상태는 예측한다. 단순 전체 Z축 축소를 변형 모델로 쓰지 않는다.
- [ ] 미분 가능한 구성식·진화 잔차, 평형, 경계/접촉, 에너지/소산, 압반 반력 일치 손실을 구현한다. 접촉 후보의 이산 선택과 연속 잔차의 미분 범위를 명시한다.
- [ ] 물성·변형을 바꾸면 반력이 함께 바뀌는 검사, FD head만 임의 배율 변경 시 일치 loss가 커지는 검사, zero-force 편법 해가 통과하지 못하는 검사를 둔다.
- [ ] 작은 tensor에서 autograd와 finite difference를 대조한다. Newton을 직접 역전파하지 않고도 physics loss의 gradient가 상태 모델에 도달하는지 확인한다.
- [ ] `python -m pytest integrations/cosmos_compression/tests/test_joint_physics.py -q`를 학습 환경에서 실행하고, 작은 합성 case를 overfit하는 1회 작동 검사로 손실 감소와 유한값을 확인한다.

**산출물:** 물리 상태·FD 예측 모델. 이 단계만으로 Cosmos 공동 모델 완료는 아니다.

## Task 5: Cosmos Predict 결합과 A 학습

**Files:** Create `predict_adapter.py`, `train_world_model.py`, `tests/test_predict_coupling.py`. 외부 Cosmos 저장소는 revision을 고정하고 공식 post-training 진입점을 wrapper로 호출한다.

**Interfaces:** `PredictCompressionAdapter.forward(video_latents, state_features, commands) -> dict`; `train(spec: ExperimentSpec, manifest: DataManifest, mode: str, checkpoint: Path | None, out: Path) -> Path`. `mode`는 `prior`, `calibrated`, `synthetic_control`만 허용한다.

- [ ] 공식 Predict2.5 2B LoRA를 시작점으로 geometry/material/command 조건 어댑터와 영상 잠재 공간의 surface/depth 보조 head를 연결한다. Transfer 실행기를 대체 경로로 호출하지 않는다.
- [ ] 영상 보조 형상과 기계 상태의 투영을 연결한다. FD/물리·결합 loss 변화가 상태 모델과 관련 영상 어댑터/LoRA 가중치에 실제 gradient를 주는지 별도로 검사한다. 영상 flow-matching loss가 줄었다는 것만으로 물리 학습 성공이라 하지 않는다.
- [ ] GB10에서 10 optimizer step 프로파일을 수행한다. batch 1, BF16 지원 검사, activation checkpointing, 캐시/오프로딩을 평가한다. full 93-frame training이 안 맞으면 지원하는 작은 frame/window로 프로파일하고 최종 full-rollout 능력은 유지한다.
- [ ] `python -m pytest integrations/cosmos_compression/tests/test_predict_coupling.py -q`로 미래 관측 차단·gradient·체크포인트 왕복을 확인한다. GB10 학습 불가 시 수치 근거를 남기고 환경을 맞추며, 추론만 실행해 학습 완료로 대체하지 않는다.
- [ ] 합성 개발 세트만으로 loss scale/weight·early stop을 고정하고 A를 학습한다. 상태 모델 학습 후 joint fine-tuning을 수행한다. 최종 A 가중치·입력·설정·공식/실제 프롬프트를 해시와 함께 보존한다.
- [ ] A의 전체 36 mm 예측을 먼저 저장한다. 이후 B 전용 자료를 활성화한다.

**산출물:** 실측을 학습에 쓰지 않은 A 예측과 고정 checkpoint. 예산/처리 시간은 프로파일 결과로 제시한다.

## Task 6: B 보정과 학습량 대조

**Files:** Create `calibrate_world_model.py`, `tests/test_calibration_split.py`; Task 1/4/5 계약을 재사용한다.

**Interfaces:** `calibrate(a_checkpoint: Path, manifest: DataManifest, evaluation_mode: str, out: Path) -> Path`; `evaluation_mode`는 `fit_all` 또는 `leave_one_trial_out`이다.

- [ ] 사용 가능한 실측에만 FD/표면/영상/제작정보 손실을 추가한다. 보정 가능한 물성·접촉·기계 컴플라이언스에는 사전범위와 식별성 진단을 둔다. 단순 자유 곡선 fitting을 재료 식별로 부르지 않는다.
- [ ] 각 A checkpoint를 복제해 B-fit와 3개 B-holdout을 독립 학습한다. 실측 영상이 없으면 B-FD라고 표시한다. holdout의 값으로 early stopping이나 loss weight를 정하지 않는다.
- [ ] 동일 추가 optimizer step의 A-extra를 합성 데이터로 학습한다. A/B 비교에서 데이터 효과와 추가 계산 효과를 따로 보여준다.
- [ ] `python -m pytest integrations/cosmos_compression/tests/test_calibration_split.py -q`로 trial 누출, null 관측, fold간 상태 재사용, fit/test 라벨 혼동을 검사한다.

**산출물:** 보정 재현 모델·시험 단위 탐색적 평가 모델·계산량 대조군. 실제 압축 영상 확보 전에는 영상 실측 정확도 결과는 비어 있어야 한다.

## Task 7: 0–36 mm 미래 영상·기계 상태 연속 생성

**Files:** Create `forecast.py`, `tests/test_rollout_continuity.py`.

**Interfaces:** `forecast(checkpoint: Path, spec: ExperimentSpec, initial_observation: dict, out: Path) -> PredictionBundle`.

- [ ] 출력 target 185개 상태, 두 93-frame 구간, 경계 1프레임 중복 제거를 구성한다. 공식 sampler/codec이 이 경계 조건을 지원하는지 작은 생성으로 먼저 확인하고 실제 사용한 frame mapping을 저장한다.
- [ ] 두 번째 clip은 예측된 RGB·기계 상태·내부 상태를 이어받는다. 임의로 18 mm부터 새로운 물성/소성 상태를 시작하지 않는다. 평가용 real future 디렉터리는 추론에 mount/인자로 전달하지 않는다.
- [ ] 조밀한 FD는 매 accepted step 또는 상태 출력으로 저장한다. 영상 프레임은 변위·물리 시간·카메라와 매핑한다. 중단 실행은 `incomplete`이며 마지막 정상 변위와 사유를 표시한다.
- [ ] `python -m pytest integrations/cosmos_compression/tests/test_rollout_continuity.py -q`로 경계 state 연속성·중복 제거·미래 데이터 차단·36 mm 종단 검사 후 실제 A/B 전체 rollout을 만든다.

**산출물:** A/B 각 `forecast.mp4`, `fd.csv`, `state.npz`, `prediction.json`; 각 결과에서 전체 물리 시간 1,080 s와 36 mm 도달을 확인한다.

## Task 8: 정량 비교와 결과 보고

**Files:** Create `evaluate_world_model.py`, `report_world_model.py`, `tests/test_evaluation.py`; 기존 `compare_fd.py::read_qm`를 재사용한다.

**Interfaces:** `evaluate(prediction: PredictionBundle, observations: DataManifest) -> dict`; `write_report(results: list[dict], out: Path) -> Path`.

- [ ] 관측 범위의 교집합에서 0.1 mm 격자로 FD 지표를 계산한다. 교정 없는 원본 기준을 기본으로 하고 독립 교정값이 있을 때만 별도 지표를 낸다. 2/5/10/20/30/36 mm 하중, 최대 하중·위치, 전체/구간별 RMSE, NRMSE, 외부 일을 저장한다.
- [ ] 초기 강성은 기존 비교와 같은 0.2–0.8 mm 선형 회귀를 원본 기준 참고값으로 유지한다. plateau는 공칭 변형률 20–50%인 10–25 mm 구간 평균으로 정의하되 실제 plateau 존재 판정과 구분한다. 조밀화는 사전 지정한 에너지 효율 방법과 검색 구간을 versioned config에 기록하며 모호한 경우 null 처리한다.
- [ ] 실제 영상이 있을 때 동기·가시 mask를 적용한 표면/깊이/실루엣과 좌굴 판정을 계산한다. 없으면 해당 칸은 `unavailable`로 표시하고 synthetic consistency만 별도 표에 둔다.
- [ ] `python -m pytest integrations/cosmos_compression/tests/test_evaluation.py -q`로 상수 곡선의 NRMSE, 3번 초기 결측, 35 mm 미완주, 비정상 단위, 실측 영상 부재를 확인한다. 알려진 해석 곡선의 N·mm→J 적분도 검사한다.
- [ ] 파일별로 A/B-fit/B-holdout/A-extra와 실제 FD를 겹쳐 그리고 0–36 mm 영상 동시 재생·오차 표·사용 데이터 표를 출력한다. B-fit 결과와 holdout 결과를 다른 표로 낸다.

**산출물:** `comparison.html`, FD `png/svg`, `metrics.json/csv`, 나란히 보는 영상, 정확한 원문 프롬프트·조건·버전·한계. 연구 결과 그림은 일반 plotting 도구로 독립 저장한다.

## Task 9: AX4LAB 연결 및 재실행 패키지

**Files:** Create `run_experiment.py`; Modify `integrations/cosmos_compression/README.md`의 새 연구 실행 설명. 실물 제어 경로 수정은 포함하지 않는다.

**Interfaces:** 계획된 CLI `run_experiment.py prepare|simulate|train|calibrate|forecast|evaluate --experiment <ID>`; 결과 envelope는 experiment ID, specimen ID, model revision, artifact paths, available modalities, status를 포함한다.

- [ ] 각 단계의 입력 해시와 완료 상태를 검사해 재시작 가능한 실행기를 만든다. 기존 결과와 hash가 다르면 새 revision을 만들고 원본을 덮어쓰지 않는다.
- [ ] AX4LAB의 기존 specimen/experiment 결과 저장 경계에 JSON·artifact를 연결한다. 기존 MTC 실행기, 장비 페이지, Virtual Lab 편집 체계를 새 연구용으로 복제하지 않는다.
- [ ] 단일 소형 case로 중단→재개와 재평가를 확인하고, 최종 full A/B 사례의 실행 명령·환경 잠금·출처를 README에 기록한다. 결과 조회가 실물 시험이나 모터 명령을 시작하지 않음을 확인한다.

**산출물:** 재현 명령과 AX4LAB에 귀속된 연구 결과. 실물 반복 실험/능동 실험 선정은 다음 연구 단계로 분리한다.

## 진행 순서와 완료 판정

1. Task 1–2: 조건 고정과 36 mm 물리 backend의 정직한 작동 확인.
2. Task 3–5: 데이터/Isaac 어댑터와 A 공동 모델, 전체 미래 롤아웃.
3. Task 6–8: B 보정·holdout·A-extra, 전체 정량/영상 비교.
4. Task 9: 재실행·AX4LAB 결과 연결.

최종 완료는 A/B가 모두 36 mm까지 생성하고 FD가 같은 상태와 연결되며, 실제 사용 데이터·실측 대비 오차·미확보 항목이 보고서에 명시되는 것이다. B가 개선되지 않으면 그 결과도 그대로 보고한다. 과학적 정확도 달성과 소프트웨어 실행 완료를 분리한다. GPU 소요시간은 Task 2/3/5의 실측 프로파일 후 산정하며, 지금 학습 완료 시간을 확약하지 않는다.

## 계획 자체 점검

- [x] 사용자 지정 36 mm가 조건·물리 계산·학습 자료·미래 rollout·지표 전체에 연결됨.
- [x] 기존 Transfer baseline과 새 Predict 공동 모델의 구분을 명시함.
- [x] 물리 손실의 gradient 경로와 Newton 비미분 솔버의 역할을 구분함.
- [x] A 데이터 제한, B 전체 보정/holdout, 실제 관측 부재와 이미 본 데이터의 한계를 명시함.
- [x] 각 task의 입출력·파일·작동 검사·산출물을 연결함. 실행 task checkbox는 미완료로 유지함.
