# AX4LAB: PLA Gyroid 압축 × Newton × Cosmos

2026-12-12 [36 mm 실험 결과와 재실행 방법](STUDY36.md) · [비교 영상](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/joint/comparison.mp4) · [시험별 검증](/home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/experiments/gyroid36-20261212/study/joint/comparison.png)

36 mm 실험에서 Newton 결과는 수치 기준 미달로 제외했다. 별도의 1차원 근사식과 Predict 2.5를 연결한 결과, 같은 시험을 제외한 검증, 첫 장만 사용한 영상 생성 실패를 함께 기록했다.

2026-12-04 첫 재현 실험. 실물 통신 없이 실행하는 연구용 spike다.
원본: 기존 `isaac_sim/assets/gyroid_50mm.npz`의 50×50×50 mm Gyroid.

후속 연구는 동일 시편의 **0→36 mm 압축에서 UTM 미사용 모델 A와 실측 보정 모델 B의
Cosmos Predict 미래 영상·FD를 비교**한다. 아래 내용은 완료된 20 mm Newton/Transfer
baseline 기록이며 새 A/B 학습 결과가 아니다.
[36 mm 연구 설계](../../docs/superpowers/specs/2026-12-04-compression-world-model-36mm-design.md)와
[구현 계획](../../docs/superpowers/plans/2026-12-04-compression-world-model-36mm.md)을 참고한다.

## 구성과 해석 범위

```text
기존 Gyroid 표면 → fTetWild 체적 메시 → Newton SolverVBD 변위제어 압축
                                          ├─ 절점 좌표·반력·에너지·평형 잔차
                                          ├─ 기존 UTM 모델 + USD 시간 샘플
                                          └─ RGB + 고정 척도 깊이 영상
                                                ↓
                        Cosmos-Transfer2.5-2B depth 조건부 영상 생성
```

Newton이 미래 형상을 계산하고 Cosmos가 그 형상을 조건으로 영상을 생성한다.
이 경로는 **물리 조건부 월드 생성**이다. Cosmos-Predict가 혼자 미래 변형이나
하중을 예측하는 평가와는 다르다. 생성 영상을 Newton으로 되먹임하거나,
생성 영상의 외관을 하중 정답으로 사용하지 않는다. 실측 미래 프레임을 입력하지 않는다.

Isaac Sim 6.2에 설치된 Newton 1.6.1 / Warp 1.17.0 / GB10 CUDA를 사용한다.
렌더는 같은 UTM 자산을 읽는 VTK/PyVista이며, `newton-replay.usda`는 Isaac에서
열 수 있는 계산 결과 재생 파일이다. 기존 Isaac/MoveIt 실행 장면 및 MTC 작업은
수정하지 않는다. Isaac Lab 학습 환경과 정책 학습은 이번 spike에 포함하지 않는다.

## 물성과 경계조건

| 항목 | 최초 설정 | 의미 |
|---|---:|---|
| 재료 | PLA | 사용자가 지정 |
| Young modulus | 3.2 GPa | [1]의 문헌 초기값 |
| Poisson ratio | 0.36 | [1]의 문헌 초기값 |
| 밀도 | 1,250 kg/m³ | [1]의 문헌 초기값 |
| 압축량 | 20 mm (기준 비교: 2 mm) | 사용자 요청: 높이 50→30 mm, 공칭 변형률 40% |
| 표시 시간 | 2 mm/min에 대응 | 수치 이완의 시간과 구분 |
| 아래/위 경계 | 아래 고정 / 위 변위 지정 | 양 끝면 무미끄럼 이상화 |
| 측면·내부 절점 | 자유 | Newton 에너지 최소화로 변형 계산 |
| 구성식 | stable Neo-Hookean | PLA 탄성 근사, 소성·손상·파괴 없음 |

이 물성은 해당 출력물의 실측 보정값이 아니다. FDM 적층 방향, 필라멘트,
벽 두께 오차, 공극, 온도, 속도 의존성을 현재 모델에 맞췄다고 주장하지 않는다.
Newton 구성식의 Lamé 입력은 μ=E/[2(1+ν)], λ=Eν/[(1+ν)(1−2ν)]이다.
반력은 Newton과 동일한 에너지의 절점 내력 중 상·하면 합력으로 계산한다.
감쇠를 PLA 시험값으로 꾸미지 않으며, 속도를 초기화하는 수치 이완과 실제 시험
시간을 분리해서 저장한다. 압반에 새로 닿는 절점은 해당 평면에 붙이고 다시
평형을 계산하는 active-set sticking 접촉을 사용한다. 한번 접촉한 절점의 분리나
압반 위 미끄럼은 구현하지 않았다. 20 mm 실행은 공식 VBD의 표면 자기접촉을
활성화한다(무마찰, margin 0.02 mm, gap 0.02 mm, penalty 1e8 N/m).
자기접촉 내력을 평형 잔차에도 포함한다. 이 접촉 설정은 실측 마찰 보정값이 아니다.

**20 mm는 40%의 큰 압축이므로, PLA 항복·균열·벽 붕괴를 생략한 탄성 재현을
실제 압괴 하중 예측으로 사용하면 안 된다.** 결과의 접촉·요소 역전·평형 상태를
별도로 확인하며, 계산 불안정을 숨기기 위해 좌표를 단순 축소하지 않는다.

초기 계산에서 체적 메시의 요소 역전, 비정상 숫자, 상·하 반력 불평형과
자유 절점 잔차를 확인한다. 각 프레임의 `equilibrium_pass`와
`all_frames_equilibrated`를 확인해야 한다. 평형 허용 기준은 합력 차이 2%,
자유 절점 내력 L2 노름이 상부 반력의 5% 미만이다. 이 기준은 수치 진단이며
실물 정확도를 보증하지 않는다. 근접한 0 N에서 상대 오차는 해석하지 않는다.

## 메시

얇고 복잡한 곡면의 체적 메시 생성에 fTetWild를 사용한다. 첫 실행은 원본에 함께 저장된
30,000면 표면을 입력으로 하며, **볼록껍질로 구멍을 메우지 않는다**.
목표 모서리 길이 1.5 mm, 표면 envelope는 바운딩 대각선의 0.001이다.
원본 811,908면을 직접 처리한 시도는 계산량 때문에 중단했고 로그를 남겼다.
첫 체적 메시: 69,447절점 / 255,743사면체. 30,000면 입력 대비 체적 변화는
약 +0.031%, 원본 고해상도 표면 대비 약 −0.273%이다.
이 비교는 체적만의 비교이며 국부 두께·응력의 메시 수렴을 대신하지 않는다.
계산 전 체적 메시의 작은 경계 오차를 보정해 초기 외곽을 정확히 50 mm로 맞춘다.
처음 실행한 끝면 고정만의 결과는 압반 관통이 발견되어
`attempt01-without-platen-contact/`에 제외된 시도로 보관했다.
접촉 수정 후 2 mm 계산은 `baseline-2mm/`에 따로 보존한다.

## 재실행

실행 환경에는 별도 vendor 폴더를 사용한다. 기존 로봇 Python 환경은 변경하지 않는다.
아래 초기 설치와 메시 생성이 끝난 이 PC에서는 한 명령으로 다시 실행할 수 있다.
출력 폴더는 새 경로를 지정한다. 기존 결과가 있으면 덮어쓰지 않고 종료한다.

```bash
python3 /home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/integrations/cosmos_compression/run_reproduction.py \
  --output /home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/repeat-20mm \
  --displacement-mm 20
```

`--physics-only`는 Newton 계산·검사·렌더까지만 실행한다. 전체 명령은 이어서
공식 Cosmos 추론과 안전 필터까지 실행한다. 이 실행기는 실물 장치에 접속하지 않는다.
아래는 초기 설치 및 각 단계의 개별 실행 방법이다.

```bash
cd /home/jin/Documents/Codex/2026-10-08/w
uv pip install --python /home/jin/IsaacSim/kit/python/bin/python3 \
  --target work/world-model-compression/vendor pytetwild==0.4.2 pyvista==0.49.3

/home/jin/IsaacSim/python.sh \
  outputs/rebot-vr-moveit/integrations/cosmos_compression/mesh_specimen.py \
  --vendor work/world-model-compression/vendor \
  --surface collision --edge-mm 1.5 --envelope 0.001 --iterations 10 \
  --output work/world-model-compression/mesh-coarse

OPENBLAS_NUM_THREADS=1 /home/jin/IsaacSim/python.sh \
  outputs/rebot-vr-moveit/integrations/cosmos_compression/compress_newton.py \
  --mesh work/world-model-compression/mesh-coarse/tetmesh.npz \
  --output work/world-model-compression/run-20261204-pla50 \
  --displacement-mm 20 --self-contact --iterations 50 \
  --relaxations 2 --loading-substeps 12 --max-relax-batches 128

/home/jin/IsaacSim/python.sh \
  outputs/rebot-vr-moveit/integrations/cosmos_compression/render_rollout.py \
  --run work/world-model-compression/run-20261204-pla50 \
  --vendor work/world-model-compression/vendor \
  --utm outputs/ax4lab-workcell/exports/assets/utm

cd /home/jin/external_repos/cosmos-transfer2.5
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 .venv/bin/python \
  /home/jin/Documents/Codex/2026-10-08/w/outputs/rebot-vr-moveit/integrations/cosmos_compression/run_cosmos.py \
  --run /home/jin/Documents/Codex/2026-10-08/w/work/world-model-compression/run-20261204-pla50 \
  --checkpoint /home/jin/.cache/huggingface/hub/models--nvidia--Cosmos-Transfer2.5-2B/snapshots/ce8440327c632d8313c3bde69db13b627ba5cae1/general/depth/626e6618-bfcd-4d9a-a077-1409e2ce353f_ema_bf16.pt
```

`--output` / `--run`은 새 실험마다 바꾼다. `cosmos-transfer.json`에 원문 프롬프트,
깊이 입력, 초기 프레임, 시드 42, 35 steps가 저장된다. 안전 필터는 활성화된다.
93프레임을 16 fps로 재생하므로 20 mm의 물리 타임스탬프 600초를 약 5.8초로 압축해서
보여준다. 그 재생 속도를 실제 압축 속도로 해석하지 않는다.
20 mm 실행의 출력 프레임 간 압반 간격은 약 0.217 mm이며, 이를 12개로 나눠
약 0.0181 mm씩 이동시키고 Newton으로 이완한다. 첫 0.217 mm 단일 증분 시도는
요소 역전으로 중단되어 `newton-20mm-large-step-failed.log`에 기록했다.

각 프레임을 `states/NNNN.npz`와 `progress-history.jsonl`에 저장한다.
중간 반복의 일시적 요소 역전은 이완을 계속하되, 최대 반복 후에도 역전이
남으면 실패 상태를 저장하고 중단한다. `--resume-state`는 저장된 절점·접촉
상태에서 이어 계산한다. 이어 계산만 한 영상을 0→20 mm 전체 영상으로 표시하지 않는다.
최종 결과는 아래의 전체 재실행에서 얻었다.

## 2026-12-04 결과와 실측 F–D 비교

Cosmos-Transfer2.5 depth 2B 추론도 완료됐다. 35 steps, seed 42,
832×480, 93 frames, 16 fps이며, 프롬프트와 생성 영상의 공식 안전 필터를
모두 통과했다. 로딩 포함 약 844.3초가 걸렸다. 출력은
`run-20261204-pla50/cosmos/pla_gyroid50_newton_depth.mp4`다.
초기·최종 프레임에서 압축 진행은 보이지만 기공의 세부 모양, 광택,
압반 외형이 재해석된다. 따라서 생성 RGB를 정확한 CAD/변형 좌표나 실측
영상으로 취급하지 않는다. 이는 Newton 미래 깊이를 조건으로 만든 영상이며,
Cosmos 단독 미래 예측의 정확도 검증 결과가 아니다.

전체 0→20 mm 재실행은 729.9초에 완료됐다. 93개 저장 프레임 모두 위의
수치 평형 기준을 통과했다. 최종 높이는 30.000002 mm, 상부 반력은
129,837.46 N, 하부 반력은 127,272.55 N이다. 최대 압반 관통량은
0.0000024 mm, 최소 요소 Jacobian은 0.00922다. **양의 Jacobian만으로
요소 품질이나 실물 정확도가 확보되는 것은 아니다.** 최종 요소의 큰 왜곡과
메시 수렴 미검증은 남은 한계다.

실측 원본은 사용자가 지정한 UTM PC의
`C:\Program Files (x86)\Qm_Tester\Data2026\RAW\Compression_3Axis_1.csv`,
`Compression_3Axis_2.csv`, `Compression_3Axis_3.csv`를 읽어 복사했다.
사용자가 이 세 시험이 해당 50 mm Gyroid라고 확인했다. 원본의 실측 STL 해시와
각 파일의 X/Y/Z 대응은 확인되지 않았다. 세 파일을 반복시험으로 가정하거나
평균으로 합치지 않는다. 시험 장치에 이동·시험 시작 명령은 보내지 않았다.

최신 한글 이름의 `시험아이디123_0`, `시험아이디_1`, `시험아이디_0`는 사용자가
지정한 비교 대상이 아니므로 제외했다. `3Axis_0`도 약 52 mm/min으로 속도가
달라 제외했다. 선택된 1~3은 각각 약 2.0003, 2.0003, 1.9997 mm/min이다.

| 압축 변위 | 실측 3Axis_1~3 범위 | Newton 상부 반력 | 모델/실측 |
|---|---:|---:|---:|
| 2 mm | 7.097–7.879 kN | 24.465 kN | 3.10–3.45배 |
| 5 mm | 6.834–7.455 kN | 59.346 kN | 7.96–8.68배 |
| 10 mm | 3.718–5.837 kN | 110.579 kN | 18.95–29.75배 |
| 20 mm | 4.428–5.850 kN | 129.837 kN | 22.20–29.32배 |

0→20 mm 하중–변위 면적은 Newton 1,832.57 J, 실측 119.32 / 91.80 /
94.42 J다. 세 번째 파일은 첫 기록이 0.01 mm라 0.01→20 mm 구간을 적분했다.
이는 가압 중 외부 일이며 비가역 흡수 에너지와 동일하다고 단정하지 않는다.

**현재 모델은 실측 압괴 곡선을 재현하지 못했다.** 실측에서는 약 2~3 mm에서
첫 정점 이후 하중이 감소하지만, 모델은 대부분 높은 탄성 반력을 유지한다.
PLA 소성·손상·파괴 부재, 고착 압반 조건, 적층 방향·실측 두께·메시 해상도,
시험기 변위와 시편 변형의 차이를 구분해서 보정해야 한다. 이 비교만으로
오차를 한 원인으로 확정하지 않는다. 탄성계수 하나나 출력 하중에 배율을
곱해 곡선을 맞추는 처리는 하지 않았다.

반력 구현은 설치된 Newton 1.6.1 VBD의 안정화 Neo-Hookean 에너지와
대조했다. 자기접촉 전 0.217 / 1.957 / 5 mm 세 상태에서 상부 구속 절점을
±10 nm 움직여 float64 변형 에너지의 중심차분을 계산한 결과, 반력과의
상대 차이는 최대 0.000753%였다(`reaction-audit.json`). 이 검사는 단순
힘 합산·단위 오류를 확인하는 검사이며 구성식·경계조건·메시를 검증하지 않는다.
동일 검사는 작업공간 루트에서 `audit_reactions.py --run <run 폴더>
--output <reaction-audit.json>`을 Isaac Python으로 실행하면 재계산된다.

비교 산출물은 `work/world-model-compression/fd-comparison/`에 있다.
`raw/`에 원본 바이트를 보존하고 `retrieved-manifest.json`에 원격 경로,
수정 시각, SHA-256, AX4LAB CSV 파서 검사를 기록했다. 비교 시 kgf×9.80665로
N을 사용한다. 시간 순서를 유지하고 기계 영점·초기 하중을 임의로 빼지 않는다.
기록 변위는 crosshead 변위이며 시험기 컴플라이언스와 접촉 시작점 보정은 없다.
중복 0.01 mm 변위 구간은 보간 수치 계산에만 평균하며 그림에는 원본 곡선을 쓴다.

원격 데이터를 다시 받을 때는 `fetch_fd.py --connection <AX4LAB의 UTM connection.json>
--output <새 폴더>`를 사용한다. 기본값은 `3Axis`의 `1 2 3`이며, 기존 파일
검색·안정성 확인·복사·SHA-256 확인만 한다. 토큰은 기존 연결 파일에서 읽고
출력하지 않는다. 이 스크립트는 장비 실행 및 GUI 조작 API를 호출하지 않는다.

```bash
cd /home/jin/Documents/Codex/2026-10-08/w
/home/jin/IsaacSim/python.sh \
  outputs/rebot-vr-moveit/integrations/cosmos_compression/compare_fd.py \
  --run work/world-model-compression/run-20261204-pla50 \
  --measurements work/world-model-compression/fd-comparison
```

`comparison.png`/`.svg`, `comparison.json`, `metrics.csv`를 생성한다. 실측은
유한성·시간 및 변위 단조성·단위를 검사하며, 역방향 가지가 있으면 섞어
정렬하지 않고 오류로 알린다. 모델이나 실측에 곡선 맞춤은 수행하지 않는다.

수치 검사와 하중–변위 그림:

```bash
cd /home/jin/Documents/Codex/2026-10-08/w
/home/jin/IsaacSim/python.sh \
  outputs/rebot-vr-moveit/integrations/cosmos_compression/summarize_run.py \
  --run work/world-model-compression/run-20261204-pla50
```

## 결과 파일과 다음 보정 실험

- `mesh.json`: 형상 출처·메시 설정·체적·해시
- `newton.json`, `force-displacement.csv`: 물성·가정·반력·수치 진단
- `rollout.npz`: 계산된 절점 좌표, 연결, 실제 조건에 대응한 시간축
- `newton.mp4`, `depth-metres.npz`, `depth-control.mp4`: RGB·미터 깊이·모델 제어 입력
- `newton-replay.usda`: 기존 UTM 자산을 참조하는 오프라인 재생
- `cosmos-transfer.json`, `cosmos-status.json`, `cosmos/`: 프롬프트·모델·입력 해시·생성 상태

연구의 다음 단계는 같은 출력 배치의 PLA 쿠폰과 시편에 대해 하중–변위·RGB-D를
동기 취득하고, 탄성 구간/항복/붕괴 구간을 구분해 구성식을 보정하는 것이다.
탄성 baseline을 소성 압괴의 정답으로 학습시키지 않는다. 보정/평가는 프레임
랜덤 분할 대신 시편·형상군·출력 배치 단위로 분리한다. Cosmos의 기하 보존,
영상 품질, 실제 하중 예측 정확도도 서로 다른 지표로 기록한다.

## 참고 문헌·구현

1. Roopa et al., *Mechanical and dynamic behavior of sustainable smart PLA polymeric-based
   3D printed gyroid structures for vibration control applications*, Discover Sustainability
   7, 158 (2026), [doi:10.1007/s43621-025-02491-0](https://doi.org/10.1007/s43621-025-02491-0).
   PLA E·ν·밀도와 변위 제어 속도의 초기 참고값. 논문의 시편 형상·벽 두께 및
   시험 전체를 복제한 것은 아니다.
2. Bean, Lopez-Anido & Vel (2022), *Numerical Modeling and Experimental Investigation of
   Effective Elastic Properties of the 3D Printed Gyroid Infill*, Applied Sciences 12, 2180,
   [doi:10.3390/app12042180](https://doi.org/10.3390/app12042180).
   형상 상대밀도·체적/쉘 메시·탄성 물성 평가와 실험 비교의 근거. 출력 해상도와
   실제 상대밀도의 차이가 중요하고 붕괴에는 좌굴·소성이 함께 관여한다.
3. [Newton VBD 공식 문서](https://newton-physics.github.io/newton/stable/solvers/vbd.html),
   [공식 연성체 예제](https://github.com/newton-physics/newton/blob/main/newton/examples/softbody/example_softbody_hanging.py).
   실행한 버전은 로컬 1.6.1이며 설치 소스의 `evaluate_volumetric_neo_hookean_force_and_hessian`
   에너지와 반력 진단식을 맞췄다.
4. [NVIDIA Cosmos-Transfer2.5 공식 추론](https://github.com/nvidia-cosmos/cosmos-transfer2.5/blob/main/docs/inference.md).
   Newton 렌더 깊이를 외부 control로 넣는다. 생성 영상은 조건부 시각화 결과이며 물리 검증값이 아니다.
5. 사용자가 제공한 `AX4LAB_SDL_for_World_Model_Proposal.pdf`:
   초기 관측/계획된 변위와 미래 실측의 구분, 데이터 계보와 시편 단위 평가 원칙.
